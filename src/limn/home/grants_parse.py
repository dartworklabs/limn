"""What an agent's program sends to be let in (OAuth 2.1 as the Model Context Protocol uses it, docs/handbook/home.md,
§에이전트 연결): its registration, the question it has the browser ask, and the code it changes for a token.

Nothing of a registration is stored. The client_id a program gets is the registration itself, written in letters a URL
takes, and it is read again with the same checks every time it comes back. It proves nothing and gives no right: a person
decides by what the page shows of it."""

import base64
import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias
from urllib.parse import SplitResult, urlencode, urlsplit

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.web.errors import InputRejected
from limn.web.request_input import query_values

NAME_MAX = 40  # letters of a program's name, which becomes the agent's
URIS_MAX = 10
CLIENT_MAX = 1600  # letters of a client_id: it has to fit a URL beside everything else
STATE_MAX = 1000
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
# Schemes a browser or the system handles itself, or acts on: no agent's program is opened with them. Those of browsers
# would take the code on to any site, while the page names an app.
NO_PROGRAM = frozenset(
    [
        "about",
        "blob",
        "brave",
        "chrome",
        "data",
        "file",
        "filesystem",
        "firefox",
        "ftp",
        "googlechrome",
        "googlechromes",
        "http",
        "https",
        "intent",
        "javascript",
        "mailto",
        "microsoft-edge",
        "opera",
        "search",
        "search-ms",
        "shell",
        "sms",
        "smb",
        "ssh",
        "tel",
        "vbscript",
        "view-source",
        "ws",
        "wss",
    ]
)
_NO_PROGRAM_STARTS = ("ms-", "x-safari", "x-web-search", "microsoft-edge")
# Letters that print as nothing or as an empty cell: the fillers of Hangul and the blank of Braille.
_BLANK = frozenset("\u115f\u1160\u2800\u3164\uffa0")
_MARKS_MAX = 2  # accents on one letter of a program's name; more would paint over the lines around it
CODE_GRANT = "authorization_code"

_START = "limn-"
_URI = re.compile(r"[A-Za-z0-9!#$%&'()*+,./:;=?@\[\]_~-]{1,500}")  # printable ASCII without spaces, quotes, <, >, \, ^, `, { and }
_HOST = re.compile(r"[a-z0-9.-]{1,253}|[0-9a-f:.]{2,45}")  # as a browser and the page write it: nothing to decode
_ANOTHER = re.compile(r"https?(?::|%3a)", re.IGNORECASE)  # an address inside an address
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]{1,60}")
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
_loads: Callable[[str | bytes], object] = json.loads


@dataclass(frozen=True)
class ThisComputer:
    """The program listens on the computer the browser runs on."""


@dataclass(frozen=True)
class Website:
    """The program is a site."""

    host: str


@dataclass(frozen=True)
class Program:
    """The program is opened by a scheme of its own."""

    scheme: str


Place: TypeAlias = ThisComputer | Website | Program


@dataclass(frozen=True)
class Redirect:
    """Where the browser goes back to."""

    uri: str
    place: Place

    def with_answer(self, fields: Mapping[str, str]) -> str:
        """The address with an answer added to its query."""
        return self.uri + ("&" if "?" in self.uri else "?") + urlencode(fields)

    def same_as(self, other: "Redirect") -> bool:
        """Whether both are one address. A program that listens on this computer takes whatever port is free
        (RFC 8252, 7.3), so its port does not count."""
        if type(self.place) is ThisComputer and type(other.place) is ThisComputer:
            return _without_port(self.uri) == _without_port(other.uri)
        return self.uri == other.uri


@dataclass(frozen=True)
class Client:
    """A program that registered."""

    id: str
    name: str
    redirects: tuple[Redirect, ...]


@dataclass(frozen=True)
class Ask:
    """The question a program has a person's browser ask. state goes back to it as it came."""

    client: Client
    redirect: Redirect
    challenge: str
    state: str | None
    resource: str


@dataclass(frozen=True)
class Exchange:
    """A code brought to be changed for a token."""

    code: str
    client: str
    redirect: str | None
    verifier: str
    resource: str | None


@dataclass(frozen=True)
class NotTaken:
    """What a program sent cannot be used: the error's name in OAuth, and what is wrong, for who wrote the program."""

    error: str
    why: str


def registration(body: object) -> Client | NotTaken:
    """The body of a registration (RFC 7591). Fields that change nothing here are left out of the answer."""
    if not is_object(body):
        return NotTaken("invalid_client_metadata", "the body must be a JSON object")
    sent = body.get("redirect_uris")
    if not is_list(sent) or not 1 <= len(sent) <= URIS_MAX:
        return NotTaken("invalid_redirect_uri", "redirect_uris must be a list of 1 to %d addresses" % URIS_MAX)
    found = [redirect_in(one) for one in sent]
    redirects = tuple(one for one in found if one is not None)
    if len(redirects) != len(found):
        return NotTaken(
            "invalid_redirect_uri", "a redirect must be https, http on this computer, or a program's own scheme"
        )
    return _client(_name(body.get("client_name")), redirects)


def client_in(text: str) -> Client | None:
    """The program a client_id names, or None for one this server did not write."""
    if not text.startswith(_START) or len(text) > CLIENT_MAX:
        return None
    sealed = text.removeprefix(_START)
    try:
        held = _loads(base64.b64decode(sealed + "=" * (-len(sealed) % 4), altchars=b"-_", validate=True))
    except (ValueError, RecursionError):
        return None
    if not is_list(held) or not held:
        return None
    client = registration({"client_name": held[0], "redirect_uris": list(held[1:])})
    match client:
        case NotTaken():
            return None
        case Client():
            return client if client.id == text else None


def redirect_in(value: object) -> Redirect | None:
    """An address a browser may be sent back to, or None."""
    if not is_text(value) or _URI.fullmatch(value) is None or "#" in value:
        return None
    parts = _split(value)
    if parts is None or parts.username is not None or parts.password is not None:
        return None
    host = parts.hostname or ""
    if parts.scheme == "https":
        return None if _HOST.fullmatch(host) is None else Redirect(value, Website(host))
    if parts.scheme == "http" and host in LOOPBACK:
        return Redirect(value, ThisComputer())
    if parts.scheme in NO_PROGRAM or parts.scheme.startswith(_NO_PROGRAM_STARTS):
        return None
    if _SCHEME.fullmatch(parts.scheme) is None or _ANOTHER.search(value) is not None:
        return None
    return Redirect(value, Program(parts.scheme))


def asked_in(query: str) -> Ask | NotTaken:
    """The query of the address a program opens in the browser."""
    match query_values(query):
        case InputRejected():
            return NotTaken("invalid_request", "the query cannot be read")
        case dict() as sent:
            given = {name: values[0] for name, values in sent.items()}
    client = client_in(given.get("client_id", ""))
    if client is None:
        return NotTaken("invalid_client", "client_id is not one this server gave")
    redirect = _registered(client, given.get("redirect_uri"))
    if redirect is None:
        return NotTaken("invalid_request", "redirect_uri is not one the program registered")
    if given.get("response_type") != "code":
        return NotTaken("unsupported_response_type", "response_type must be code")
    challenge = given.get("code_challenge", "")
    if given.get("code_challenge_method") != "S256" or _CHALLENGE.fullmatch(challenge) is None:
        return NotTaken("invalid_request", "code_challenge with code_challenge_method=S256 is required")
    state = given.get("state")
    if state is not None and len(state) > STATE_MAX:
        return NotTaken("invalid_request", "state is too long")
    resource = given.get("resource")
    if resource is None:
        return NotTaken("invalid_target", "resource is required: the address of the MCP server the token is for")
    return Ask(client, redirect, challenge, state, resource)


def exchange_in(raw: bytes) -> Exchange | NotTaken:
    """The form a program changes its code with."""
    match query_values(raw.decode("latin-1")):
        case InputRejected():
            return NotTaken("invalid_request", "the body must be a form, each field once")
        case dict() as sent:
            given = {name: values[0] for name, values in sent.items()}
    if given.get("grant_type") != CODE_GRANT:
        return NotTaken("unsupported_grant_type", "grant_type must be " + CODE_GRANT)
    code, client, verifier = given.get("code"), given.get("client_id"), given.get("code_verifier", "")
    if code is None or client is None or _VERIFIER.fullmatch(verifier) is None:
        return NotTaken("invalid_request", "code, client_id and code_verifier are required")
    return Exchange(code, client, given.get("redirect_uri"), verifier, given.get("resource"))


def _client(name: str, redirects: Sequence[Redirect]) -> Client | NotTaken:
    """The program with its client_id."""
    whole = json.dumps([name, *(one.uri for one in redirects)], ensure_ascii=False, separators=(",", ":")).encode()
    made = _START + base64.urlsafe_b64encode(whole).decode().rstrip("=")
    if len(made) > CLIENT_MAX:
        return NotTaken("invalid_client_metadata", "the name and the addresses are too long together")
    return Client(made, name, tuple(redirects))


def _registered(client: Client, uri: str | None) -> Redirect | None:
    """The address to go back to, if the program registered it. Left out, it is the only one there is."""
    if uri is None:
        return client.redirects[0] if len(client.redirects) == 1 else None
    wanted = redirect_in(uri)
    return wanted if wanted is not None and any(wanted.same_as(one) for one in client.redirects) else None


def _name(value: object) -> str:
    """A program's name on one line, without letters that are not seen."""
    seen: list[str] = []
    marks = 0
    for one in value[: 4 * NAME_MAX] if is_text(value) else "":
        marks = marks + 1 if unicodedata.category(one) in ("Mn", "Me") else 0
        if marks <= _MARKS_MAX:
            seen.append(one if one.isprintable() and one not in _BLANK else " ")
    return " ".join("".join(seen).split())[:NAME_MAX].strip() or "agent"


def _split(uri: str) -> SplitResult | None:
    """The parts of an address, None for one whose host or port is none."""
    try:
        parts = urlsplit(uri)
        _ = parts.port
    except ValueError:
        return None
    return parts


def _without_port(uri: str) -> tuple[str | None, str, str]:
    """What of an address on this computer has to stay the same."""
    parts = urlsplit(uri)
    return parts.hostname, parts.path, parts.query
