"""JSON-RPC messages of the Model Context Protocol as an agent's program writes them, one a line, and the protocol
version each one speaks.

The current revision is 2026-07-28 (https://modelcontextprotocol.io/specification/2026-07-28). It has no handshake: every
request says its version in `_meta`. Earlier revisions agree on one with `initialize` first."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # the newest first
BATCHING = "2025-03-26"  # the one revision whose servers must take several messages in one array
SUPPORTED = (MODERN, *LEGACY)

PARSE_ERROR, INVALID_REQUEST, NO_SUCH_METHOD, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
UNSUPPORTED_VERSION = -32022

_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
_MOST_IN_BATCH = 32

RequestId: TypeAlias = str | int


@dataclass(frozen=True)
class Request:
    """A message that gets one answer."""

    id: RequestId
    method: str
    params: dict[str, object]


@dataclass(frozen=True)
class Notification:
    """A message that gets none."""

    method: str
    params: dict[str, object]


@dataclass(frozen=True)
class Response:
    """An answer. This server asks nothing, so it belongs to no question."""


@dataclass(frozen=True)
class Malformed:
    """Not a message of the protocol: the error to answer, and the id it is for when one could be read."""

    id: RequestId | None
    code: int
    message: str


Message: TypeAlias = Request | Notification | Response | Malformed


@dataclass(frozen=True)
class Batch:
    """Several messages whose answers go back together."""

    messages: tuple[Message, ...]


@dataclass(frozen=True)
class Modern:
    """The request follows MODERN, without regard to anything sent before."""


@dataclass(frozen=True)
class Legacy:
    """The request names a revision with a handshake."""


@dataclass(frozen=True)
class Undeclared:
    """The request names no version, as those of a session that began with `initialize`."""


@dataclass(frozen=True)
class UnsupportedVersion:
    """The request names a revision this server does not know."""

    requested: str


@dataclass(frozen=True)
class BadMeta:
    """The metadata every request of the current revision carries is incomplete, and what it lacks."""

    why: str


def read_message(raw: bytes) -> Message | Batch:
    """The message of one line."""
    try:
        value = _load(raw)
        if b"\\ud" in raw.lower():
            json.dumps(
                value, ensure_ascii=False
            ).encode()  # raises for half of a surrogate pair, which no answer can hold
    except (ValueError, RecursionError):
        return Malformed(None, PARSE_ERROR, "Parse error: a message is one line of UTF-8 JSON without duplicate keys")
    if not is_list(value):
        return _message(value)
    if not 1 <= len(value) <= _MOST_IN_BATCH:
        return Malformed(None, INVALID_REQUEST, "Invalid request: a batch holds 1 to %d messages" % _MOST_IN_BATCH)
    return Batch(tuple(_message(one) for one in value))


def version_of(request: Request) -> Modern | Legacy | Undeclared | UnsupportedVersion | BadMeta:
    """Which revision a request says it follows."""
    meta = request.params.get("_meta")
    if meta is None:
        return Undeclared()
    if not is_object(meta):
        return BadMeta("_meta must be an object")
    if _VERSION_KEY not in meta:
        return BadMeta("_meta lacks %s" % _VERSION_KEY) if _CAPABILITIES_KEY in meta else Undeclared()
    version = meta[_VERSION_KEY]
    if not is_text(version):
        return BadMeta("%s must be a string" % _VERSION_KEY)
    if version in LEGACY:
        return Legacy()
    if version != MODERN:
        return UnsupportedVersion(version[:100])
    if not is_object(meta.get(_CAPABILITIES_KEY)):
        return BadMeta("_meta lacks %s, an object" % _CAPABILITIES_KEY)
    return Modern()


def agreed_version(request: Request) -> str | None:
    """The revision an `initialize` request gets: the one it asks for, or the newest one with a handshake when that is
    not known here. None when it asks for none."""
    asked = request.params.get("protocolVersion")
    if not is_text(asked):
        return None
    return asked if asked in LEGACY else LEGACY[0]


def cancelled_id(notification: Notification) -> RequestId | None:
    """The request a `notifications/cancelled` names, or None."""
    return _id(notification.params.get("requestId"))


def _unique(pairs: Sequence[tuple[str, object]]) -> dict[str, object]:
    """An object whose keys are all different; ValueError otherwise. Two readers could take a different one of two."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def _no_constant(name: str) -> object:
    """NaN and the infinities are no JSON."""
    raise ValueError(name)


_decoder = json.JSONDecoder(object_pairs_hook=_unique, parse_constant=_no_constant)
_decode: Callable[[str], object] = _decoder.decode


def _load(raw: bytes) -> object:
    """The JSON value of a line. ValueError or RecursionError when it holds none."""
    return _decode(raw.decode("utf-8").strip())


def _id(value: object) -> RequestId | None:
    """A request's id, or None for what is none: the protocol has no null, fractional or boolean one."""
    return value if isinstance(value, (str, int)) and not isinstance(value, bool) else None


def _message(value: object) -> Message:
    """One message of a line or a batch."""
    if not is_object(value):
        return Malformed(None, INVALID_REQUEST, "Invalid request: a message is a JSON object")
    number = _id(value.get("id"))
    if value.get("jsonrpc") != "2.0":
        return Malformed(number, INVALID_REQUEST, 'Invalid request: "jsonrpc" must be "2.0"')
    method = value.get("method")
    if method is None and ("result" in value or "error" in value):
        return Response()
    if not is_text(method):
        return Malformed(number, INVALID_REQUEST, 'Invalid request: "method" must be a string')
    if "id" in value and number is None:
        return Malformed(None, INVALID_REQUEST, 'Invalid request: "id" must be a string or an integer')
    params = value.get("params", {})
    if not is_object(params):
        # A notification gets no answer, whatever is wrong with it.
        return Response() if number is None else Malformed(number, INVALID_PARAMS, '"params" must be an object')
    return Notification(method, params) if number is None else Request(number, method, params)
