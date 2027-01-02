"""The Model Context Protocol server of a home, over HTTP: one message in, its status and answer out. Nothing is kept
between two messages, so a client of any revision may talk to it, and any of its requests may be the first.

The transport is https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http; every answer
is one JSON document."""

import base64
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from limn.connect.address_parse import BadAddress, home_address
from limn.connect.checkout_service import NoCheckout
from limn.connect.guide_store import read_guide
from limn.connect.home_call_service import AnswerLost, Asked, Reached, TooLong
from limn.connect.mcp_parse import (
    BATCHING,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MODERN,
    NO_SUCH_METHOD,
    UNSUPPORTED_VERSION,
    BadMeta,
    Batch,
    Legacy,
    Malformed,
    Modern,
    Notification,
    Request,
    Response,
    Undeclared,
    UnsupportedVersion,
    read_message,
    version_of,
)
from limn.connect.mcp_reply_service import (
    Answered,
    McpDesk,
    Refused,
    Reply,
    ToRun,
    error_message,
    reply_message,
    unsupported,
)
from limn.connect.pin_calls_service import PinCalls, Wording
from limn.connect.tools_parse import SERVED_INSTRUCTIONS, SERVED_TOOLS, served_call
from limn.connect.values import AgentToken, HomeAddress
from limn.platform.private_token import NoTokenFile, StoredToken
from limn.platform.server_call import Answer
from limn.platform.text import is_text, one_reason

HEADER_MISMATCH = -32020
# The headers that repeat what the body says, so that a proxy can tell requests apart without reading them.
VERSION_HEADER, METHOD_HEADER, NAME_HEADER = "MCP-Protocol-Version", "Mcp-Method", "Mcp-Name"
_NAMED_BY = {"tools/call": "name", "resources/read": "uri", "prompts/get": "name"}
_STATUS = {NO_SUCH_METHOD: 404, UNSUPPORTED_VERSION: 400, INVALID_REQUEST: 400, HEADER_MISMATCH: 400}
_MOST_PATIENCE = 240.0  # seconds: a program that waits for an answer's first byte gives up after about five minutes

_WORDING = Wording(
    "%s is not this server. list_papers gives its papers.",
    "%s does not accept this token any more. Ask the user to connect Limn again.",
    "Name the paper: give `repository`, the output of `git remote get-url origin`, or `paper`.",
    "This server has no paper of that repository that you may see, so name the `paper`, or ask the user.",
)

# One request to the home itself: its method, its path, its body as JSON or none, and how long its answer may take.
# ConnectionError when nobody knows whether it was done.
Inside = Callable[[str, str, bytes, float], Answer]


class Exchange(NamedTuple):
    """What goes back for a message: the HTTP status, and the message to send or None."""

    status: int
    message: object | None


@dataclass(frozen=True)
class _ThisHome:
    """The one home the tools may ask. Who asks is settled already, so no token is handled here."""

    address: HomeAddress

    def homes(self) -> tuple[HomeAddress, ...]:
        """This one."""
        return (self.address,)

    def read(self, home: HomeAddress) -> StoredToken | NoTokenFile:
        """Something that stands for the token, for this home alone."""
        return StoredToken("") if home == self.address else NoTokenFile()


@dataclass(frozen=True)
class _InsideLine:
    """Asks the home without a wire between."""

    inside: Inside

    def ask(
        self,
        home: HomeAddress,
        method: str,
        path: str,
        token: AgentToken | None = None,
        body: Mapping[str, object] | None = None,
        patience: float = 30.0,
        most: int = 2_000_000,
    ) -> Asked:
        """Ask it in the name of whoever sent the message. home and token were chosen by _ThisHome, which has one."""
        del home, token
        raw = b"" if body is None else json.dumps(body).encode()
        try:
            answer = self.inside(method, path, raw, min(patience, _MOST_PATIENCE))
        except ConnectionError as error:
            return AnswerLost(one_reason(error) or type(error).__name__)
        return TooLong() if len(answer.body) > most else Reached(answer)


def served_message(
    address: str, version: str, raw: bytes, header: Callable[[str], str | None], inside: Inside
) -> Exchange:
    """Answer one POST to a home at address. raw is its body, header gives its headers."""
    home = home_address(address)
    match home:
        case BadAddress():
            return Exchange(500, error_message(None, Refused(INTERNAL_ERROR, "This server's address is not known")))
        case HomeAddress():
            pass
    calls = PinCalls(_ThisHome(home), _InsideLine(inside), NoCheckout, _WORDING)
    desk = McpDesk(version, SERVED_TOOLS, SERVED_INSTRUCTIONS, served_call, read_guide())
    message = read_message(raw)
    match message:
        case Batch(messages):
            if header(VERSION_HEADER) not in (None, BATCHING):
                return _refused(None, Refused(INVALID_REQUEST, "Invalid request: send one message a request"))
            several = [_exchange(one, desk, calls, header).message for one in messages]
            said = [one for one in several if one is not None]
            return Exchange(200, said) if said else Exchange(202, None)
        case Malformed() | Notification() | Response() | Request():
            return _exchange(message, desk, calls, header)


def _exchange(
    message: Request | Notification | Response | Malformed,
    desk: McpDesk,
    calls: PinCalls,
    header: Callable[[str], str | None],
) -> Exchange:
    """What goes back for one message."""
    match message:
        case Malformed(number, code, why):
            return Exchange(400, error_message(number, Refused(code, why)))
        case Notification() | Response():
            return Exchange(202, None)
        case Request(number):
            answer = _answer(message, desk, header)
            match answer:
                case ToRun(call, modern):
                    return Exchange(200, reply_message(number, desk.outcome(calls.run(call), modern)))
                case Answered():
                    return Exchange(200, reply_message(number, answer))
                case Refused():
                    return _refused(message, answer)
                case Exchange():
                    return answer


def _answer(request: Request, desk: McpDesk, header: Callable[[str], str | None]) -> Reply | ToRun | Exchange:
    """What a request gets, by the revision it follows."""
    match version_of(request):
        case UnsupportedVersion(requested):
            return unsupported(requested)
        case BadMeta(why):
            return Exchange(400, error_message(request.id, Refused(INVALID_PARAMS, "Invalid params: " + why)))
        case Modern():
            wrong = _header_fault(request, header)
            return desk.modern(request) if wrong is None else Refused(HEADER_MISMATCH, "Header mismatch: " + wrong)
        case Legacy() | Undeclared():
            if header(VERSION_HEADER) == MODERN:
                return Refused(INVALID_REQUEST, "Invalid params: _meta must name the protocol version and capabilities")
            return desk.initialize(request) if request.method == "initialize" else desk.legacy(request)


def _header_fault(request: Request, header: Callable[[str], str | None]) -> str | None:
    """Which header of a request of the current revision is missing or says something else than the body."""
    expected: dict[str, object] = {VERSION_HEADER: MODERN, METHOD_HEADER: request.method}
    if request.method in _NAMED_BY:
        expected[NAME_HEADER] = request.params.get(_NAMED_BY[request.method])
    for name, value in expected.items():
        if is_text(value) and _plain(header(name)) != value:
            return name
    return None


def _plain(value: str | None) -> str | None:
    """A header's value, decoded when it was written as =?base64?...?= for letters a header cannot hold."""
    if value is None or not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    try:
        return base64.b64decode(value[9:-2], validate=True).decode()
    except ValueError:
        return None


def _refused(request: Request | None, refused: Refused) -> Exchange:
    """An error with its HTTP status. One about what a method was given is an answer to it, with 200."""
    number = None if request is None else request.id
    return Exchange(_STATUS.get(refused.code, 200), error_message(number, refused))
