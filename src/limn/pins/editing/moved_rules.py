"""Pure: a line place counted in an earlier version of its file, put on the lines the file has when it is saved.

A person picks lines, writes a note and saves; the file can change in between, and the numbers then name other text.
The request says which version it counted in (LinePlace.counted_in). The shell reads the file, finds that version's
lines and hands in how a range goes from one to the other (Follow); this module moves the place.
"""

from dataclasses import dataclass
from typing import Protocol, TypeAlias

from limn.pins.editing.rules import AddRefusal, EditRefusal, LinePlace, PinReplayed, SourceChanged
from limn.pins.model import DonePin, LineSpan, OpenPin, PinNotFound, ReviewPin
from limn.platform.values import is_int


class Follow(Protocol):
    """Where lines of the version a place was counted in stand in the file now."""

    def __call__(self, span: LineSpan, /) -> LineSpan | None:
        """The lines span's text is on now, or None when it is gone, cannot be told from a copy of itself, or span is
        no range of that version."""
        ...


@dataclass(frozen=True)
class MovedPin:
    """A pin saved from a place that was counted in another version of its file than the one it was saved on: the pin
    as written, and the lines it was written on. They equal the lines that were sent when the edit in between left
    their numbers alone."""

    pin: OpenPin | ReviewPin | DonePin
    lines: LineSpan


AddOutcome: TypeAlias = OpenPin | MovedPin | PinReplayed | AddRefusal
EditOutcome: TypeAlias = OpenPin | ReviewPin | DonePin | MovedPin | EditRefusal | PinNotFound


def moved_place(place: LinePlace, follow: Follow) -> LinePlace | SourceChanged:
    """place on the lines its text is on now, or SourceChanged when follow cannot say where that text went.

    The dragged lines (raw_lo, raw_hi), when the place carries both, are followed on their own: an edit between them
    and the range's edges moves the two by different amounts. When they cannot be followed - the edit was inside the
    drag, or they are no range of that version - or were in the range and are followed out of it, they become the range's
    new edges, which still hold the drag. Every other field, the field order and what the request named stay."""
    span = follow(LineSpan(place.file, place.lo, place.hi))
    if span is None:
        return SourceChanged()
    fields = place.fields
    dragged = span
    first: object = fields.get("raw_lo")
    last: object = fields.get("raw_hi")
    if is_int(first) and is_int(last):
        followed = follow(LineSpan(place.file, first, last)) or span
        inside = place.lo <= first and last <= place.hi
        if not inside or (span.lo <= followed.lo and followed.hi <= span.hi):
            dragged = followed
    now = {"lo": span.lo, "hi": span.hi, "raw_lo": dragged.lo, "raw_hi": dragged.hi}
    moved = {**fields, **{key: line for key, line in now.items() if key in fields}}
    return LinePlace(moved, place.named, place.pages, counted_in=place.counted_in)
