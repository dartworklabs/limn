"""How open line pins of one file relate to each other (overlaps_by_id) and to a selection that is not saved yet
(selection_rel, overlaps_for_range). Computed on every read, never stored."""

from bisect import bisect_right
from collections.abc import Callable, Sequence
from typing import Literal, TypeAlias, TypedDict

from limn.pins.model import LineSpan, OpenPin, Pin

# How one range relates to another: a lies inside b, a contains b, or they overlap in part.
RangeRel: TypeAlias = Literal["inside", "contains", "partial"]
# The same of a selection, which has no id to tell two equal ranges apart by.
SelectionRel: TypeAlias = Literal["equal"] | RangeRel


class PinOverlap(TypedDict):
    """An open pin whose lines another one meets, as GET /api/pins lists it under that one's `rel`: its id and how the
    range of the pin it is listed under relates to its own."""

    id: int
    rel: RangeRel


class RangeOverlap(TypedDict):
    """An open pin whose lines a selection meets, as a pick and GET /api/overlaps answer it: its id and lines, and how the
    selection relates to them."""

    id: int
    lo: int
    hi: int
    rel: SelectionRel


def range_rel(a_lo: int, a_hi: int, b_lo: int, b_hi: int) -> RangeRel | None:
    """a's relationship to b (inclusive line ranges). None if they don't overlap; two equal ranges are "contains"."""
    if a_hi < b_lo or b_hi < a_lo:
        return None
    if b_lo <= a_lo and a_hi <= b_hi:
        return "contains" if (a_lo, a_hi) == (b_lo, b_hi) else "inside"
    if a_lo <= b_lo and b_hi <= a_hi:
        return "contains"
    return "partial"


def _reverse_rel(rel: RangeRel) -> RangeRel:
    """Describe the same overlap from the other pin's point of view."""
    if rel == "inside":
        return "contains"
    if rel == "contains":
        return "inside"
    return "partial"


def _meeting(spans: Sequence[LineSpan]) -> list[tuple[int, int]]:
    """The positions i < j of every two spans that share a line, in ascending order. Each span, by where it starts, is
    compared only with the ones that start before it ends, so spans apart from one another cost no more than sorting."""
    by_start = sorted(range(len(spans)), key=lambda i: spans[i].lo)
    starts = [spans[i].lo for i in by_start]
    return sorted(
        (min(i, j), max(i, j))
        for at, i in enumerate(by_start, 1)
        for j in by_start[at : bisect_right(starts, spans[i].hi)]
    )


def overlaps_by_id(pins: Sequence[Pin], file_of: Callable[[Pin], str]) -> dict[int, list[PinOverlap]]:
    """The relationship of every pair of open line pins on the same file (never stored): {id: [{"id", "rel"}, ...]},
    with an entry (possibly empty) for every open pin, in the pins' order.

    file_of(pin) names the file an open line pin is counted in - the caller's located path, so pins made before and
    after a move of the checkout are one file; it is called once per open line pin, in order. When two ranges are
    exactly equal, the one with the smaller id is treated as the outer one (contains) - since neither is truly nested
    inside the other, a single deterministic rule is needed."""
    out: dict[int, list[PinOverlap]] = {}
    by_file: dict[str, list[tuple[int, LineSpan]]] = {}
    for pin in pins:
        if not isinstance(pin, OpenPin):
            continue
        out.setdefault(pin.core.pid, [])
        span = pin.core.place
        if not isinstance(span, LineSpan):  # a view-only PDF's pin - no line-range overlap
            continue
        by_file.setdefault(file_of(pin), []).append((pin.core.pid, span))
    for group in by_file.values():
        for i, j in _meeting([span for _, span in group]):
            (a, sa), (b, sb) = group[i], group[j]
            rel_a = range_rel(sa.lo, sa.hi, sb.lo, sb.hi)
            assert rel_a is not None  # the two share a line
            if (sa.lo, sa.hi) == (sb.lo, sb.hi):
                rel_a = "contains" if a < b else "inside"
            out[a].append({"id": b, "rel": rel_a})
            out[b].append({"id": a, "rel": _reverse_rel(rel_a)})
    return out


def selection_rel(lo: int, hi: int, b_lo: int, b_hi: int) -> SelectionRel | None:
    """The relationship between a not-yet-saved selection (lo..hi) and a saved pin (b_lo..b_hi) - from the
    selection's point of view.

    equal (same range - the most common duplicate: placing a pin on the same paragraph/environment twice) -
    inside (selection is inside the pin) - contains (selection wraps the pin) - partial (overlapping) -
    None (no overlap). Same rule as the viewer's overlapsFor() (the browser recomputes this on every range
    change without a server round trip - a regression test compares the two implementations)."""
    if (lo, hi) == (b_lo, b_hi):
        return "equal"
    return range_rel(lo, hi, b_lo, b_hi)


def overlaps_for_range(
    file: str, lo: int, hi: int, pins: Sequence[Pin], file_of: Callable[[Pin], str]
) -> list[RangeOverlap]:
    """The overlap relationships between a not-yet-saved range lo..hi of file and the open line pins counted in that
    file (file_of, as in overlaps_by_id): [{"id", "lo", "hi", "rel"}] in the pins' order. Nothing is saved.

    Between saved pins (overlaps_by_id), equal ranges are split into inner/outer by id, but a new selection
    has no id yet, so an identical range is reported separately as 'equal' - the viewer surfaces all four
    relationships via a banner with wording that spells out the relationship."""
    out: list[RangeOverlap] = []
    for pin in pins:
        span = pin.core.place
        if not isinstance(pin, OpenPin) or not isinstance(span, LineSpan):
            continue
        if file_of(pin) != file:
            continue
        rel = selection_rel(lo, hi, span.lo, span.hi)
        if rel:
            out.append({"id": pin.core.pid, "lo": span.lo, "hi": span.hi, "rel": rel})
    return out
