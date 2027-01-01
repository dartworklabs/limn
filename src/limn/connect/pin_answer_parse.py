"""What a paper's pin API answers, cut down to what an agent works with and to a size it can read."""

import json
from dataclasses import dataclass

from limn.connect.home_answer_parse import json_answer, one_line
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text

MOST = 40_000  # characters of one answer's JSON
_LONGEST = 8_000  # characters of one text in a pin that is read whole

_ROW = ("id", "rev", "state", "doc", "rel_path", "page", "lo", "hi", "kind", "kind_req", "stale", "assignee", "verdict")
_ROW_MORE = ("suggest_state", "superseded_by", "claim_until", "eta_ts")
# Geometry and bookkeeping of the server: no agent reads it, and it makes up most of a record.
_LEFT_OUT = frozenset(
    {
        "boxes",
        "anchor",
        "raw_lo",
        "raw_hi",
        "score",
        "synced_at",
        "pdf_build",
        "frac_build",
        "pic",
        "file",
        "pdf",
        "est",
    }
)


@dataclass(frozen=True)
class NotPins:
    """The answer is not one of the pin API."""


@dataclass(frozen=True)
class PinPage:
    """Open pins in the order of their numbers, as many as one answer holds. `total` counts those asked for; `after` is
    where the next page begins, None on the last one."""

    rows: tuple[dict[str, object], ...]
    total: int
    after: int | None


@dataclass(frozen=True)
class Changed:
    """A change was taken: the pin after it in short, and whether the pin was closed before already with another
    reply, so that nothing was written."""

    row: dict[str, object]
    closed_before: bool


@dataclass(frozen=True)
class NoSuchPin:
    """No pin of the paper has the number."""


def pins_answer(body: bytes, document: str | None, after: int) -> PinPage | NotPins:
    """The answer of GET /api/pins: the pins of `document`, or of all, with a number above `after`."""
    answer = json_answer(body)
    if not is_list(answer):
        return NotPins()
    found = {number: pin for pin in answer if is_object(pin) and (number := _number(pin.get("id"))) > after}
    wanted = [found[number] for number in sorted(found) if document is None or found[number].get("doc") == document]
    rows: list[dict[str, object]] = []
    size = 0
    for pin in wanted:
        row = _row(pin)
        size += len(_written(row))
        if rows and size > MOST:
            return PinPage(tuple(rows), len(wanted), _number(rows[-1]["id"]))
        rows.append(row)
    return PinPage(tuple(rows), len(wanted), None)


def pin_answer(body: bytes) -> dict[str, object] | NotPins:
    """The answer of GET /api/pins/{id}: the pin whole, but for what no agent reads. Of a conversation that is too long
    the oldest entries are left out, and a field says how many."""
    answer = json_answer(body)
    pin = answer.get("pin") if is_object(answer) else None
    if not is_object(pin):
        return NotPins()
    shown = {name: _cut(value, 0) for name, value in pin.items() if is_text(name) and name not in _LEFT_OUT}
    thread = shown.get("thread")
    if is_list(thread):
        kept, left = list(thread), 0
        while kept and len(_written(shown)) > MOST:
            kept, left = kept[1:], left + 1
            shown["thread"] = kept
        if left:
            shown["earlier_thread_entries_left_out"] = left
    if len(_written(shown)) > MOST:
        return {**_row(pin), "left_out": "the pin is too long to show whole"}
    return shown


def change_answer(body: bytes, reply: str | None = None) -> Changed | NoSuchPin | NotPins:
    """The answer of a claim, a reply or a close that the server took. `reply` is the text a close was sent with."""
    answer = json_answer(body)
    if not is_object(answer) or "ok" not in answer:
        return NotPins()
    pin = answer.get("pin")
    if answer["ok"] is not True:
        return NoSuchPin()
    if not is_object(pin):
        return NotPins()
    row = _row(pin)
    if state := one_line(answer.get("state")):
        row["state"] = state
    kept = pin.get("close_reply")
    return Changed(row, reply is not None and (not is_text(kept) or kept.strip() != reply.strip()))


def refused_pin(body: bytes) -> dict[str, object] | None:
    """The pin a refusal carries as it is now, in short, with who holds it; None when it carries none."""
    answer = json_answer(body)
    if not is_object(answer):
        return None
    pin = answer.get("pin")
    row = _row(pin) if is_object(pin) else {}
    for name in ("claim_until", "eta_ts"):
        if isinstance(answer.get(name), (int, float)):
            row[name] = answer[name]
    if holder := _person(answer.get("claimed_by")):
        row["claimed_by"] = holder
    return row or None


def _row(pin: dict[str, object]) -> dict[str, object]:
    """A pin in short."""
    row: dict[str, object] = {}
    for name in (*_ROW, *_ROW_MORE):
        value = pin.get(name)
        if isinstance(value, (bool, int, float)):
            row[name] = value
        elif line := one_line(value):
            row[name] = line
    for name, most in (("quote", 120), ("note", 600)):
        if line := one_line(pin.get(name), most):
            row[name] = line
    for name in ("author", "claimed_by"):
        if person := _person(pin.get(name)):
            row[name] = person
    if is_object(pin.get("suggest")):
        row["suggests_a_text"] = True
    thread = pin.get("thread")
    if is_list(thread) and thread:
        last = thread[-1]
        row["thread_entries"] = len(thread)
        if is_object(last):
            row["last_entry"] = {"by": _person(last.get("by")), "text": one_line(last.get("text"), 300)}
    return row


def _person(value: object) -> str:
    """The name of a person or an agent, else the login; empty for neither."""
    return (one_line(value.get("name"), 100) or one_line(value.get("login"), 100)) if is_object(value) else ""


def _number(value: object) -> int:
    """A pin's number, or 0 for what is none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _cut(value: object, depth: int) -> object:
    """A value with no text longer than _LONGEST, without the fields no agent reads, and no deeper than a pin goes."""
    if is_text(value):
        over = len(value) - _LONGEST
        return value if over <= 0 else "%s… [%d more characters left out]" % (value[:_LONGEST], over)
    if depth >= 8:
        return None
    if is_object(value):
        return {name: _cut(one, depth + 1) for name, one in value.items() if is_text(name) and name != "pic"}
    if is_list(value):
        return [_cut(one, depth + 1) for one in value]
    return value if value is None or isinstance(value, (bool, int, float)) else None


def _written(value: object) -> str:
    """The JSON an agent gets."""
    return json.dumps(value, ensure_ascii=False)
