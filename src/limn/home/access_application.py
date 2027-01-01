"""How a home knows who asks: its access settings, the files of its people and tokens, and who opened a connection
(docs/handbook/home.md, §들어오는 문; docs/adr/0167)."""

import os
import threading
from collections import Counter
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from email.message import Message
from ipaddress import ip_address
from pathlib import Path

from limn.home.peer_service import of_this_machine, opened_by
from limn.home.values import Login, PaperId
from limn.runtime.config import AccessOptions, UiLang
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE, READERS_FILE
from limn.security import access, people_store
from limn.security.access import AccessSettings
from limn.security.access_store import AccessFile
from limn.security.people_parse import PersonRow
from limn.security.readers_parse import ReaderBook, ReadersUnusable
from limn.security.readers_store import OWNERS_ALONE
from limn.security.token_parse import TokenRow

LOOPBACK = "127.0.0.1"
ANOTHER = "another-account"  # the peer of a connection that no identity may be believed from
SEATS = 32  # connections at once of one account, or address, that may not state identities
# What a proxy adds: a home for one person is not to be put behind one.
FORWARDED = ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded", "Tailscale-User-Login")
OpenedBy = Callable[[tuple[str, int], tuple[str, int]], "int | None"]


@dataclass(frozen=True)
class HomeRun:
    """What a door of the home checks. paper is the one a token may be limited to, None at the home's own paths."""

    data: Path
    access: AccessOptions
    access_settings: AccessSettings
    ui_lang: UiLang | None
    origin_check: bool = True
    listed_only: bool = True
    base: str = ""

    @property
    def access_dir(self) -> Path:
        """Where the people, the tokens and the record of their changes are."""
        return self.data / "access"

    @property
    def state(self) -> Path:
        """The same folder: a home has no pins of its own."""
        return self.access_dir

    @property
    def people_file(self) -> Path:
        """people.json."""
        return self.access_dir / PEOPLE_FILE

    @property
    def access_file(self) -> Path:
        """access.json."""
        return self.access_dir / ACCESS_FILE

    @property
    def readers_file(self) -> Path:
        """readers.json."""
        return self.access_dir / READERS_FILE

    @property
    def tokens_file(self) -> Path:
        """tokens.json."""
        return self.access_dir / "tokens.json"

    def at(self, paper: PaperId | None) -> "HomeRun":
        """The same for the requests of one paper."""
        return replace(self, access_settings=replace(self.access_settings, paper=paper))


def home_run(data: Path, options: AccessOptions, ui_lang: UiLang | None) -> HomeRun:
    """The settings of a home with these access options. An agent without a token is never let in, whatever they say: the
    home's port is open to every account of the machine."""
    given = replace(options, agent_loopback=False, tailnet_agent=False)
    settings = AccessSettings(
        auth=given.auth,
        agent_loopback=False,
        tailnet_agent=False,
        trusted_proxies=given.trusted_proxies,
        proxy_user_header=given.proxy_user_header,
        proxy_name_header=given.proxy_name_header,
        proxy_email_header=given.proxy_email_header,
        members_only=given.members_only,
        allow=frozenset(),
        local_user=given.local_user,
        agent_token_file=None,
        paper=None,
    )
    return HomeRun(data, given, settings, ui_lang)


@dataclass
class HomeAccess:
    """What the home keeps of the access files, and the warnings it gives once."""

    people_warning: people_store.UnreadableWarning = field(default_factory=people_store.UnreadableWarning)
    tokens_cache: access.FileCache[list[TokenRow] | access.TokensUnreadable] = field(default_factory=access.FileCache)
    roles_cache: access.FileCache[access.PeopleRoles] = field(default_factory=access.FileCache)
    access_cache: access.FileCache[AccessFile] = field(default_factory=access.FileCache)
    readers_cache: access.FileCache[ReaderBook | ReadersUnusable] = field(default_factory=access.FileCache)
    tokens_warning: access.BreakageWarning = field(
        default_factory=lambda: access.BreakageWarning(access.NO_TOKENS_ACCEPTED)
    )
    access_warning: access.BreakageWarning = field(
        default_factory=lambda: access.BreakageWarning("nobody is let in until it is fixed or removed")
    )
    readers_warning: access.BreakageWarning = field(default_factory=lambda: access.BreakageWarning(OWNERS_ALONE))
    loopback_warning: access.WarnOnce = field(
        default_factory=lambda: access.WarnOnce(access.LOOPBACK_AGENT_DEPRECATION)
    )

    def people(self, path: Path) -> list[PersonRow] | people_store.PeopleUnreadable:
        """The people now, with one warning for each breakage of the file."""
        read = people_store.load_people(path)
        self.people_warning.note(path, read)
        return read


@dataclass(frozen=True)
class Callers:
    """Judges who opened a connection and whose word its headers are. can_tell says whether the kernel names a
    connection's account, which opened_by reads."""

    options: AccessOptions
    can_tell: bool
    opened_by: OpenedBy = opened_by

    def opener(self, client: tuple[str, int], port: int, stands: Callable[[], bool]) -> str:
        """Who opened a connection: this machine's own address when its headers may be believed.

        tailscale: one that root opened, as tailscaled does. local: one of this very account. trusted-proxy: the
        address itself, which the list of proxies decides about. stands says whether the connection is still open."""
        match self.options.auth:
            case "tailscale":
                wanted = 0
            case "local":
                wanted = os.getuid()
            case "trusted-proxy" | "home":
                return client[0]
        if not self.can_tell:
            return client[0] if self.options.auth == "local" else ANOTHER
        account = self.opened_by(client, (LOOPBACK, port))
        return LOOPBACK if account == wanted and stands() else "%s:%s" % (ANOTHER, account)

    def peer(self, opener: str, headers: Message) -> str:
        """The address the identity check may judge for one request of a connection.

        tailscaled states the machine's owner for whatever the machine itself asks by its tailnet address, so a request
        from one of its own addresses, or from nowhere, is nobody's. Nor does a request some proxy handed on belong to
        the one person of a local home."""
        if opener != LOOPBACK:
            return opener
        match self.options.auth:
            case "tailscale":
                believed = not of_this_machine(_forwarded_for(headers))
            case "local":
                believed = all(headers.get(name) is None for name in FORWARDED)
            case "trusted-proxy" | "home":
                believed = True
        return LOOPBACK if believed else ANOTHER

    def stranger(self, opener: str) -> str | None:
        """Whom the connections of one that may not state identities are counted for; None for one that may."""
        return None if opener == LOOPBACK or self._proxy(opener) else opener

    def caller(self, opener: str, headers: Message) -> str:
        """Who asks, for counting tries: the last address a proxy added, when the connection comes from one."""
        return opener if self.stranger(opener) is not None else _forwarded_for(headers)[:64] or opener

    def _proxy(self, peer: str) -> bool:
        """Whether this is one of the proxies."""
        try:
            return any(ip_address(peer) in network for network in self.options.trusted_proxies)
        except ValueError:
            return False


def _forwarded_for(headers: Message) -> str:
    """The address the nearest proxy says the request came from, "" when it says none."""
    return (headers.get("X-Forwarded-For") or "").rpartition(",")[2].strip()


@dataclass
class Seats:
    """How many connections each stranger holds, so that nobody without an identity can hold all of them."""

    most: int = SEATS
    _guard: threading.Lock = field(default_factory=threading.Lock)
    _held: Counter[str] = field(default_factory=Counter)

    @contextmanager
    def taken(self, who: str) -> Generator[bool]:
        """A seat of who for the block; False when they hold as many as they may."""
        with self._guard:
            free = self._held[who] < self.most
            self._held[who] += free
        try:
            yield free
        finally:
            with self._guard:
                self._held[who] -= free
                if not self._held[who]:
                    del self._held[who]


def may_have_agents(roles: access.PeopleRoles, login: Login) -> bool | None:
    """Whether a person may connect an agent: one on the list who may do more than look. None while the list cannot be
    used."""
    match roles:
        case people_store.PeopleUnreadable():
            return None
        case Mapping():
            pass
    return access.is_member(roles, login) and access.person_role(roles, login) != "viewer"
