"""Access control (docs/adr/0002-access-control.md): who a request is, whether it may use the instance, what it may change.

The handler runs three checks before it dispatches. identify() picks one identity provider per instance (tailscale
headers, the local owner, or a trusted proxy's headers), and every provider also accepts agent API tokens. admit()
applies --allow and --members-only. check_role() applies the people.json role (viewer / agent / editor / owner) to a
POST. Host/Origin checks (host_ok, origin_ok) and pins.md's base URL (remote_base_for) read the same host rules.

This module is the security boundary, so a refusal RAISES limn.web.errors.HTTPError instead of returning a value. A
thrown refusal cannot be ignored by a caller; a returned one could be dropped by a new call site, and the request
would pass (docs/handbook/code-style-roadmap.md §R10). Status, reason code and text are part of the HTTP contract.

Nothing here reads the run settings or imports server.py. The composition root (server.py) passes:
- AccessSettings: the run options identify/admit read, built from its C per call;
- AccessLookups: the file-backed facts read at request time (tokens.json entries, people.json roles) and the one-time
  loopback-agent warning. server.py owns the process's FileCache for each file and the warnings. An unusable
  people.json reaches here as PeopleUnreadable and grants nothing (person_role, is_member), as an unusable tokens.json
  accepts no token.
The administration slice owns token and member state changes. This module interprets request-time tokens and roles;
the people store owns people.json validation and storage format for both the server and CLI.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import re
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.message import Message
from pathlib import Path
from typing import Generic, Literal, NamedTuple, TypeAlias, TypeGuard, TypeVar, final
from urllib.parse import quote, unquote, urlparse

from limn.platform.files import is_away
from limn.platform.text import is_utf8
from limn.security.guidance import UNAUTHENTICATED, loopback_refused_text
from limn.security.hosts_parse import (
    LOOPBACK as LOOPBACK,
    parse_networks as parse_networks,
    parse_public_hosts as parse_public_hosts,
    public_host as public_host,
    split_host as split_host,
)
from limn.security.people_parse import PersonRow
from limn.security.people_store import PeopleUnreadable
from limn.security.token_parse import TokenRow, token_rows
from limn.security.values import (
    AGENT_LOGIN_PREFIX as AGENT_LOGIN_PREFIX,
    AUTH_PROVIDERS as AUTH_PROVIDERS,
    CONFIRM_BY_HUMAN,
    DEFAULT_ROLE as DEFAULT_ROLE,
    HOME_HEADERS as HOME_HEADERS,
    HOME_LOGIN,
    HOME_NAME,
    HOME_PICTURE,
    LOCAL_LOGIN,
    NAME_MAX as NAME_MAX,
    PIN_ACTION_PATH,
    ROLES as ROLES,
    UNIX_PEER as UNIX_PEER,
    AuthorityScope as AuthorityScope,
    AuthProvider as AuthProvider,
    HostEntry as HostEntry,
    IdentityProvider as IdentityProvider,
    IdentitySource as IdentitySource,
    IPNetwork as IPNetwork,
    ManagedAccess,
    Role as Role,
    is_auth_provider as is_auth_provider,
    role_value as role_value,
    valid_login as valid_login,
)
from limn.web.errors import HTTPError

Actor: TypeAlias = dict[str, str]  # who a request is, as pins record it: {login, name, pic?}
T = TypeVar("T")

LOCAL_ACTOR: Actor = {"login": LOCAL_LOGIN, "name": "로컬/에이전트"}

# The security values are closed types: a comparison with a value outside them is a type error (basedpyright's
# reportUnnecessaryComparison and reportUnnecessaryContains flag a non-overlapping ==, != or in). Text from outside -
# people.json, the command line - becomes one of them only through is_role / is_auth_provider (role_value,
# access_options, member_add); the tuples are the runtime side of the same sets.
Via: TypeAlias = Literal["header", "token", "loopback-agent", "local-owner"]  # how identify() knew the principal
# people.json as a role lookup reads it: {login: role} of everyone listed, or why the file cannot be used (fail closed)
PeopleRoles: TypeAlias = Mapping[str, Role] | PeopleUnreadable
VIEWER_POSTS = ("/api/pick", "/api/revision-build")  # computations a viewer may still run (no state change)
HEADER_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")
LOOPBACK_AGENT_DEPRECATION = (
    "a request from loopback without an identity header or token is treated as the agent - "
    "this is deprecated and will be removed; give agents a token (limn token create <instance>) "
    "and turn it off with --no-agent-loopback (AGENT_LOOPBACK=0)"
)
TAILNET_HEADERLESS = (
    "신원 헤더 없는 원격 요청입니다(테일넷의 태그 장치 등) — 에이전트는 `Authorization: Bearer <토큰>` 을 "
    "보내세요(`limn token create <인스턴스>`)."
)
# The owner's member operations over HTTP (docs/superpowers/specs/2026-11-22-viewer-access-management-design.md §D):
# path -> the operation name the authority is bound to. Registering a path here is what grants it - the route table
# alone grants nothing - and each path is an owner-only POST.
UPDATE_OPERATIONS = {"/api/update/check": "update-check", "/api/update/apply": "update-apply"}
MEMBER_OPERATIONS = {
    "/api/access/managed": "access-managed",
    "/api/members/add": "member-add",
    "/api/members/role": "member-role",
    "/api/members/remove": "member-remove",
}
# bulk-destructive or access-changing: only the owner (a person); /api/clear also needs a confirmation
OWNER_POSTS = ("/api/clear", *MEMBER_OPERATIONS)
OWNER_READS = frozenset({"/api/access"})  # reads only the owner may make: the member list and who could be let in
MEMBER_OWNER_ONLY = "멤버와 접근 설정은 소유자(owner)만 바꿉니다 — 소유자에게 부탁하세요."
ACCESS_READ_OWNER_ONLY = "멤버와 접근 설정은 소유자(owner)만 봅니다 — 소유자에게 부탁하세요."
OWNER_POST_RE = re.compile(r"/api/pins/\d+/purge")  # permanent delete from the Trash (v0.2.2): only the owner
DEFAULT_PORT = {"http": 80, "https": 443}
# Headers a reverse proxy adds (tailscale serve sets X-Forwarded-For/-Host/-Proto). A local curl sends none of them.
FORWARDED_HEADERS = (
    "X-Forwarded-For",
    "X-Forwarded-Host",
    "X-Forwarded-Proto",
    "X-Forwarded-Port",
    "X-Real-IP",
    "Forwarded",
    "Via",
)


# ---------------------------------------------------------------- what the composition root passes in


@dataclass(frozen=True)
class AccessSettings:
    """The run options identify() and admit() read (server.py builds this from its C per call).

    No field has a default: every caller states every option, so a field added later can never fall back silently to
    a permissive legacy value (such as agent_loopback=True) at a call site that did not think about it."""

    auth: IdentityProvider  # identity provider
    agent_loopback: bool  # a headerless loopback request is the agent (deprecated)
    tailnet_agent: bool  # ...also one that came through tailscale serve (opt-in, deprecated)
    trusted_proxies: tuple[IPNetwork, ...]  # peers whose identity headers --auth trusted-proxy trusts
    proxy_user_header: str  # the header carrying the user under --auth trusted-proxy
    proxy_name_header: str  # ...the display name
    proxy_email_header: str | None  # ...the e-mail, the login when present (None = not configured)
    members_only: bool  # admit only logins in people.json or allow
    allow: frozenset[str]  # --allow: the logins admitted when set
    local_user: str | None  # the owner's login under --auth local (None = $USER, then "owner")
    agent_token_file: Path | None  # where this machine's agents keep the token (ADR-0007); never read
    # The one paper these requests are for, under a home. None, as on a server of its own, accepts no token that is
    # good for one paper only.
    paper: str | None


@dataclass(frozen=True)
class AccessLookups:
    """What identify() and admit() read at request time besides the request itself. Each call reads the current
    state, so `limn token revoke` and `limn member role` take effect on the next request without a restart."""

    tokens: Callable[[], Sequence[TokenRow]]  # the valid entries of tokens.json now
    roles: Callable[[], PeopleRoles]  # {login: role} of everyone in people.json now, or PeopleUnreadable
    warn_loopback_agent: Callable[[], None]  # the loopback-agent deprecation warning (printed once per process)


class FileCache(Generic[T]):
    """One value derived from a file, derived again only when the file's stat key (_stat_key) changes.

    The key is the path together with that stat, so one cache follows a state folder that changes (tests, a
    restart). load decides what a missing file and an unreadable one mean. A value that is not usable is not kept: the
    read behind it may have failed for a reason that leaves no trace on the file (no file descriptor left), so the next
    get() loads again. Neither is one of a file that cannot be stat'ed, whose versions nothing tells apart.
    The owner (server.py) keeps one per file for the process. get() is thread-safe, and a caller must not mutate the
    value it returns."""

    def __init__(self) -> None:
        """An empty cache: the first get() loads."""
        self._lock: threading.Lock = threading.Lock()
        self._entry: tuple[tuple[str, object], T] | None = None

    def get(self, path: Path, load: Callable[[], T], usable: Callable[[T], bool] = lambda value: True) -> T:
        """The value for path: the cached one while path's stat key is unchanged, else load(), which is then cached
        under the new key if it is usable."""
        key = (str(path), _stat_key(path))
        with self._lock:
            if self._entry is not None and self._entry[0] == key:
                return self._entry[1]
            value = load()
            self._entry = (key, value) if key[1] != "unreadable" and usable(value) else None
            return value


def _stat_key(p: Path) -> object:
    """What identifies this version of file p: (inode, mtime_ns, size, mode, ctime_ns); None if it does not exist,
    "unreadable" if it cannot be stat'ed, which holds of a file that is away (is_away) too. The mode and ctime make a
    chmod or chown - which change neither the content nor mtime but decide whether the file can be read - a new
    version, so a people.json or tokens.json made readable again is read again without a restart."""
    try:
        st = p.stat()
    except FileNotFoundError:
        return "unreadable" if is_away(p) else None
    except OSError:
        return "unreadable"
    return (st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode, st.st_ctime_ns)


@final
class BreakageWarning:
    """The stderr warning about one access file that cannot be used, printed once per breakage: the first read that
    finds the file unusable warns, later ones stay quiet, and a good read re-arms it so a new breakage warns again.
    The running server owns one per file for the process (RuntimeResources), like people_store.UnreadableWarning.
    Thread-safe."""

    def __init__(self, consequence: str) -> None:
        """What holds until the file can be used again. The file is not known to be broken yet."""
        self._consequence: str = consequence
        self._lock: threading.Lock = threading.Lock()
        self._broken = False

    def note(self, reason: str | None) -> None:
        """Record what a read gave: None for a usable file, else why it is not, naming the file."""
        with self._lock:
            known, self._broken = self._broken, reason is not None
        if reason is not None and not known:
            print("warning: %s - %s" % (reason, self._consequence), file=sys.stderr)


class WarnOnce:
    """A warning printed on stderr the first time it is called, and never again. There is no per-request log. One
    instance per process (server.py owns it); calls from several threads print it once."""

    def __init__(self, text: str) -> None:
        """The warning text, without the "warning: " prefix that is printed before it."""
        self._text: str = text
        self._lock: threading.Lock = threading.Lock()
        self._done: bool = False

    def __call__(self) -> None:
        """Print "warning: <text>" on stderr and flush, unless it was printed before."""
        with self._lock:
            if self._done:
                return
            self._done = True
        print("warning: " + self._text, file=sys.stderr)
        sys.stderr.flush()


# ---------------------------------------------------------------- identity headers and hosts


def hdr_text(v: object) -> str:
    """A header value as printable text, at most 300 characters. tailscale sends non-ASCII values as RFC 2047
    (=?utf-8?q?...?=). If raw UTF-8 arrives instead, a latin-1 mis-decode is undone. A bad header is never an error."""
    if not v:
        return ""
    s = str(v).strip()
    if "=?" in s:
        with contextlib.suppress(Exception):  # noqa: BLE001 — a single bad header must never drop the request
            s = str(make_header(decode_header(s)))
    else:
        with contextlib.suppress(UnicodeEncodeError, UnicodeDecodeError):
            s = s.encode("latin-1").decode("utf-8")
    return "".join(ch for ch in s if ch.isprintable())[:300]


def actor_of(headers: Message) -> tuple[Actor, bool]:
    """(actor, whether it came from a header) from the Tailscale-User-* headers. identify() only calls this for a
    loopback peer under --auth tailscale - tailscale serve connects from loopback; any other peer's headers are ignored.
    A nonempty malformed login raises 401 unauthenticated rather than becoming another login or the local actor."""
    raw_login = headers.get("Tailscale-User-Login")
    if not raw_login:
        return dict(LOCAL_ACTOR), False
    login = _identity_login(raw_login)
    a: Actor = {
        "login": login,
        "name": (hdr_text(headers.get("Tailscale-User-Name")) or login.split("@")[0])[:NAME_MAX],
    }
    pic = hdr_text(headers.get("Tailscale-User-Profile-Pic"))
    if pic.startswith("https://") and len(pic) <= 1000:
        a["pic"] = pic
    return a, True


def _identity_login(value: str) -> str:
    """Decode a provider's complete login without display cleanup; refuse malformed identities with 401.

    Decode RFC 2047 and raw UTF-8 carried as Latin-1 without replacement characters. Reject surrounding
    whitespace and raw ASCII controls before decoding, then check length, whitespace, controls and reserved
    names before a role lookup. Display cleanup and truncation never apply to a login."""
    if value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")
    login = value
    if "=?" in login:
        try:
            parts: list[tuple[bytes | str, str | None]] = decode_header(login)
            login = "".join(
                part.decode(charset or "ascii") if isinstance(part, bytes) else part for part, charset in parts
            )
        except (HeaderParseError, LookupError, UnicodeError, ValueError):
            raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated") from None
    else:
        with contextlib.suppress(UnicodeEncodeError, UnicodeDecodeError):
            login = login.encode("latin-1").decode("utf-8")
    if not valid_login(login):
        raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")
    return login


def host_ok(host: str, public_hosts: Sequence[HostEntry]) -> bool:
    """Is Host a loopback name, *.ts.net or a --public-host? For a loopback name the port is never checked:
    forwarding via SSH -L to a different local port can make Host something like 'localhost:9000', different from
    the actual server port. A DNS-rebinding attack's Host is never a loopback name (an external domain resolving to
    127.0.0.1 doesn't turn the Host header itself into 'localhost'), so leaving the port out here doesn't weaken that
    defense. Cross-origin (CSRF) defense is origin_ok's job."""
    name, _ = split_host(host)
    if name in LOOPBACK:
        return True
    return name.endswith(".ts.net") or public_host(name, public_hosts) is not None


def origin_ok(origin: str, host: str | None, public_hosts: Sequence[HostEntry]) -> bool:
    """Is Origin on the same side as the Host this request arrived on? The rule branches on the kind of Host.

    - Host is loopback: Origin must be a loopback name with the Host's very name and port (a missing port falls back to
      the Origin scheme's default) - the origin a browser sends for the address it opened. Any loopback port would let
      a page on another local port (a dev server) send a body-less POST, which needs no preflight, through the user's
      browser (docs/adr/0062). SSH -L and other TCP forwarding pass the browser's Host through, so Host and Origin
      both carry the forwarded port and still match; the bind port is never compared. Only an HTTP proxy that rewrites
      Host differs, and it must keep Host or run with --no-origin-check. A *.ts.net Origin never matches a loopback
      Host (tailscale serve preserves Host), which keeps another tailnet's public Funnel page out.
    - No Host at all (HTTP/1.0): a browser always sends Host, so an Origin without one is refused.
    - Host is *.ts.net: Origin must match that host's name and port (a missing port falls back to the scheme default).
    - Host is a --public-host name: Origin must be https://<that name> on the configured port (443 if none was given).
    A request with no Origin (curl/agent/same-origin GET) never reaches this function."""
    try:
        u = urlparse(origin.strip())
        oport = u.port
    except ValueError:
        return False  # not a URL (unpaired brackets, a port out of range): no origin this server has
    if u.scheme not in ("http", "https") or not u.hostname:
        return False  # includes a 'null' origin (sandboxed iframe/file://)
    name = u.hostname.lower().rstrip(".")
    hname, hport = split_host(host or "")
    dflt = DEFAULT_PORT[u.scheme]
    if not hname:
        return False
    if hname in LOOPBACK or hname.endswith(".ts.net"):
        return name == hname and (oport or dflt) == (hport or dflt)
    ph = public_host(hname, public_hosts)
    if ph is not None:
        return u.scheme == "https" and name == ph[0] and (oport or 443) == (ph[1] or 443)
    return False


# The Sec-Fetch-Site values a browser sends for a request a page of this very origin made ('same-origin') or the user
# made directly ('none'). Anything else - 'same-site' (another port or subdomain of the same host), 'cross-site', an
# unknown value - did not come from Limn's own page.
OWN_FETCH_SITES = frozenset({"same-origin", "none"})


def fetch_site_ok(method: str, value: str | None) -> bool:
    """May a request with this Sec-Fetch-Site change state? Only POST changes state (every GET is read-only, ADR-0027),
    so a GET always passes. A POST without the header (an agent, curl, an older browser) passes - Origin is the check
    that does not depend on it; a POST a browser marks as sent from another site, another local port included, does
    not (docs/adr/0062)."""
    if method != "POST" or value is None:
        return True
    return value.strip().lower() in OWN_FETCH_SITES


def remote_base_for(host_raw: str, public_hosts: Sequence[HostEntry], port: int) -> str:
    """The base URL used in GET /pins.md's guidance line (docs/handbook/api.md §원격 에이전트 진입점). If Host is *.ts.net, 'https://<Host as-is,
    including port>'; if it's a --public-host name, 'https://<name>[:<configured port>]'; otherwise (loopback/no
    Host) the loopback URL on this server's port. The handler has already validated Host by this point, so only the
    kind needs to be distinguished here."""
    name, _ = split_host(host_raw or "")
    if name.endswith(".ts.net"):
        return "https://%s" % host_raw.strip()
    ph = public_host(name, public_hosts)
    if ph is not None:
        return "https://%s%s" % (ph[0], ":%d" % ph[1] if ph[1] and ph[1] != 443 else "")
    return "http://127.0.0.1:%d" % port


def host_is_loopback(host: object) -> bool:
    """Did the request name this machine (a loopback Host, or none at all as in HTTP/1.0)?"""
    name, _ = split_host(str(host or ""))
    return not host or not str(host).strip() or name in LOOPBACK


def came_through_proxy(headers: Message) -> bool:
    """Did this loopback request come through a reverse proxy such as tailscale serve? Host alone cannot tell:
    tailscale serve picks the route from the TLS server name and passes the client's Host through unchanged, so a
    tagged device can send 'Host: localhost'. It does set X-Forwarded-For/-Host/-Proto itself (overwriting what the
    client sent), so any forwarding header - or a non-loopback Host - marks a proxied request. A local agent's curl
    sends neither. Limit: a raw TCP forwarder that adds no header (tailscale serve --tcp/--tls-terminated-tcp,
    ssh -L/-R, a plain port forward) is indistinguishable from a local request - use tokens and --no-agent-loopback there."""
    if not host_is_loopback(headers.get("Host")):
        return True
    return any(headers.get(h) is not None for h in FORWARDED_HEADERS)


# ---------------------------------------------------------------- peers and startup options


def _peer_ip(addr: object) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The TCP peer's address as an IP (an IPv4-mapped IPv6 address as IPv4, a zone id dropped), or None if it is
    not an IP address."""
    try:
        ip = ipaddress.ip_address(str(addr).split("%", 1)[0])
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def peer_is_loopback(addr: object) -> bool:
    """Did the connection come from this machine (a loopback IP)? False for anything that is not an IP."""
    ip = _peer_ip(addr)
    return bool(ip is not None and ip.is_loopback)


def peer_is_trusted_proxy(addr: object, networks: Sequence[IPNetwork]) -> bool:
    """Is the TCP peer inside one of the --trusted-proxies networks? False for anything that is not an IP."""
    ip = _peer_ip(addr)
    return ip is not None and any(ip in n for n in networks)


def is_loopback_bind(addr: str) -> bool:
    """Is a --bind address loopback? Raises ValueError for anything but an IP address or 'localhost'."""
    if addr == "localhost":
        return True
    return ipaddress.ip_address(addr).is_loopback


def _account_login() -> str | None:
    """$USER (read from the environment per call), or None when it is unset or can name no person here: it is no UTF-8,
    or one of the agents' names ('local'). With an agent's name the one person there is could confirm nothing."""
    name = os.environ.get("USER")
    return name if name and is_utf8(name) and not is_agent_actor({"login": name}) else None


def local_owner_actor(local_user: str | None) -> Actor:
    """The owner under --auth local: --local-user, else the account (_account_login), else 'owner'."""
    login = local_user or _account_login() or "owner"
    return {"login": login, "name": login}


def proxy_actor(headers: Message, settings: AccessSettings) -> Actor | None:
    """The person an authenticating proxy vouches for, or None without the user header. With --proxy-email-header
    the e-mail (when present) is the login, so people.json / --allow can list e-mail addresses. A nonempty malformed
    login raises 401 unauthenticated; display cleanup applies only to the person's name."""
    user = headers.get(settings.proxy_user_header)
    if not user:
        return None
    email = headers.get(settings.proxy_email_header) if settings.proxy_email_header else None
    login = _identity_login(email or user)
    name = (hdr_text(headers.get(settings.proxy_name_header)) or hdr_text(user).split("@")[0])[:NAME_MAX]
    return {"login": login, "name": name}


def home_headers(actor: Actor) -> dict[str, str]:
    """The headers a home states actor in to a paper server, readable by home_actor and by nothing that reads raw or
    RFC 2047 text: a name can hold neither a line break nor a second encoding."""
    stated = {HOME_LOGIN: actor["login"], HOME_NAME: actor["name"]}
    if "pic" in actor:
        stated[HOME_PICTURE] = actor["pic"]
    return {header: quote(value, safe="@") for header, value in stated.items()}


def home_actor(headers: Message) -> Actor | None:
    """The person a home's headers state (home_headers), or None without a login that could be anyone's. The caller
    answers for where the headers come from."""
    try:
        login, name, picture = (unquote(headers.get(header) or "", errors="strict") for header in HOME_HEADERS)
    except UnicodeDecodeError:
        return None
    if not valid_login(login):
        return None
    actor: Actor = {"login": login, "name": (hdr_text(name) or login.split("@")[0])[:NAME_MAX]}
    if picture.startswith("https://") and len(picture) <= 1000:
        actor["pic"] = picture
    return actor


def file_present(p: Path | None) -> TypeGuard[Path]:
    """Whether p exists - False too when that cannot be told: Path.exists() raises PermissionError in a folder this
    process may not search, and a token-file hint must never fail a pin write or turn a 401 into a 500."""
    if p is None:
        return False
    try:
        return p.exists()
    except OSError:
        return False


def home_or_none() -> Path | None:
    """This account's home folder, or None when neither $HOME nor the password database names one."""
    try:
        return Path.home()
    except (RuntimeError, KeyError):
        return None


# ---------------------------------------------------------------- the three checks


def is_agent_actor(actor: Mapping[str, object] | None) -> bool:
    """An agent actor: a headerless loopback request (LOCAL_ACTOR, login "local") or an API-token principal (login
    "agent:<name>"). A missing login counts as the headerless loopback agent."""
    login = (actor or {}).get("login", LOCAL_ACTOR["login"])
    return bool(login == LOCAL_ACTOR["login"] or str(login).startswith(AGENT_LOGIN_PREFIX))


class Principal(NamedTuple):
    """Who a request is, as identify() decided: what pins record, the role that decides what it may change, and how
    it was identified (admit() treats a header-vouched person differently from a token or the local owner). Besides
    check_role's route rule, the principal answers the role questions a handler asks about an action (is_human,
    authors_verdicts, review_on_close) and about a failure (sees_error_detail), so no role comparison lives outside
    this module."""

    actor: Actor  # {login, name, pic?} - what pins record
    role: Role
    via: Via
    maker: str | None = None  # of a token: the login of the person whose agent holds it, None when nobody stands for it
    only: str | None = None  # of a token: the one paper of a home it is good for

    def is_human(self) -> bool:
        """Does a person act, as a reply counts it (a person's reply may reopen a closed pin)? Not for an agent actor
        (is_agent_actor), and not for a person whose people.json role is agent either."""
        return not is_agent_actor(self.actor) and self.role != "agent"

    def update_login(self) -> str | None:
        """Identify a human request without ever discounting an agent's activity."""
        login = self.actor.get("login")
        if self.via in ("header", "local-owner") and self.is_human() and login is not None and valid_login(login):
            return login
        return None

    def authors_verdicts(self) -> bool:
        """May this principal make a verdict pin? Only a person whose role is editor or owner: a verdict is a person's
        decision, like a confirmation. Never an agent actor (a token, the headerless loopback agent) nor a person with
        the agent role; a viewer, refused every pin by check_role first, is no author either."""
        return self.is_human() and self.role in ("editor", "owner")

    def review_on_close(self, asked: bool | None) -> bool | None:
        """The review flag of this principal's close: what the request asked (asked, from `review`), else True for a
        person with the agent role - they close into review like any agent - else None, and the close service decides
        from the actor."""
        if asked is None and self.role == "agent":
            return True
        return asked

    def sees_error_detail(self) -> bool:
        """May an unexpected exception's text reach this principal in a 500 body? Every role but viewer: the owner,
        editors and agents keep it for diagnosis without the server log. A view-only principal (including an unknown
        role value and anyone while people.json cannot be used) does not, because the text can carry state paths and
        implementation details (docs/handbook/api.md §오류 응답)."""
        return self.role != "viewer"


# What a person's header says they are known by. Under a home that knows its one person by the machine (--auth local), a
# paper server gets that person in a header too.
HEADER_SOURCES: Mapping[AuthProvider, IdentitySource] = {
    "tailscale": "tailnet-header",
    "trusted-proxy": "proxy-header",
    "local": "local-owner",
}


def identity_source(p: Principal, auth: AuthProvider) -> IdentitySource:
    """Where principal p's identity came from, as pins.md names it (docs/handbook/api.md §pins.md 요청자 줄). auth is the
    instance's identity provider: identify() reports a Tailscale header and a trusted proxy's user header both as via
    "header", and only the provider tells them apart. Pure and total: every Via has a source. A source in PERSON_SOURCES
    means a write through this principal is recorded as a person."""
    match p.via:
        case "header":
            return HEADER_SOURCES[auth]
        case "local-owner":
            return "local-owner"
        case "token":
            return "token"
        case "loopback-agent":
            return "loopback-agent"


def identify(headers: Message, peer: str, settings: AccessSettings, lookups: AccessLookups) -> Principal:
    """Who is this request? A valid `Authorization: Bearer` token wins under every provider; an invalid or revoked
    one is a 401 and never falls back to another identity. Otherwise the provider decides (settings.auth):

    - tailscale: Tailscale-User-* headers, trusted only from a loopback peer (tailscale serve). A loopback request
      without them is the agent (LOCAL_ACTOR) while settings.agent_loopback is on - the v0.1 behaviour, deprecated.
    - local: a loopback request is the owner (a person). Tailscale headers are ignored.
    - trusted-proxy: the configured user header, trusted only from a --trusted-proxies peer.
    - home: the X-Limn-* headers of the home that started this server, trusted only from its unix socket.
    Anything else is a 401. A refusal raises HTTPError (401 bad_bearer / bad_token / unauthenticated /
    loopback_agent_off, 403 headerless with the no-identity page)."""
    tok = bearer_of(headers)
    if tok is not None:
        t = token_lookup(tok, [row for row in lookups.tokens() if row.get("paper", settings.paper) == settings.paper])
        if t is None or not owner_stands(t, lookups.roles):
            raise HTTPError(401, "토큰이 올바르지 않거나 폐기되었습니다.", reason="bad_token")
        agent: Actor = {"login": AGENT_LOGIN_PREFIX + t["name"], "name": agent_name(t)}
        return Principal(agent, "agent", "token", t.get("owner"), t.get("paper"))
    if settings.auth == "home":
        a = home_actor(headers) if peer == UNIX_PEER else None
        if a is None:
            raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")
        return Principal(a, person_role(lookups.roles(), a["login"]), "header")
    loop = peer_is_loopback(peer)
    if settings.auth == "local":
        if loop and came_through_proxy(headers):
            # every local request is the owner - one that came through a proxy is someone else (v0.2.1 hardening)
            raise HTTPError(403, TAILNET_HEADERLESS, page=("no-identity", {}), reason="headerless")
        if loop:
            return Principal(local_owner_actor(settings.local_user), "owner", "local-owner")
        raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")
    if settings.auth == "trusted-proxy":
        a = proxy_actor(headers, settings) if peer_is_trusted_proxy(peer, settings.trusted_proxies) else None
        if a is None or not valid_login(a["login"]):
            raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")
        return Principal(a, person_role(lookups.roles(), a["login"]), "header")
    if loop:
        a, via = actor_of(headers)
        if via:
            if not valid_login(a["login"]):
                raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")
            return Principal(a, person_role(lookups.roles(), a["login"]), "header")
        if settings.agent_loopback:
            if came_through_proxy(headers) and not settings.tailnet_agent:
                # tailscale serve connects from loopback too. Without identity headers such a request is a tagged
                # device (or anything else behind the proxy) - never the local agent (v0.2.1).
                raise HTTPError(403, TAILNET_HEADERLESS, page=("no-identity", {}), reason="headerless")
            lookups.warn_loopback_agent()
            return Principal(dict(LOCAL_ACTOR), "agent", "loopback-agent")
        if not came_through_proxy(headers):
            # An agent on this machine with the loopback agent off (ADR-0007): say where its token file is.
            f = settings.agent_token_file
            raise HTTPError(401, loopback_refused_text(f, file_present(f), home_or_none()), reason="loopback_agent_off")
    raise HTTPError(401, UNAUTHENTICATED, reason="unauthenticated")


def admit(
    p: Principal,
    host: str | None,
    headers: Message | None,
    settings: AccessSettings,
    roles: Callable[[], PeopleRoles],
    managed: Callable[[], ManagedAccess],
) -> None:
    """May this principal use the instance at all? Only people vouched for by a header are filtered. While access.json
    says managed (managed(), read only for such a person), people.json alone decides: a login it lists is admitted, any
    other is refused not_member, and --allow and --members-only are ignored - so an empty or absent people.json admits no
    one, and an unusable one refuses everyone (people_unreadable). An unusable access.json refuses them all
    (access_unreadable). Otherwise, as before the flag existed, --members-only
    admits logins in people.json (roles(), read only then) or --allow; otherwise --allow (if set) admits only its
    logins. Without either, everyone the provider identifies is admitted (and recorded in people.json as an editor on
    first visit). While people.json cannot be used, it lists no one (is_member): --members-only then admits only
    --allow's logins. Tokens and the local owner are always admitted. A headerless request through the proxy (a tagged
    device) never gets here unless --tailnet-agent is on (identify refuses it), and even then it is refused when a
    list is configured, as in v0.1: --allow or --members-only was given, or access.json is managed or unusable (when
    it cannot be told whether a list exists, one is assumed). A refusal raises HTTPError 403 (not_member / not_allowed / headerless) with its
    browser page."""
    login = p.actor.get("login")
    if p.via == "header":
        state = managed()
        if state == "unusable":
            raise HTTPError(
                403,
                "access.json 을 읽을 수 없어 입장을 확인할 수 없습니다 — 소유자가 파일을 고치거나 지워야 합니다.",
                reason="access_unreadable",
            )
        if state == "managed":
            admit_listed(roles(), login)
        elif settings.members_only:
            if login not in settings.allow and not is_member(roles(), login):
                raise not_member_refusal(login)
        elif settings.allow and login not in settings.allow:
            raise HTTPError(
                403,
                "이 뷰어에 허용되지 않은 계정입니다: %s" % login,
                page=("not-allowed", {"login": login}),
                reason="not_allowed",
            )
    elif p.via == "loopback-agent" and (settings.allow or settings.members_only or managed() != "not-managed"):
        hname, _ = split_host(host or "")
        if hname.endswith(".ts.net") or (headers is not None and came_through_proxy(headers)):
            raise HTTPError(
                403,
                "신원 헤더 없는 테일넷 요청입니다(태그 장치 등). --allow 목록의 계정으로 접속하세요.",
                page=("no-identity", {}),
                reason="headerless",
            )


def row_admits(login: str, managed: ManagedAccess, settings: AccessSettings) -> bool:
    """Is a people.json row what lets this login in, by the rule of admit()? True while access.json hands admission to
    people.json or cannot be used, and under --members-only for a login --allow does not name. Such a row is a
    membership, which only an owner gives: the server that records a person making a change (people_store.record_person)
    creates none, or a request still running would bring back someone the owner has just removed. Under --auth local
    without the flag every person is the machine's own user, who is let in without a row."""
    if managed != "not-managed":
        return True
    return settings.members_only and settings.auth != "local" and login not in settings.allow


def admitted_without_people(p: Principal) -> bool:
    """Does the instance admit this principal whatever people.json holds? admit() filters only the people a header
    vouches for, so a token principal and the machine's own user under --auth local (via "local-owner") are always let
    in: dropping or omitting their people.json row cannot shut them out. The reserved login `local` is not what decides
    it - with --local-user the local owner's login looks like anyone else's - so a rule on the login (valid_login)
    cannot stand in for this one. The loopback agent is not counted: admit() does refuse it on a tailnet host once a
    list is configured. The owner's access routes ask this about the principal that pressed
    (limn.security.access_service.apply_managed)."""
    return p.via in ("token", "local-owner")


def admit_listed(listed: PeopleRoles, login: object) -> None:
    """The managed-instance rule: admit a person people.json lists. A refusal is 403 not_member, as under --members-only
    (same text, same page), or people_unreadable while people.json cannot be used, which names that file so the person
    is not told they were left off a list nobody can read."""
    if is_member(listed, login):
        return
    if type(listed) is PeopleUnreadable:
        raise HTTPError(
            403,
            "people.json 을 읽을 수 없어 멤버를 확인할 수 없습니다 — 소유자가 파일을 고쳐야 합니다.",
            reason="people_unreadable",
        )
    raise not_member_refusal(login)


def not_member_refusal(login: object) -> HTTPError:
    """The 403 not_member refusal, with its not-member page: the one answer to a person the instance's member list does
    not hold, under --members-only and on a managed instance alike."""
    return HTTPError(
        403,
        "이 뷰어의 멤버가 아닙니다: %s — 소유자가 `limn member add` 로 추가해야 합니다." % login,
        page=("not-member", {"login": login}),
        reason="not_member",
    )


def check_role(p: Principal, path: str, trash_days: int) -> None:
    """Role rule for state-changing (POST) requests, applied once in the handler before dispatch. A viewer may only
    run computations (/api/pick, /api/revision-build) and ask for the latest release (/api/update/check); an agent may
    use declared actions except confirm; editor and owner may do everything a person could in v0.1, except the bulk-destructive OWNER_POSTS (/api/clear, v0.2.1) and the permanent
    delete from the Trash (OWNER_POST_RE, v0.2.2), which only the owner may call; that refusal quotes trash_days, how
    long the Trash keeps a pin. The member operations (MEMBER_OPERATIONS) are owner-only too. Tokens and the other
    settings are CLI/file level. A refusal raises HTTPError 403 (viewer_only / confirm_by_human / owner_only)."""
    if path in UPDATE_OPERATIONS:
        if not p.update_login() or (path == "/api/update/apply" and p.role != "owner"):
            raise HTTPError(403, "업데이트 권한이 없습니다.", reason="owner_only")
        return
    if p.role == "viewer" and path not in VIEWER_POSTS:
        raise HTTPError(
            403, "보기 권한(viewer)만 있는 계정입니다 — 핀·답글·닫기 같은 변경은 할 수 없습니다.", reason="viewer_only"
        )
    if p.role == "agent" and re.fullmatch(r"/api/pins/\d+/confirm", path):
        raise HTTPError(403, CONFIRM_BY_HUMAN, reason="confirm_by_human")
    if path in OWNER_POSTS and p.role != "owner":
        raise HTTPError(
            403,
            MEMBER_OWNER_ONLY
            if path in MEMBER_OPERATIONS
            else "모든 핀을 지우는 일은 소유자(owner)만 합니다 — 에이전트·편집자는 핀을 하나씩 닫으세요.",
            reason="owner_only",
        )
    if OWNER_POST_RE.fullmatch(path) and p.role != "owner":
        raise HTTPError(
            403,
            "휴지통에서 영구 삭제는 소유자(owner)만 합니다 — 삭제한 핀은 %d일 뒤 저절로 지워집니다." % trash_days,
            reason="owner_only",
        )

    post_operation(path)


# Issuance is confined to the composition root; tests enforce that production imports
# cannot acquire the private constructor key or mint an authority in a feature.
_AUTHORITY_KEY = object()
PIN_OPERATIONS = frozenset(
    {"reply", "close", "reopen", "confirm", "edit", "claim", "unclaim", "drop", "restore", "purge"}
)
DOCUMENT_OPERATIONS = {
    "/api/pin": "add",
    "/api/pick": "pick",
    "/api/rebuild": "rebuild",
    "/api/revision-build": "revision-build",
    "/api/hold": "hold",
    "/api/pair-link": "pair-link",
}
READ_PATHS = frozenset(
    {
        "/",
        "/favicon.ico",
        "/favicon-16.png",
        "/favicon-32.png",
        "/apple-touch-icon.png",
        "/api/version",
        "/sw.js",
        "/md-parse.mjs",
        "/vendor/mermaid/worker.mjs",
        "/viewer.js",
        "/api/build",
        "/pdf",
        "/api/revisions",
        "/api/revision-diff",
        "/api/revision-source",
        "/api/revision-asset",
        "/api/revision-build",
        "/api/revision-pdf",
        "/api/meta",
        "/api/docs",
        "/api/outline-labels",
        "/api/people",
        "/pins.md",
        "/api/pins",
        "/api/pins/dropped",
        "/api/snippet",
        "/api/overlaps",
        "/api/pair",
        "/api/pair-place",
        "/api/source",
        "/api/asset",
    }
)


def post_operation(path: str) -> tuple[str, int | None]:
    """Recognize only declared POST operations; unknown registrations remain denied."""
    if path in DOCUMENT_OPERATIONS:
        return DOCUMENT_OPERATIONS[path], None
    if path == "/api/clear":
        return "clear", None
    if path in UPDATE_OPERATIONS:
        return UPDATE_OPERATIONS[path], None
    if path in MEMBER_OPERATIONS:
        return MEMBER_OPERATIONS[path], None
    match = PIN_ACTION_PATH.fullmatch(path)
    if match and match[2] in PIN_OPERATIONS:
        return match[2], int(match[1])
    raise HTTPError(404, "없는 경로입니다: %s" % path, reason="not_found")


def check_read(path: str, p: Principal) -> None:
    """Admitted principals may read declared paths; new registrations start denied. The paths of OWNER_READS are read
    only by the owner role: any other role or door (an editor, a viewer, a token, the headerless loopback agent) is a
    403 owner_only. The rule is the role alone, as for every other owner-only operation, so the --auth local owner
    (role owner, via local-owner) reads them like a header-vouched owner."""
    if path == "/api/update/status":
        if not p.update_login() or p.role != "owner":
            raise HTTPError(403, ACCESS_READ_OWNER_ONLY, reason="owner_only")
        return
    if path in OWNER_READS:
        if p.role != "owner":
            raise HTTPError(403, ACCESS_READ_OWNER_ONLY, reason="owner_only")
        return
    if path in READ_PATHS or re.fullmatch(r"/api/pins/[0-9]{1,20}", path):
        return
    if path.startswith(("/pages/", "/vendor/pdfjs/", "/vendor/markdown-it/", "/vendor/katex/", "/vendor/pretendard/")):
        return  # These declared resource families validate their leaf names at their sink.
    raise HTTPError(404, "없는 경로입니다: %s" % path, reason="not_found")


def _same_scope(left: object, right: object) -> bool:
    """Compare scoped resources by owner identity and namespace; other owners by identity."""
    if isinstance(left, AuthorityScope) and isinstance(right, AuthorityScope):
        return (
            left.owner is right.owner
            and left.namespace == right.namespace
            and len(left.resources) == len(right.resources)
            and all(a is b for a, b in zip(left.resources, right.resources, strict=True))
        )
    return left is right


@dataclass(frozen=True, init=False)
class PostAuthority(Mapping[str, str]):
    """Immutable attribution and authority for one operation, target and instance.

    Only the authorization issuer constructs this value. Mapping access is a copy-free
    attribution projection for existing record writers; it never grants another action.
    Python cannot seal constructors, so an independent source guard limits issuance.
    """

    _scope: object
    _operation: str
    _target: object
    _actor: tuple[tuple[str, str], ...]
    _role: Role
    _via: Via

    def __init__(self, key: object, scope: object, operation: str, target: object, principal: Principal) -> None:
        """Snapshot a verified principal only when the private issuer key is supplied."""
        if key is not _AUTHORITY_KEY:
            raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
        object.__setattr__(self, "_scope", scope)
        object.__setattr__(self, "_operation", operation)
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_actor", tuple(principal.actor.items()))
        object.__setattr__(self, "_role", principal.role)
        object.__setattr__(self, "_via", principal.via)

    def __getitem__(self, key: str) -> str:
        """Read an attribution field without exposing mutable identity storage."""
        return dict(self._actor)[key]

    def __iter__(self) -> Iterator[str]:
        """Iterate only recorded attribution keys, never scope or role metadata."""
        return (key for key, _ in self._actor)

    def __len__(self) -> int:
        """Return the number of attribution fields."""
        return len(self._actor)

    def allows(self, scope: object, operation: str, target: object) -> bool:
        """Whether this value was issued for exactly this effect: operation on target in scope. A document is the
        target by its resources (_same_scope), a pin by its number."""
        return (
            _same_scope(self._scope, scope)
            and self._operation == operation
            and (
                _same_scope(self._target, target)
                if operation in DOCUMENT_OPERATIONS.values()
                else self._target == target
            )
        )

    @property
    def principal(self) -> Principal:
        """Return a detached identity projection for human/review decisions."""
        return Principal(dict(self._actor), self._role, self._via)


def require_authority(authority: PostAuthority, scope: object, operation: str, target: object) -> None:
    """Refuse forged attribution or reuse for another effect before touching resources."""
    checked_authority(authority, scope, operation, target)


def checked_authority(authority: object, scope: object, operation: str, target: object) -> PostAuthority:
    """authority itself when it is a PostAuthority minted at the HTTP boundary for operation on target in scope; for
    a slice that holds the authority only as an object (it may not import this module). Anything else is 403
    invalid_authority."""
    if type(authority) is not PostAuthority or not authority.allows(scope, operation, target):
        raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
    return authority


def issue_post_authority(
    principal: Principal, path: str, scope: object, document: object | None, trash_days: int
) -> PostAuthority:
    """Issue authority after admission, role policy and final document selection. Only the request guards
    (limn.security.application) call this; test_authority.py refuses any other production module that names it."""
    check_role(principal, path, trash_days)
    operation, pin = post_operation(path)
    target = document if path in DOCUMENT_OPERATIONS else pin
    if path in DOCUMENT_OPERATIONS and document is None:
        raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
    return PostAuthority(_AUTHORITY_KEY, scope, operation, target, principal)


# ---------------------------------------------------------------- agent API tokens (<state>/tokens.json, hashed at rest)


def token_hash(token: str) -> str:
    """The at-rest form of a token: 'sha256:<hex>'. Only this is stored; the plaintext is never written."""
    return "sha256:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


_loads: Callable[[str], object] = json.loads


@final
@dataclass(frozen=True)
class TokensUnreadable:
    """tokens.json exists but cannot be used: it cannot be read, is not UTF-8 JSON, or is not a Limn token file
    ({"tokens": [...]}). `reason` names the file and why. No token is accepted from it, and nothing rewrites it."""

    reason: str


NO_TOKENS_ACCEPTED = "no agent token is accepted until it is fixed"  # what a TokensUnreadable means, for a warning


def read_tokens(path: Path) -> list[TokenRow] | TokensUnreadable:
    """The token entries of the tokens.json at path ([] if absent), or TokensUnreadable."""
    try:
        rows = token_rows(_loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError as e:
        if is_away(path):
            return TokensUnreadable("cannot read %s: %s" % (path, e))
        return []
    # UnicodeDecodeError and JSONDecodeError are ValueErrors; a document nested past the parser's depth raises
    # RecursionError, which is neither (limn.security.access_store and people_store read their files the same way).
    except (OSError, ValueError, RecursionError) as e:
        return TokensUnreadable("cannot read %s: %s" % (path, e))
    return TokensUnreadable("%s is not a Limn token file" % path) if rows is None else rows


def load_tokens(state: Path, strict: bool = False) -> list[TokenRow]:
    """The token entries of <state>/tokens.json (read_tokens), for a command. An unusable file warns on stderr and has
    no entries. strict=True (before rewriting the file) raises ValueError on one instead."""
    read = read_tokens(Path(state) / "tokens.json")
    if type(read) is TokensUnreadable:
        if strict:
            raise ValueError(read.reason)
        print("warning: %s - %s" % (read.reason, NO_TOKENS_ACCEPTED), file=sys.stderr)
        return []
    return read


def token_lookup(token: str, rows: Sequence[TokenRow]) -> TokenRow | None:
    """The entry of rows whose hash matches token, or None. Compares every entry in constant time (hmac.compare_digest)."""
    h = token_hash(token)
    hit: TokenRow | None = None
    for t in rows:
        if hmac.compare_digest(t["hash"].encode("utf-8"), h.encode("utf-8")):
            hit = t
    return hit


def owner_stands(token: TokenRow, roles: Callable[[], PeopleRoles]) -> bool:
    """Whether the person who made this token may still have one: listed, and more than a viewer. Without a maker (`limn
    token create`) it is the server's own. While people.json cannot be used no person's token is accepted."""
    owner = token.get("owner")
    if owner is None:
        return True
    listed = roles()
    return is_member(listed, owner) and person_role(listed, owner) != "viewer"


def agent_name(token: TokenRow) -> str:
    """What a pin shows for the agent of this token: whose it is and on which machine, or the token's own name."""
    owner, device = token.get("owner"), token.get("device")
    return token["name"] if owner is None else "%s의 에이전트 (%s)" % (owner.split("@")[0], device or token["name"])


# The name of an Authorization scheme: the characters of a token in RFC 9110 (5.6.2).
_SCHEME_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
# A Limn token wherever it stands in a header value (limn.administration.token_state issues `limn_` and 43 of these
# characters). Shorter ones are taken for a token too, cut in the copying.
_LIMN_TOKEN_RE = re.compile(r"limn_[A-Za-z0-9_-]{16}")


def bearer_of(headers: Message) -> str | None:
    """The token of an `Authorization: Bearer <token>` header, whatever stands between the two, None when there is no
    Bearer header. Other schemes are not Limn's and are ignored. An empty or repeated Bearer header, a value that
    begins with no scheme at all, and one that carries a Limn token in any other way raise HTTPError 401 bad_bearer -
    they are never read as "no token"."""
    vals = [value.strip() for value in headers.get_all("Authorization") or []]
    if len(vals) > 1:
        raise HTTPError(401, "Authorization: Bearer 헤더가 올바르지 않습니다.", reason="bad_bearer")
    if not vals or not vals[0]:
        return None
    # The scheme ends where its characters do, not at a blank: a pasted no-break space reaches the server as two other
    # characters (a header is read as Latin-1), and as a part of the scheme they would make the token another scheme's
    # and its bearer someone else.
    scheme = _SCHEME_RE.match(vals[0])
    is_bearer = scheme is not None and scheme[0].lower() == "bearer"
    # Another scheme's value is ignored, unless whoever wrote it meant a Limn token: `Bearer` left out, joined to the
    # token or in single quotes is a scheme by its characters.
    if scheme is not None and not is_bearer and _LIMN_TOKEN_RE.search(vals[0]) is None:
        return None
    token = vals[0][scheme.end() :].strip() if scheme is not None and is_bearer else ""
    if not token:
        raise HTTPError(401, "Authorization: Bearer 헤더가 올바르지 않습니다.", reason="bad_bearer")
    return token


# ---------------------------------------------------------------- people.json roles and members


def roles_of(rows: Sequence[PersonRow]) -> dict[str, Role]:
    """{login: role} for every row of people.json (role_value of each row's role field)."""
    return {x["login"]: role_value(x.get("role")) for x in rows}


def people_roles_of(read: list[PersonRow] | PeopleUnreadable) -> PeopleRoles:
    """What a role lookup holds for one read of people.json (limn.security.people_store.load_people): roles_of its rows, or the
    PeopleUnreadable itself - never an empty mapping, which would make everyone the DEFAULT_ROLE (an escalation)."""
    return read if isinstance(read, PeopleUnreadable) else roles_of(read)


def person_role(roles: PeopleRoles, login: str) -> Role:
    """The role of a person a header vouches for: their people.json role, DEFAULT_ROLE when people.json does not list
    them - and viewer for everyone while people.json cannot be used (least privilege). Keeping the roles of an earlier
    good read was considered and rejected: the answer would then depend on the process's history (a restart would
    change it), and tokens.json fails the same way - an unusable file grants nothing."""
    if isinstance(roles, PeopleUnreadable):
        return "viewer"
    return roles.get(login, DEFAULT_ROLE)


def is_member(roles: PeopleRoles, login: object) -> bool:
    """Whether people.json lists login (what --members-only admits besides --allow); never while it cannot be used."""
    return not isinstance(roles, PeopleUnreadable) and login in roles
