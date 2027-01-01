"""How a home knows who asks: its access settings, the files of its people and tokens, and who opened a connection
(docs/handbook/home.md, §들어오는 문; docs/adr/0167)."""

import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from email.message import Message
from ipaddress import ip_address
from pathlib import Path

from limn.home.peer_service import opened_by
from limn.home.values import Login, PaperId
from limn.runtime.config import AccessOptions, UiLang
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE
from limn.security import access, people_store
from limn.security.access import AccessSettings
from limn.security.access_store import AccessFile
from limn.security.people_parse import PersonRow
from limn.security.token_parse import TokenRow

LOOPBACK = "127.0.0.1"
ANOTHER = "another-account"  # the peer of a connection that no identity may be believed from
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
    tokens_warning: access.BreakageWarning = field(
        default_factory=lambda: access.BreakageWarning(access.NO_TOKENS_ACCEPTED)
    )
    access_warning: access.BreakageWarning = field(
        default_factory=lambda: access.BreakageWarning("nobody is let in until it is fixed or removed")
    )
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
    """Judges who opened a connection. can_tell says whether the kernel names a connection's account, which opened_by
    reads."""

    options: AccessOptions
    can_tell: bool
    opened_by: OpenedBy = opened_by

    def peer(self, client: tuple[str, int], port: int) -> str:
        """The address the identity check may judge: this machine's own for a connection whose headers may be believed.

        tailscale: one that root opened, as tailscaled does. local: one of this very account. trusted-proxy: the
        address itself, which the list of proxies decides about."""
        match self.options.auth:
            case "tailscale":
                wanted = (0,)
            case "local":
                wanted = (0, os.getuid())
            case "trusted-proxy" | "home":
                return client[0]
        if not self.can_tell:
            return client[0] if self.options.auth == "local" else ANOTHER
        return LOOPBACK if self.opened_by(client, (LOOPBACK, port)) in wanted else ANOTHER

    def caller(self, peer: str, headers: Message) -> str:
        """Who asks, for counting tries: the last address a proxy added, when the connection comes from one."""
        if peer == LOOPBACK or self._proxy(peer):
            said = (headers.get("X-Forwarded-For") or "").rpartition(",")[2].strip()
            return said[:64] or peer
        return peer

    def _proxy(self, peer: str) -> bool:
        """Whether this is one of the proxies."""
        try:
            return any(ip_address(peer) in network for network in self.options.trusted_proxies)
        except ValueError:
            return False


def may_have_agents(roles: access.PeopleRoles, login: Login) -> bool:
    """Whether a person may connect an agent: one on the list who may do more than look."""
    return access.is_member(roles, login) and access.person_role(roles, login) != "viewer"
