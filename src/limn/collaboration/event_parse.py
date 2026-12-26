"""One line of events.jsonl (docs/handbook/api.md §이벤트 (`events.jsonl`)) as the record a poll and the recent notices
read: numbered, with who it is for and from whom in the shape Limn writes, and with nothing in it an answer cannot hold.
Pure."""

import json
import math
from collections.abc import Callable
from typing import NoReturn, TypedDict, TypeGuard

from limn.platform.text import is_text, is_utf8
from limn.platform.values import is_int


class _Numbered(TypedDict):
    """What makes a line a record."""

    seq: int


class EventRow(_Numbered, total=False):
    """A record of events.jsonl. Any field it holds besides these goes to the reader as it is."""

    type: object
    doc: str
    to: list[str]
    by: dict[str, object]


def _no_number(name: str) -> NoReturn:
    """json's constant hook: NaN and the infinities are not JSON, and a browser reads no answer that holds one."""
    raise ValueError("%s is not JSON" % name)


def _finite(digits: str) -> float:
    """json's float hook: a number too large for a float would come back as an infinity."""
    number = float(digits)
    return number if math.isfinite(number) else _no_number(digits)


_decode: Callable[[str], object] = json.JSONDecoder(parse_float=_finite, parse_constant=_no_number).decode


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """A JSON object, as the decoder makes one."""
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    """A JSON list."""
    return isinstance(value, list)


def _is_row(row: dict[str, object]) -> TypeGuard[EventRow]:
    """Whether a record whose addressing event_row has put in shape is numbered."""
    return is_int(row.get("seq"))


def event_row(record: dict[str, object]) -> EventRow | None:
    """record as a row, or None without an integer seq. A `to` that is no list names nobody - a text would be searched
    for the reader's login - and what is no text in the list is left out; a `by` that is no object and a `doc` that is no
    text are absent. The row keeps its number, so that the next notice does not get it again."""
    row = dict(record)
    to = row.get("to")
    if "to" in row:
        row["to"] = [login for login in to if is_text(login)] if _is_list(to) else []
    if not _is_object(row.get("by")):
        row.pop("by", None)
    if not is_text(row.get("doc")):
        row.pop("doc", None)
    return row if _is_row(row) else None


def event_line(line: str) -> EventRow | None:
    """The record a line holds, or None for a line that is none: not strict JSON, nested past the parser's depth, not an
    object with an integer seq, or holding half of a surrogate pair, which no answer and no file can."""
    try:
        record = _decode(line)
        if "\\u" in line and not is_utf8(json.dumps(record, ensure_ascii=False)):
            return None
    except (ValueError, RecursionError):
        return None
    return event_row(record) if _is_object(record) else None
