"""`limn mcp`: a Model Context Protocol server on standard input and output, for one agent's program.

The main thread reads messages and answers everything that needs no network. Tool calls wait for one worker, so a slow
close keeps neither a ping nor a cancellation waiting. Only the protocol is written to standard output."""

import json
import os
import queue
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.connect.checkout_service import checkout_here
from limn.connect.home_answer_parse import one_line
from limn.connect.home_call_service import HomeLine, OwnListener
from limn.connect.links_store import Links
from limn.connect.mcp_parse import (
    BATCHING,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MODERN,
    NO_SUCH_METHOD,
    SUPPORTED,
    UNSUPPORTED_VERSION,
    BadMeta,
    Batch,
    Legacy,
    Malformed,
    Message,
    Modern,
    Notification,
    Request,
    RequestId,
    Response,
    Undeclared,
    UnsupportedVersion,
    agreed_version,
    cancelled_id,
    read_message,
    version_of,
)
from limn.connect.pin_calls_service import Failed, Outcome, PinCalls, Said
from limn.connect.tools_parse import (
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

MOST_BYTES = 1_048_576  # of one message
_MOST_WAITING = 32  # tool calls that wait for the worker
_LAST_CALLS = 5.0  # seconds that calls under way get after the agent has closed the input

_HELP = """\
usage: limn mcp

Serve the pins of the connected papers as MCP tools on standard input and output. An agent's program starts it; register
it once with `claude mcp add limn -- limn mcp` or `codex mcp add limn -- limn mcp`. Connect a home first: limn connect.

Tools: list_papers, list_pins, read_pin, claim_pin, reply_to_pin, close_pin. Without the `paper` argument a tool takes the
paper whose GitHub repository the working directory is a clone of.
"""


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


@dataclass
class Waiting:
    """A request whose answer is not written yet. The agent may cancel it: then none is."""

    request: Request
    cancelled: bool = False


@dataclass(frozen=True)
class Job:
    """What the worker does next: the messages of one line, and whether they came as a batch."""

    messages: tuple[Waiting | Malformed, ...]
    batch: bool


Reply: TypeAlias = Answered | Refused


@dataclass
class Session:
    """One agent's conversation. `write` puts one line out, `run` makes a tool call."""

    write: Callable[[str], None]
    run: Callable[[ToolCall], Outcome]
    version: str
    agreed: str | None = None  # the revision of the handshake, once there was one
    jobs: "queue.Queue[Job | None]" = field(default_factory=lambda: queue.Queue(_MOST_WAITING))
    waiting: dict[RequestId, Waiting] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def take(self, raw: bytes) -> None:
        """Answer one line, or put it up for the worker."""
        if not raw.strip():
            return
        message = read_message(raw)
        match message:
            case Batch(messages):
                if self.agreed == BATCHING:
                    self._take_batch(messages)
                else:
                    self._send(_error(None, Refused(INVALID_REQUEST, "Invalid request: send one message a line")))
            case Malformed(number, code, why):
                self._send(_error(number, Refused(code, why)))
            case Notification():
                self._note(message)
            case Response():
                pass
            case Request():
                self._take_request(message)

    def too_long(self) -> None:
        """Answer a line of more than MOST_BYTES, which was not kept."""
        why = "Invalid request: a message may have at most %d bytes" % MOST_BYTES
        self._send(_error(None, Refused(INVALID_REQUEST, why)))

    def work(self) -> None:
        """The worker: make the calls one after another until the end is put up."""
        while (job := self.jobs.get()) is not None:
            answers = [answer for one in job.messages if (answer := self._worked(one)) is not None]
            if job.batch and answers:
                self._send(answers)
            elif answers:
                self._send(answers[0])

    def _note(self, notification: Notification) -> None:
        """A cancellation is the one notification that changes anything here."""
        if notification.method == "notifications/cancelled":
            number = cancelled_id(notification)
            with self.lock:
                if number is not None and number in self.waiting:
                    self.waiting[number].cancelled = True

    def _take_request(self, request: Request) -> None:
        """Answer a request at once, or let the worker do it when it is a tool call."""
        answer = self._answer(request)
        match answer:
            case Answered() | Refused():
                self._send(_reply(request.id, answer))
            case ToRun():
                self._put((request,), batch=False)

    def _take_batch(self, messages: Sequence[Message]) -> None:
        """Let the worker answer a whole batch. Its notifications count at once."""
        for message in messages:
            match message:
                case Notification():
                    self._note(message)
                case Request() | Malformed() | Response():
                    pass
        wanted = tuple(_askers(messages))
        if wanted:
            self._put(wanted, batch=True)

    def _put(self, messages: Sequence[Request | Malformed], batch: bool) -> None:
        """Put messages up for the worker, unless an id is in use or too much waits already."""
        entries: list[Waiting | Malformed] = []
        refused: list[dict[str, object]] = []
        with self.lock:
            for message in messages:
                match message:
                    case Malformed():
                        entries.append(message)
                    case Request(number):
                        if number in self.waiting:
                            why = Refused(INVALID_REQUEST, "Invalid request: this id is in use by another request")
                            refused.append(_error(number, why))
                            continue
                        self.waiting[number] = Waiting(message)
                        entries.append(self.waiting[number])
        try:
            if entries:
                self.jobs.put_nowait(Job(tuple(entries), batch))
        except queue.Full:
            for entry in entries:
                match entry:
                    case Waiting(request):
                        with self.lock:
                            self.waiting.pop(request.id, None)
                        refused.append(_error(request.id, Refused(INTERNAL_ERROR, "Too many calls wait; try again")))
                    case Malformed(number, code, why):
                        refused.append(_error(number, Refused(code, why)))
        for error in refused:
            self._send(error)

    def _worked(self, entry: Waiting | Malformed) -> dict[str, object] | None:
        """The answer to one message, or None when it was cancelled."""
        match entry:
            case Malformed(number, code, why):
                return _error(number, Refused(code, why))
            case Waiting(request):
                reply = None if entry.cancelled else self._reply(request)
                with self.lock:
                    self.waiting.pop(request.id, None)
                    return None if reply is None or entry.cancelled else _reply(request.id, reply)

    def _reply(self, request: Request) -> Reply:
        """The whole answer to a request, its tool call made."""
        try:
            answer = self._answer(request)
            match answer:
                case Answered() | Refused():
                    return answer
                case ToRun(call, modern):
                    return self._result(_content(self.run(call)), modern)
        except Exception as error:  # a defect here must not end the agent's session, nor show what was in hand
            print("limn mcp: internal error (%s)" % type(error).__name__, file=sys.stderr, flush=True)
            return Refused(INTERNAL_ERROR, "Internal error")

    def _answer(self, request: Request) -> Reply | ToRun:
        """What a request gets, by the revision it follows."""
        match version_of(request):
            case UnsupportedVersion(requested):
                data: dict[str, object] = {"supported": list(SUPPORTED), "requested": requested}
                return Refused(UNSUPPORTED_VERSION, "Unsupported protocol version", data)
            case BadMeta(why):
                return Refused(INVALID_PARAMS, "Invalid params: " + why)
            case Modern():
                return self._modern(request)
            case Legacy():
                return self._legacy(request)
            case Undeclared():
                if self.agreed is None and request.method not in ("initialize", "ping"):
                    why = "send `initialize` first, or name the protocol version in `_meta` (%s)" % MODERN
                    return Refused(INVALID_PARAMS, "Invalid params: " + why)
                return self._legacy(request)

    def _modern(self, request: Request) -> Reply | ToRun:
        """A request of the current revision, which stands for itself."""
        kept: dict[str, object] = {"ttlMs": 3_600_000, "cacheScope": "public"}
        if request.method == "server/discover":
            found = {"supportedVersions": list(SUPPORTED), **self._about(), **kept}
            return self._result(found, modern=True)
        if request.method == "tools/list":
            return self._list_tools(request, kept, modern=True)
        if request.method == "tools/call":
            return self._call_tool(request, modern=True)
        return Refused(NO_SUCH_METHOD, "Method not found: " + one_line(request.method, 100))

    def _legacy(self, request: Request) -> Reply | ToRun:
        """A request of a revision with a handshake."""
        if request.method == "initialize":
            return self._initialize(request)
        if request.method == "ping":
            return Answered({})
        if request.method == "tools/list":
            return self._list_tools(request, {}, modern=False)
        if request.method == "tools/call":
            return self._call_tool(request, modern=False)
        return Refused(NO_SUCH_METHOD, "Method not found: " + one_line(request.method, 100))

    def _initialize(self, request: Request) -> Reply:
        """The handshake, once."""
        if self.agreed is not None:
            return Refused(INVALID_REQUEST, "Invalid request: the session is initialized already")
        agreed = agreed_version(request)
        if agreed is None:
            return Refused(INVALID_PARAMS, "Invalid params: `protocolVersion` must be a string")
        self.agreed = agreed
        return Answered({"protocolVersion": agreed, "serverInfo": self._server(), **self._about()})

    def _server(self) -> dict[str, object]:
        """Who this server is."""
        return {"name": "limn", "version": self.version}

    def _about(self) -> dict[str, object]:
        """What the server can do, and how an agent is to use it."""
        return {"capabilities": {"tools": {}}, "instructions": INSTRUCTIONS}

    def _list_tools(self, request: Request, more: Mapping[str, object], modern: bool) -> Reply:
        """tools/list. All tools fit one page, so no cursor was ever given out."""
        if request.params.get("cursor") is not None:
            return Refused(INVALID_PARAMS, "Invalid params: unknown cursor")
        return self._result({"tools": list(TOOLS), **more}, modern)

    def _call_tool(self, request: Request, modern: bool) -> Reply | ToRun:
        """tools/call up to the call itself. Arguments a tool does not take are for the model to repair, so they are a
        result; a tool that does not exist is an error."""
        name, arguments = request.params.get("name"), request.params.get("arguments", {})
        if not is_text(name) or not is_object(arguments):
            return Refused(INVALID_PARAMS, "Invalid params: `name` must be a string and `arguments` an object")
        call = tool_call(name, arguments)
        match call:
            case NoSuchTool():
                return Refused(INVALID_PARAMS, "Unknown tool: " + one_line(name, 100))
            case BadArguments(why):
                return self._result(_content(Failed(why)), modern)
            case ListPapers() | ListPins() | ReadPin() | ClaimPin() | ReplyToPin() | ClosePin():
                return ToRun(call, modern)

    def _result(self, result: dict[str, object], modern: bool) -> Answered:
        """A result in the form of its revision."""
        if not modern:
            return Answered(result)
        meta: dict[str, object] = {"io.modelcontextprotocol/serverInfo": self._server()}
        return Answered({"resultType": "complete", **result, "_meta": meta})

    def _send(self, message: object) -> None:
        """Write one message as one line."""
        self.write(json.dumps(message))


def _askers(messages: Sequence[Message]) -> Sequence[Request | Malformed]:
    """The messages of a batch that get an answer. A batch cannot open a session."""
    wanted: list[Request | Malformed] = []
    for message in messages:
        match message:
            case Request(number, "initialize"):
                wanted.append(Malformed(number, INVALID_REQUEST, "Invalid request: `initialize` cannot be in a batch"))
            case Request() | Malformed():
                wanted.append(message)
            case Notification() | Response():
                pass
    return wanted


def _content(outcome: Outcome) -> dict[str, object]:
    """The result of a tool call."""
    match outcome:
        case Said(text):
            return {"content": [{"type": "text", "text": text}], "isError": False}
        case Failed(text):
            return {"content": [{"type": "text", "text": text}], "isError": True}


def _reply(number: RequestId, reply: Reply) -> dict[str, object]:
    """The message that answers request `number`."""
    match reply:
        case Answered(result):
            return {"jsonrpc": "2.0", "id": number, "result": result}
        case Refused():
            return _error(number, reply)


def _error(number: RequestId | None, refused: Refused) -> dict[str, object]:
    """The message of an error. Without a readable id it has none."""
    error: dict[str, object] = {"code": refused.code, "message": refused.message}
    if refused.data is not None:
        error["data"] = refused.data
    named: dict[str, object] = {} if number is None else {"id": number}
    return {"jsonrpc": "2.0", **named, "error": error}


def serve(source: int, session: Session) -> None:
    """Read messages from the descriptor `source` until it ends. A call under way then gets a little time to end, and is
    left behind after it."""
    worker = threading.Thread(target=session.work, daemon=True)
    worker.start()
    kept, skipping = b"", False
    while chunk := os.read(source, 65536):
        *lines, rest = (kept + chunk).split(b"\n")
        for line in lines:
            if skipping:
                skipping = False
            elif len(line) > MOST_BYTES:
                session.too_long()
            else:
                session.take(line)
        kept = rest
        if len(kept) > MOST_BYTES:
            if not skipping:
                session.too_long()
            kept, skipping = b"", True
        elif skipping:
            kept = b""
    if kept:
        session.take(kept)
    with suppress(queue.Full):
        session.jobs.put(None, timeout=_LAST_CALLS)
        worker.join(_LAST_CALLS)


def cmd_mcp(argv: Sequence[str], config: Path, version: str, own_listener: OwnListener) -> int:
    """`limn mcp` -> exit status. What this process and its children print by mistake goes to standard error: the
    protocol has a descriptor of its own. An agent that goes away in the middle of an answer ends the command."""
    if argv:
        asked = argv[0] in ("-h", "--help")
        print(_HELP, end="", file=sys.stdout if asked else sys.stderr)
        return 0 if asked else 2
    if sys.stdin is None or sys.stdout is None:
        print("limn: limn mcp speaks over standard input and output, and one of them is closed", file=sys.stderr)
        return 1
    if sys.stdin.isatty():
        print("limn: an agent's program starts `limn mcp`; see limn mcp --help. Ctrl+D ends it.", file=sys.stderr)
    source, sink = os.dup(0), os.dup(1)
    for descriptor in (source, sink):  # some programs hand over their own, set not to wait
        os.set_blocking(descriptor, True)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    os.dup2(2, 1)
    calls = PinCalls(Links(config), HomeLine(own_listener), checkout_here)
    writing = threading.Lock()

    def write(text: str) -> None:
        """Put out one line whole, without any token that was read."""
        for token in tuple(calls.used):
            text = text.replace(token, "[token]")
        rest = memoryview(text.encode("ascii") + b"\n")
        try:
            with writing:
                while rest:
                    rest = rest[os.write(sink, rest) :]
        except BrokenPipeError:
            os._exit(0)  # nobody reads any more, and the other thread may sit in a long request

    serve(source, Session(write, calls.run, version))
    return 0
