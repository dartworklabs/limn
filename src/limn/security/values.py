"""Immutable resource identity shared by authorization and document selection."""

import ipaddress
import re
from dataclasses import dataclass
from typing import Literal, TypeAlias, TypeGuard, get_args

# What access.json says: the flag is on, off (or absent), or the file exists but cannot be used (fail closed).
ManagedAccess: TypeAlias = Literal["managed", "not-managed", "unusable"]


@dataclass(frozen=True)
class AuthorityScope:
    """A run resource identity plus its immutable storage namespace.

    A pin store is reconstructed per call; its runtime lock and resolved state
    directory identify the same resource without caching mutable settings. Additional
    resource references are retained and compared by identity, never mutable equality.
    """

    owner: object
    namespace: object
    resources: tuple[object, ...] = ()


LOCAL_LOGIN = "local"
# POST /api/pins/<id>/<action>: the check of who may ask and the dispatch read the same id and action out of a path.
# A home's one answer, a 404, for a paper that is not there and for one that whoever asks may not see.
# It does not name the paper, whose id an address of before would give away.
NO_SUCH_PAPER = "없는 논문입니다."
NO_PAPER = "no_such_paper"  # the reason of that answer: the browser drops the copies it keeps of the paper
PIN_ACTION_PATH = re.compile(r"/api/pins/([0-9]{1,20})/([a-z]+)")
CONFIRM_BY_HUMAN = "확인은 사람이 합니다 — 테일넷 신원으로 접속해 뷰어에서 [확인]을 누르세요."

AGENT_LOGIN_PREFIX = "agent:"  # API-token principals are {"login": "agent:<token name>", "name": "<token name>"}
LOGIN_MAX = 200
NAME_MAX = 100

# The roles are a closed type: a comparison with a value outside it is a type error (basedpyright's
# reportUnnecessaryComparison and reportUnnecessaryContains). Text from outside - people.json, the command line -
# becomes a role only through is_role / role_value; ROLES is the runtime side of the same set.
Role: TypeAlias = Literal["owner", "editor", "viewer", "agent"]  # what a principal may change (check_role)
ROLES: tuple[Role, ...] = get_args(Role)
DEFAULT_ROLE: Role = "editor"  # a person without a role field - every v0.1 person


# Where a request's identity came from, as pins.md names it (docs/handbook/api.md §pins.md 요청자 줄): how identify()
# knew the principal (access.Via), with a header told apart by the identity provider (access.identity_source). A closed
# type, so a comparison with a value outside it fails the type check.
IdentitySource: TypeAlias = Literal["tailnet-header", "proxy-header", "local-owner", "token", "loopback-agent"]
# The sources that carry a person's identity: a write through them is recorded as that person, not as an agent.
PERSON_SOURCES: frozenset[IdentitySource] = frozenset({"tailnet-header", "proxy-header", "local-owner"})

# The identity provider is a closed type as the role is: text becomes one only through is_auth_provider.
AuthProvider: TypeAlias = Literal["tailscale", "local", "trusted-proxy"]  # the identity provider of an instance
# ...and of a paper server under a home, whose people the home has already identified (docs/adr/0167). No option names it:
# only a launch file makes a server believe these headers, and then only from its unix socket.
IdentityProvider: TypeAlias = AuthProvider | Literal["home"]
AUTH_PROVIDERS: tuple[AuthProvider, ...] = get_args(AuthProvider)
IPNetwork: TypeAlias = ipaddress.IPv4Network | ipaddress.IPv6Network
HostEntry: TypeAlias = tuple[str, int | None]  # one --public-host: (lowercase name, port or None)
# What a unix socket's connection says in place of an address: who may connect is decided by the socket's folder.
UNIX_PEER = "unix"
# The headers a home states a person in, each percent-encoded UTF-8 (home_headers, home_actor). The home drops what a
# client sends under these names.
HOME_LOGIN = "X-Limn-Login"
HOME_NAME = "X-Limn-Name"
HOME_PICTURE = "X-Limn-Picture"
HOME_HEADERS = (HOME_LOGIN, HOME_NAME, HOME_PICTURE)


def valid_login(login: object) -> bool:
    """A person's login: non-empty, printable, no whitespace anywhere (a tailnet login is an e-mail address or
    user@github; --local-user and LOCAL_USER already required this), not the agent's 'local' or 'agent:...'. The same rule
    for identity headers, --local-user and `limn member add` (v0.2.1: 'bad login' used to be accepted by the CLI)."""
    return (
        type(login) is str
        and 0 < len(login) <= LOGIN_MAX
        and login.isprintable()
        and not any(c.isspace() for c in login)
        and login != LOCAL_LOGIN
        and not login.startswith(AGENT_LOGIN_PREFIX)
    )


def is_role(v: object) -> TypeGuard[Role]:
    """Is v one of the four role names (ROLES)?"""
    return type(v) is str and v in ROLES


# The roles the viewer's screens may give a person: owner and agent are made elsewhere (the first owner with the command
# line, agents with tokens), so a screen can never raise anyone's privilege.
SETTABLE_ROLES: tuple[Role, ...] = ("viewer", "editor")


def is_settable_role(v: object) -> TypeGuard[Role]:
    """Is v a role a screen may give: viewer or editor (SETTABLE_ROLES)?"""
    return type(v) is str and v in SETTABLE_ROLES


def role_value(v: object) -> Role:
    """A people.json role field -> the role. Missing = editor (every v0.1 person); an unknown value = viewer (fail closed)."""
    if v is None:
        return DEFAULT_ROLE
    return v if is_role(v) else "viewer"


def is_auth_provider(v: object) -> TypeGuard[AuthProvider]:
    """Is v one of the identity provider names (AUTH_PROVIDERS)?"""
    return v in AUTH_PROVIDERS
