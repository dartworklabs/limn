"""Recognize complete, unambiguous transport values before feature parsing."""

import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from typing import TypeGuard
from urllib.parse import parse_qsl

from limn.web.errors import InputRejected

# A request's header block: fields, each `name:value` and the lines that continue it (a leading space or tab), then the
# empty line. A line ends in CRLF or LF, and a CR anywhere else is no part of one.
_HEADER_BLOCK = re.compile(rb"(?:[!-9;-~]+:[^\r\n]*\r?\n(?:[ \t][^\r\n]*\r?\n)*)*\r?\n")


def header_block(raw: bytes) -> bool:
    """Whether raw, the bytes from the request line's end through the header block's, is a whole header block.

    The header parser is a mail parser and repairs what it is given: it stops at a line without a name or a colon and at
    a lone CR it takes for the empty line, and it drops a first line that continues nothing, a line that starts with
    `From ` or a colon. It reads a block cut off by the end of the connection as a complete one. Each hides headers the
    client sent without a common sign on the result, so the bytes are what has to be recognized. In a block this accepts
    the parser returns every line."""
    return _HEADER_BLOCK.fullmatch(raw) is not None


_loads: Callable[..., object] = json.loads


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build one JSON object, rejecting repeated decoded keys at any nesting depth."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _constant(_name: str) -> None:
    """Reject Python's nonstandard NaN and infinity JSON extensions."""
    raise ValueError("non-JSON numeric constant")


def _finite_float(value: str) -> float:
    """Reject exponent overflow instead of introducing infinity into valid JSON data."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite JSON number")
    return number


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """A JSON object, as _object makes one."""
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    """A JSON list."""
    return isinstance(value, list)


def _unicode_scalars(value: object) -> None:
    """Require every decoded string, including keys, to encode as valid UTF-8."""
    if isinstance(value, str):
        value.encode("utf-8")
    elif _is_object(value):
        for key, item in value.items():
            _unicode_scalars(key)
            _unicode_scalars(item)
    elif _is_list(value):
        for item in value:
            _unicode_scalars(item)


def json_object(raw: bytes) -> dict[str, object] | InputRejected:
    """Decode an object without duplicate keys or non-JSON constants; empty input is {}."""
    if not raw.strip():
        return {}
    try:
        value = _loads(raw, object_pairs_hook=_object, parse_constant=_constant, parse_float=_finite_float)
        _unicode_scalars(value)
    except (ValueError, RecursionError):
        return InputRejected("본문이 올바른 JSON 이 아닙니다.", "bad_json")
    if not _is_object(value):
        return InputRejected("본문은 JSON 객체여야 합니다.", "bad_json")
    return value


class QueryValues(dict[str, list[str]]):
    """A decoded query string: its keys with a value, and in blank the keys sent with an empty one."""

    def __init__(self, values: Mapping[str, list[str]], blank: Iterable[str]) -> None:
        """Keep values as they are and remember which keys were empty."""
        super().__init__(values)
        self.blank: frozenset[str] = frozenset(blank)


def query_names(q: Mapping[str, list[str]], key: str) -> bool:
    """Whether the query names key at all, with an empty value too (?commit=), which query_first() reads as absent."""
    return key in q or (isinstance(q, QueryValues) and key in q.blank)


def query_values(raw: str) -> QueryValues | InputRejected:
    """Decode a query once, rejecting repeated keys and malformed encodings.

    Raw URI text must be ASCII; Unicode values use UTF-8 percent encoding.
    Empty values participate in duplicate detection, then disappear to preserve
    existing default/document-selection behavior; the answer's blank still names
    their keys. Unknown unique keys remain data.
    """
    if not raw.isascii() or re.search(r"%(?![0-9a-fA-F]{2})", raw):
        return InputRejected("쿼리 문자열이 올바르지 않습니다.", "bad_query")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, errors="strict")
    except (ValueError, UnicodeError):
        return InputRejected("쿼리 문자열이 올바르지 않습니다.", "bad_query")
    seen: set[str] = set()
    result: dict[str, list[str]] = {}
    for key, value in pairs:
        if key in seen:
            return InputRejected("쿼리 매개변수는 한 번만 보내세요.", "bad_query")
        seen.add(key)
        if value:
            result[key] = [value]
    return QueryValues(result, seen.difference(result))
