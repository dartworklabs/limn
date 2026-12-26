"""The `suggest` field of a LaTeX line pin: the exact text that replaces the pin's lines.

The contract is docs/handbook/api.md §핀 레코드 스키마 and the decision docs/adr/0020-suggested-edit-pins.md. A pin
records a suggestion as {"base": ..., "text": ...}. base is the source lines lo..hi the author saw, joined with "\\n"
and without a trailing newline; text replaces exactly those lines, in the same form, and "" deletes them. Neither holds
a carriage return: line terminators are compared without it. The record check (limn.pins.record) accepts a stored
value by its shape alone (is_suggest_record); readers lift it with suggestion_of; the request parser builds a
Suggestion and the editing rules store Suggestion.to_record(). Whether the source still reads as base is computed on
every read (suggest_state) and never stored. Pure.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, TypeAlias

from limn.pins.model import is_object
from limn.platform.text import without_mark

# What a stored suggestion's lines say now (GET /api/pins `suggest_state`): replace them (ready), leave them because
# they no longer read as the base (changed), or leave them because they cannot be compared (unknown).
SuggestState: TypeAlias = Literal["ready", "changed", "unknown"]


@dataclass(frozen=True)
class Suggestion:
    """A suggested edit: base, the lines the author saw, and text, what replaces them - each joined with "\\n", with
    no trailing newline and no carriage return."""

    base: str
    text: str

    def __post_init__(self) -> None:
        """Reject a value the stored form cannot mean: a base or text that is not a string, or that still holds a
        carriage return (the parsers remove every one)."""
        if not (isinstance(self.base, str) and isinstance(self.text, str)):
            raise ValueError("a suggestion's base and text are strings")
        if "\r" in self.base or "\r" in self.text:
            raise ValueError("a suggestion's base and text hold no carriage return")

    def to_record(self) -> dict[str, str]:
        """The shape a record stores and the API answers: {"base", "text"}, in that order."""
        return {"base": self.base, "text": self.text}


# The characters that would hide or reorder text (docs/adr/0029-text-documents.md D7), by code point, as inclusive ranges:
# Unicode's Default_Ignorable_Code_Point, every C0 and C1 control but the tab and the line feed, U+2028, U+2029 and the
# interlinear annotation characters (the Bidi_Control marks are among the first). The viewer marks the same table
# (src/limn/viewer/js/platform/hidden-chars.ts CC_RANGES, with exceptions for sequences that need one); a test ties the two.
HIDDEN_RANGES: tuple[tuple[int, int], ...] = (
    (0x00, 0x08),
    (0x0B, 0x1F),
    (0x7F, 0x9F),
    (0xAD, 0xAD),
    (0x34F, 0x34F),
    (0x61C, 0x61C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x2028, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFFB),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
_HIDDEN = re.compile(
    "[%s]" % "".join(re.escape(chr(a)) + ("-" + re.escape(chr(b)) if b > a else "") for a, b in HIDDEN_RANGES)
)


def hidden_added(s: Suggestion) -> list[tuple[str, int]]:
    """The characters of HIDDEN_RANGES that s's text holds more of than its base: (name, how many more) - the name is the
    code point, 'U+202E' - in the order they first appear in text; [] when it adds none. Every one is counted, a sequence
    the viewer leaves unmarked (an emoji's joiner) included: pins.md flags what an agent should confirm, not what it may
    skip."""
    counts: Counter[str] = Counter(_HIDDEN.findall(s.text))
    counts.subtract(_HIDDEN.findall(s.base))
    return [("U+%04X" % ord(ch), n) for ch, n in counts.items() if n > 0]


def without_cr(text: str) -> str:
    """text with every carriage return removed: how a suggestion's base and text, and the lines they are compared
    with, are read."""
    return text.replace("\r", "")


def lines_text(lines: Sequence[str], lo: int, hi: int) -> str | None:
    """Lines lo..hi (1-based, inclusive) of lines as a suggestion's base reads them: joined with "\\n", no trailing
    newline, every carriage return removed. None when the range does not lie within lines - an empty file, or one the
    checked read could not open (limn.platform.files.tex_lines gives [] then), included."""
    if not 1 <= lo <= hi <= len(lines):
        return None
    return without_cr("\n".join(lines[lo - 1 : hi]))


def is_suggest_record(v: object) -> bool:
    """Is v a stored `suggest` the store may trust: one suggestion_of reads?"""
    return suggestion_of(v) is not None


def suggestion_of(v: object) -> Suggestion | None:
    """The suggestion a stored `suggest` holds, with any carriage return removed (only a hand-edited line can carry
    one), or None when v is no object whose base and text are strings. Keys it does not know pass, as an el's do, so a
    later version may add one without an older one breaking the line. Total: never raises."""
    if not is_object(v):
        return None
    base, text = v.get("base"), v.get("text")
    return Suggestion(without_cr(base), without_cr(text)) if isinstance(base, str) and isinstance(text, str) else None


def reads_as(suggestion: Suggestion, current: str | None) -> bool:
    """Whether current - the pin's lines now, as lines_text reads them, None when they lie outside the file - is the base
    of suggestion. A byte order mark at the head of either is no text of the lines: a file saved again with one, or
    without its own, still reads as the base."""
    return current is not None and without_mark(without_cr(current)) == without_mark(suggestion.base)


def suggest_state(suggestion: Suggestion, current: str | None, stale: bool) -> SuggestState:
    """Whether a suggestion still fits its pin's lines. "unknown" when the pin lost its place (stale) or its lines
    could not be read - current None: the file is outside the manuscript tree, unreadable, or shorter than the range;
    otherwise "ready" when current (the lines lo..hi now, as lines_text reads them) is the base (reads_as), else
    "changed"."""
    if stale or current is None:
        return "unknown"
    return "ready" if reads_as(suggestion, current) else "changed"
