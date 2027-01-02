"""What a Model Context Protocol server of Limn answers to one request, whichever way the request came: `limn mcp` on
standard input and output, or a home over HTTP."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TypeAlias

from limn.connect.guide_store import Guide
from limn.connect.home_answer_parse import one_line
from limn.connect.mcp_parse import (
    INVALID_PARAMS,
    NO_SUCH_METHOD,
    SUPPORTED,
    UNSUPPORTED_VERSION,
    Request,
    RequestId,
    agreed_version,
)
from limn.connect.pin_calls_service import Failed, Outcome, Said
from limn.connect.tools_parse import (
    GUIDE_TOOL,
    INSTRUCTIONS,
    TOOLS,
    BadArguments,
    ClaimPin,
    ClosePin,
    ListPapers,
    ListPins,
    NoSuchTool,
    ReadPin,
    ReplyToPin,
    ToolCall,
    tool_call,
)
from limn.platform.json_parse import is_object
from limn.platform.text import is_text

_SKILLS = "io.modelcontextprotocol/skills"
_NO_SUCH_SKILL = "No skill is served at %s"


@dataclass(frozen=True)
class Answered:
    """The result of a request."""

    result: dict[str, object]


@dataclass(frozen=True)
class Refused:
    """The error of a request."""

    code: int
    message: str
    data: dict[str, object] | None = None


@dataclass(frozen=True)
class ToRun:
    """A tool call that is still to be made. `modern` says how its result is written."""

    call: ToolCall
    modern: bool


Reply: TypeAlias = Answered | Refused


@dataclass(frozen=True)
class McpDesk:
    """A server as its clients see it: the release, the tools and how a call of one is read, what an agent is told at the
    start, and the guide, None where the tools come without one."""

    version: str
    tools: tuple[dict[str, object], ...] = TOOLS
    instructions: str = INSTRUCTIONS
    read_call: Callable[[str, dict[str, object]], ToolCall | NoSuchTool | BadArguments] = tool_call
    guide: Guide | None = None

    def modern(self, request: Request) -> Reply | ToRun:
        """A request of the current revision, which stands for itself."""
        kept: dict[str, object] = {"ttlMs": 3_600_000, "cacheScope": "public"}
        if request.method == "server/discover":
            found = {"supportedVersions": list(SUPPORTED), **self._about(modern=True), **kept}
            return self.result(found, modern=True)
        if request.method == "tools/list":
            return self._list_tools(request, kept, modern=True)
        if request.method == "tools/call":
            return self._call_tool(request, modern=True)
        found_skill = None if self.guide is None else self._skills(request, self.guide, kept)
        return found_skill or _no_such_method(request)

    def legacy(self, request: Request) -> Reply | ToRun:
        """A request of a revision with a handshake, but for the handshake itself."""
        if request.method == "ping":
            return Answered({})
        if request.method == "tools/list":
            return self._list_tools(request, {}, modern=False)
        if request.method == "tools/call":
            return self._call_tool(request, modern=False)
        return _no_such_method(request)

    def initialize(self, request: Request) -> Reply:
        """The handshake. Nothing of it has to be remembered to answer what follows."""
        agreed = agreed_version(request)
        if agreed is None:
            return Refused(INVALID_PARAMS, "Invalid params: `protocolVersion` must be a string")
        return Answered({"protocolVersion": agreed, "serverInfo": self._server(), **self._about(modern=False)})

    def result(self, result: dict[str, object], modern: bool) -> Answered:
        """A result in the form of its revision."""
        if not modern:
            return Answered(result)
        meta: dict[str, object] = {"io.modelcontextprotocol/serverInfo": self._server()}
        return Answered({"resultType": "complete", **result, "_meta": meta})

    def outcome(self, outcome: Outcome, modern: bool) -> Answered:
        """The result of a tool call."""
        return self.result(_content(outcome), modern)

    def _server(self) -> dict[str, object]:
        """Who this server is."""
        return {"name": "limn", "version": self.version}

    def _about(self, modern: bool) -> dict[str, object]:
        """What the server can do, and how an agent is to use it."""
        able: dict[str, object] = {"tools": {}}
        if modern and self.guide is not None:
            able |= {"resources": {}, "extensions": {_SKILLS: {}}}
        return {"capabilities": able, "instructions": self.instructions}

    def _list_tools(self, request: Request, more: Mapping[str, object], modern: bool) -> Reply:
        """tools/list. All tools fit one page, so no cursor was ever given out."""
        return self._page(request, {"tools": list(self.tools), **more}, modern)

    def _page(self, request: Request, page: dict[str, object], modern: bool) -> Reply:
        """A list that is always whole."""
        if request.params.get("cursor") is not None:
            return Refused(INVALID_PARAMS, "Invalid params: unknown cursor")
        return self.result(page, modern)

    def _call_tool(self, request: Request, modern: bool) -> Reply | ToRun:
        """tools/call up to the call itself. Arguments a tool does not take are for the model to repair, so they are a
        result; a tool that does not exist is an error."""
        name, arguments = request.params.get("name"), request.params.get("arguments", {})
        if not is_text(name) or not is_object(arguments):
            return Refused(INVALID_PARAMS, "Invalid params: `name` must be a string and `arguments` an object")
        if name == GUIDE_TOOL and self.guide is not None:
            return self.outcome(Said(self.guide.text), modern)
        call = self.read_call(name, arguments)
        match call:
            case NoSuchTool():
                return Refused(INVALID_PARAMS, "Unknown tool: " + one_line(name, 100))
            case BadArguments(why):
                return self.outcome(Failed(why), modern)
            case ListPapers() | ListPins() | ReadPin() | ClaimPin() | ReplyToPin() | ClosePin():
                return ToRun(call, modern)

    def _skills(self, request: Request, guide: Guide, kept: Mapping[str, object]) -> Reply | None:
        """The guide as a skill, for a client that takes skills from servers; None for any other method."""
        if request.method == "skills/list":
            return self._page(request, {"skills": [guide.entry()], **kept}, modern=True)
        if request.method == "resources/list":
            named: dict[str, object] = {"uri": guide.uri, "name": guide.name, "description": guide.description}
            return self._page(request, {"resources": [{**named, "mimeType": "text/markdown"}], **kept}, modern=True)
        if request.method == "resources/templates/list":
            return self._page(request, {"resourceTemplates": [], **kept}, modern=True)
        if request.method not in ("skills/get", "resources/read"):
            return None
        if request.params.get("uri") != guide.uri:
            return Refused(INVALID_PARAMS, _NO_SUCH_SKILL % one_line(request.params.get("uri"), 200))
        if request.method == "skills/get":
            return self.result({"skill": guide.entry(), **kept}, modern=True)
        content = {"uri": guide.uri, "mimeType": "text/markdown", "text": guide.whole}
        return self.result({"contents": [content], **kept}, modern=True)


def unsupported(requested: str) -> Refused:
    """The error for a request of a revision this server does not know."""
    data: dict[str, object] = {"supported": list(SUPPORTED), "requested": requested}
    return Refused(UNSUPPORTED_VERSION, "Unsupported protocol version", data)


def reply_message(number: RequestId, reply: Reply) -> dict[str, object]:
    """The message that answers request `number`."""
    match reply:
        case Answered(result):
            return {"jsonrpc": "2.0", "id": number, "result": result}
        case Refused():
            return error_message(number, reply)


def error_message(number: RequestId | None, refused: Refused) -> dict[str, object]:
    """The message of an error. Without a readable id it has none."""
    error: dict[str, object] = {"code": refused.code, "message": refused.message}
    if refused.data is not None:
        error["data"] = refused.data
    named: dict[str, object] = {} if number is None else {"id": number}
    return {"jsonrpc": "2.0", **named, "error": error}


def _no_such_method(request: Request) -> Refused:
    """The error for a method this server does not have."""
    return Refused(NO_SUCH_METHOD, "Method not found: " + one_line(request.method, 100))


def _content(outcome: Outcome) -> dict[str, object]:
    """What a tool call came to, as its caller reads it."""
    match outcome:
        case Said(text):
            return {"content": [{"type": "text", "text": text}], "isError": False}
        case Failed(text):
            return {"content": [{"type": "text", "text": text}], "isError": True}
