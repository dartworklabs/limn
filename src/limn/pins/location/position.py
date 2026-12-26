"""Where a stored pin stands against the manuscript now - the pure rules of its position (docs/handbook/domain.md).

Three rules, each a computation over values the caller has already read:

- **Location estimation (`est`)** - whether a pin's mark may no longer match the PDF on screen (pin_est). Judged by
  build identity: the build the pin was placed on (pdf_build) against the current build, and whether the two came from
  the same manuscript. The wall clock is never read; the facts arrive as an EstContext from the build owner.
- **Overlap** - how open line pins of one file relate to each other (overlaps_by_id) and to a not-yet-saved
  selection (selection_rel, overlaps_for_range). Computed on every read, never stored.
- **Anchor re-sync** - where a pin's lines are after the manuscript was edited: by a line diff against the copy the
  pin was last matched on (follow_by_diff), else by its anchor told apart from look-alikes (find_anchor), and the open
  pin that results (resync).

Nothing here reads files, the clock, subprocesses or HTTP (coding rule R1). The build owner interprets build history. limn.pins.location.lookup reads checked source files, asks the build
queries and applies the resulting position facts.
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from itertools import accumulate
from typing import Any, Literal, TypeAlias, final, overload

from limn.pins.location.line_anchors import (
    anchor_holds,
    anchor_of,
    anchor_offset,
    anchor_stands,
    comment_marker,
    partial_key,
)
from limn.pins.location.rows_rules import SameRows, same_rows
from limn.pins.location.synctex_lines import STRETCH_CELLS, pair_stretches, paired_lines
from limn.pins.location.tex_lines import norm, strip_comment
from limn.pins.location.tex_words import TOKEN_RE, TokenWeights, score_range
from limn.pins.location.words_rules import SURE_CELLS, LineText, SureStretch
from limn.pins.model import LineSpan, OpenPin, Pin, Record
from limn.pins.suggestion import suggestion_of
from limn.pins.thread import rev_after
from limn.platform.paragraph_parts import holds_paragraphs
from limn.platform.tex_code import OPTION
from limn.platform.text import SourceLine
from limn.platform.values import is_finite_num

# One stored pin record as JSON gives it (estimation still reads the record).
Row: TypeAlias = Mapping[str, Any]
# How one range relates to another: a lies inside b, a contains b, or they overlap in part.
RangeRel: TypeAlias = Literal["inside", "contains", "partial"]


# ---------------------------------------------------------------- Location estimation (.est)
#
# A mark is fixed to frac (the ratio relative to the page) at the moment the pin was placed. If those coordinates might
# no longer match the PDF currently on screen, it's "estimated" (dashed). The judgment is made by build identity:
# estimated if the build the pin was placed on screen with (pdf_build) differs from the current build and the two
# builds' manuscript fingerprints differ. Also estimated if anchor line matching moved or lost the pin. The wall clock
# is never used - browser timezone, a note-only edited_at, and a pin placed on a stale PDF were all wrong across the
# board.


def epoch(s: object) -> float | None:
    """A stored time -> epoch seconds, or None when s is not a readable time.

    Accepts 'YYYY-MM-DD HH:MM:SS' (server local time, the shape now_str writes) and ISO 8601 with an offset. A time
    without an offset is read in this process's local time zone - it was written by this server, on this machine.
    Platform conversion bounds and non-finite results are unreadable times, returned as None."""
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        dt = datetime.fromisoformat(s.strip().replace(" ", "T", 1))
        if dt.tzinfo is None:
            dt = dt.astimezone()  # this value was written in server local time - read back on the same machine
        result = dt.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return result if is_finite_num(result) else None


def pin_build(r: Row) -> str | None:
    """The name of the build a pin's coordinates belong to, or None for a pin that never recorded one. frac_build is
    the field name older records carry, with the same meaning; pdf_build wins when both are set."""
    for k in ("pdf_build", "frac_build"):
        v = r.get(k)
        if isinstance(v, str) and v:
            return v
    return None


@dataclass(frozen=True)
class EstContext:
    """What estimation needs to know about one document's builds, read once per request (limn.pins.location.lookup.est_context).

    cur is the build on screen; exact_builds names builds sharing its source, already interpreted by the provider;
    built_at is when the current build finished and built_src_mtime the manuscript's
    mtime when it started (both epoch seconds, None when unknown)."""

    cur: str
    exact_builds: frozenset[str]
    built_at: float | None
    built_src_mtime: float | None


def legacy_est(r: Row, ctx: EstContext) -> bool:
    """Fallback for a legacy pin without pdf_build, in epoch seconds: estimated if the pin was placed before the
    current PDF, and the manuscript that produced the current PDF (src_mtime at start) changed after the pin.

    The only reference time is when it was placed (at): edited_at would turn estimation off just for editing the
    note. An edit that re-places frac (loc) records pdf_build, so such a pin never reaches this rule."""
    ba, pa = ctx.built_at, epoch(r.get("at"))
    if ba is None or pa is None or pa >= ba:
        return False
    return ctx.built_src_mtime is not None and ctx.built_src_mtime > pa


def pin_est(r: Row, ctx: EstContext) -> bool:
    """Is pin r's mark only an estimate on the current PDF? True when its anchor moved or was lost (stale, or a sync
    other than "ok"); otherwise by build identity (pdf_build against ctx.cur and ctx.exact_builds), or legacy_est for a pin
    that recorded no build."""
    sync = r.get("sync")
    if r.get("stale") or (isinstance(sync, str) and sync != "ok"):
        return True  # moved +-N / lost - the anchor shifted or was lost
    b = pin_build(r)
    if b is None:
        return legacy_est(r, ctx)
    if b == ctx.cur:
        return False
    return b not in ctx.exact_builds


# ---------------------------------------------------------------- Overlap - a computed field, never stored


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


def overlaps_by_id(pins: Sequence[Pin], file_of: Callable[[Pin], str]) -> dict[int, list[dict[str, Any]]]:
    """The relationship of every pair of open line pins on the same file (never stored): {id: [{"id", "rel"}, ...]},
    with an entry (possibly empty) for every open pin, in the pins' order.

    file_of(pin) names the file an open line pin is counted in - the caller's located path, so pins made before and
    after a move of the checkout are one file; it is called once per open line pin, in order. When two ranges are
    exactly equal, the one with the smaller id is treated as the outer one (contains) - since neither is truly nested
    inside the other, a single deterministic rule is needed."""
    out: dict[int, list[dict[str, Any]]] = {}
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


def selection_rel(lo: int, hi: int, b_lo: int, b_hi: int) -> Literal["equal"] | RangeRel | None:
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
) -> list[dict[str, Any]]:
    """The overlap relationships between a not-yet-saved range lo..hi of file and the open line pins counted in that
    file (file_of, as in overlaps_by_id): [{"id", "lo", "hi", "rel"}] in the pins' order. Nothing is saved.

    Between saved pins (overlaps_by_id), equal ranges are split into inner/outer by id, but a new selection
    has no id yet, so an identical range is reported separately as 'equal' - the viewer surfaces all four
    relationships via a banner with wording that spells out the relationship."""
    out = []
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


# ---------------------------------------------------------------- Anchors and re-syncing


# ---------------------------------------------------------------- Following an edit by line diff
#
# While the server runs, the lines a file had when its pins were last matched are kept in memory (SyncedCopies). A line
# diff against that copy follows a range through any edit that keeps one of its own lines - an answer the diff vouches
# for. A repeated anchor line cannot fool it: each line is paired with its own old self (ADR-0064 D1, D2).

# How alike an edited line must stay to its old self: the share of words the two hold in common, of those either holds.
SIMILAR_WORDS = 0.5
# An old line needs this many words before its likeness says anything.
SIMILAR_MIN_WORDS = 3
# A line cut short or written out at length is its old self too: the shorter of the two says this share of its words from
# the longer, and is no less than CUT_LEAST of its size.
CUT_WORDS = 0.75
CUT_LEAST = 0.2
# A full rewrap must carry at least two distinct words: a single label or command is too weak.
REFLOW_MIN_WORDS = 2
# How far outside a range a run of paired lines may reach for a line that occurs once.
RUN_REACH = 2
# The most line comparisons settling two copies makes for one pin; past it the pin is lost.
SETTLE_CELLS = 250_000
# The most steps telling whose rewording a line is (_Rewordings) takes for one pin, each a run of pieces looked up on one
# line: a tenth or two of a second. Past it the pin is lost.
REWORDING_STEPS = 2_000_000
# The most reading a diff's stretches as words may cost for all its pins (_Stretches), in pairs of equal words looked at:
# about a second.
STRETCHES_CELLS = 5_000_000
# What reading a line as words costs, and each of its characters.
LINE_COST = 100
CHARACTER_COST = 2
# The most new lines between a range and a line of its own that are read before the range takes that line in (_with_own).
OWN_REACH = 100
# The most lines, old and new, of a replaced stretch whose new lines are read for the range's text (_text_kept).
GROWN_LINES = 1000
# How a line starts that a source keeps as a comment: LaTeX, Typst, and a Python script or a Markdown heading.
COMMENT_STARTS = ("%", "//", "#")
# What a run of pieces that one replaced line holds says of that line; one that n lines hold says an nth of it (_Likeness).
# A whole number that divides by every n up to 16, so that two lines that share as much are exactly as near.
RUN_WEIGHT = 720_720

_OPTION_RE = re.compile(OPTION)
_COMMAND_RE = re.compile(r"\\[A-Za-z@]+")
# What two versions of a line are compared by (_Likeness): its numbers and its words, short ones and command names too.
_PIECE_RE = re.compile(r"\d+(?:\.\d+)?|[^\W\d]+")
# Stands before the first piece of a line: the word a row starts with names it, and says less further on.
_LINE_START = "^"


@final
class _Passage:
    """The norm()-ed lines of one version of a file, with what every pin looks for in them read once."""

    def __init__(self, lines: Sequence[str]) -> None:
        """The version's lines, norm()-ed already."""
        self.lines: Sequence[str] = lines

    @cached_property
    def text(self) -> str:
        """The lines joined with one space each."""
        return " ".join(self.lines)

    @cached_property
    def starts(self) -> Sequence[int]:
        """Where each line starts in text."""
        return [0, *accumulate(len(line) + 1 for line in self.lines)][:-1]

    @cached_property
    def spots(self) -> Mapping[str, Sequence[int]]:
        """The 0-based lines that hold each text."""
        spots: dict[str, list[int]] = {}
        for i, line in enumerate(self.lines):
            spots.setdefault(line, []).append(i)
        return spots

    def times(self, block: Sequence[str]) -> int | None:
        """At how many places block, one line or more, stands line by line. None when its rarest line stands at so many
        that comparing the block at each takes more than SETTLE_CELLS lines: the search runs under the pin lock."""
        rare = min(range(len(block)), key=lambda i: len(self.spots.get(block[i], ())))
        starts = [i - rare for i in self.spots.get(block[rare], ()) if i >= rare]
        if len(starts) * len(block) > SETTLE_CELLS:
            return None
        return sum(list(self.lines[i : i + len(block)]) == list(block) for i in starts)


@dataclass(frozen=True)
class LineDiff:
    """A file's previous lines (prev) diffed to its lines now: each previous line's 0-based pair in now, or None
    (line_pairs), and which lines occur once - among the previous lines (once) and among those of now (alone)."""

    prev: Sequence[str]
    now: Sequence[str]
    pairs: Sequence[int | None]
    once: Sequence[bool]
    alone: Sequence[bool]

    @cached_property
    def before(self) -> _Passage:
        """The previous lines, norm()-ed."""
        return _Passage([norm(line) for line in self.prev])

    @cached_property
    def after(self) -> _Passage:
        """The lines now, norm()-ed."""
        return _Passage([norm(line) for line in self.now])

    @cached_property
    def replaced(self) -> Set[int]:
        """The previous lines without a pair (0-based): what the save replaced or deleted."""
        return {i for i, pair in enumerate(self.pairs) if pair is None}

    @cached_property
    def likeness(self) -> "_Likeness":
        """How near the lines that came are to those replaced, read once for all the pins that follow by this diff."""
        taken = set(self.pairs)
        return _Likeness(self.prev, self.replaced, {j: line for j, line in enumerate(self.now) if j not in taken})

    def kept(self, i: int) -> bool:
        """Whether previous line i occurs once and is paired with a line that occurs once now: a line of the range's own
        that the diff carried. A line that occurs twice now (a block copied beside the range) may be paired with
        the copy."""
        pair = self.pairs[i]
        return self.once[i] and pair is not None and self.alone[pair]

    @cached_property
    def origin(self) -> Mapping[int, int]:
        """The previous line each paired line of now was."""
        return {j: i for i, j in enumerate(self.pairs) if j is not None}

    @cached_property
    def places(self) -> Sequence[int]:
        """The paired lines of now, in order."""
        return sorted(self.origin)

    @cached_property
    def certain(self) -> Sequence[int]:
        """The previous lines the diff kept (kept), in order."""
        return [
            i
            for i, (once, j) in enumerate(zip(self.once, self.pairs, strict=True))
            if once and j is not None and self.alone[j]
        ]

    @cached_property
    def named(self) -> Mapping[int, int]:
        """The line of now that each previous line is certain to be: the lines the diff kept, and those that only their
        values were changed in, told by the name of the row or by the rest of the line (_same_rows)."""
        return {**self._sure, **self._same_rows.lines}

    @cached_property
    def _sure(self) -> Mapping[SourceLine, SourceLine]:
        """The lines the diff kept (certain) and where they are."""
        return {SourceLine(i): SourceLine(j) for i in self.certain if (j := self.pairs[i]) is not None}

    @cached_property
    def _same_rows(self) -> SameRows:
        """What the names of rows tell of the lines the diff did not keep (same_rows)."""
        prev, now = ([LineText(line) for line in lines] for lines in (self.prev, self.now))
        return same_rows(prev, now, self._sure)

    @cached_property
    def left(self) -> Set[int]:
        """The written previous lines that are certainly not there any more: the rows whose name is gone (SameRows), and
        the lines of which the named lines on both sides are next to one another now, with nothing but blank lines
        between them, when no line that came without a name is nearer to such a line than to any other (_Likeness): it
        did not move and change at once. Only the former when telling so takes too long."""
        gone = self._same_rows.gone
        left: set[int] = set()
        above, start = -1, 0
        for i in [*sorted(self.named), len(self.prev)]:
            j = self.named[i] if i < len(self.prev) else len(self.now)
            if i - above > 1 and start <= j and not any(line.strip() for line in self.now[start:j]):
                left.update(k for k in range(above + 1, i) if self.prev[k].strip() and k not in gone)
            above, start = i, j + 1
        came = [
            j for j, line in enumerate(self.now) if line.strip() and j not in self.origin and j not in self.named_from
        ]
        if not left or not came:
            return left | gone
        if sum(map(self.likeness.steps, came)) > REWORDING_STEPS:
            return gone
        for j in came:
            near = self.likeness.near(j)
            most = max(near.values(), default=0)
            left.difference_update(k for k, much in near.items() if much == most and self.likeness.half(k, j))
        return left | gone

    @cached_property
    def renamed(self) -> Mapping[int, Set[int]]:
        """The rows whose name is at no line now, each with the lines it may be under another name (SameRows.renamed)."""
        return {i: alike for i, alike in self._same_rows.renamed.items()}

    @cached_property
    def named_from(self) -> Mapping[int, int]:
        """The same the other way: the previous line that a line of now is certain to have been."""
        return {j: i for i, j in self.named.items()}

    @cached_property
    def heard(self) -> Mapping[int, int]:
        """The same with the lines that words which may be no names would put somewhere (SameRows.perhaps)."""
        return {**self._same_rows.perhaps, **self.named}

    @cached_property
    def heard_from(self) -> Mapping[int, int]:
        """The same the other way."""
        return {**{j: i for i, j in self._same_rows.perhaps.items()}, **self.named_from}

    @cached_property
    def _runs(self) -> Sequence[tuple[int, int, int, int]]:
        """Each run of previous lines without a pair, in order (_unpaired)."""
        return _unpaired(self.pairs, len(self.now))

    def stretch(self, i: int) -> tuple[int, int, int, int]:
        """The unpaired stretch of the previous lines around line i, which has no pair (all 0-based): its first and last
        line, and the first and last line of now between the pairs on either side (last < first when the stretch was
        deleted)."""
        first, stop, first_now, stop_now = self._runs[bisect_right(self._runs, i, key=lambda run: run[0]) - 1]
        assert first <= i < stop, "line %d has a pair" % i
        return first, stop - 1, first_now, stop_now - 1

    @cached_property
    def stretches(self) -> "_Stretches":
        """The words between the certain lines, read once for all the pins that follow by this diff."""
        return _Stretches(self)

    def is_enclosed(self, i: int) -> bool:
        """Whether previous line i stands between two lines the diff kept, or the file's first or last line in both
        versions, with every line from one to the other paired with the next one of now or written anew in its place
        (_linked). Nothing there moved, so the line is the one it was however often its text occurs. Which lines were
        written anew is read in the words of the whole file (_reworded), and only for a line that depends on it."""
        if all(links[i] for links in self._linked_by_pairs):
            return True
        return all(links[i] for links in self._linked_at_most) and all(links[i] for links in self._linked)

    def put_for(self, i: int) -> int | None:
        """The one line of now that was written anew (_is_anew) where previous line i stood, which has no pair: the lines
        around it are the ones that were there (_linked). None when more or less than one line changed there."""
        first, last, first_now, last_now = self.stretch(i)
        if (first, first_now) != (last, last_now) or not self.after.lines[first_now] or not self._is_anew(i, first_now):
            return None
        before, behind = self._linked
        above = before[i - 1] if i else first_now == 0
        below = behind[i + 1] if i + 1 < len(self.prev) else first_now == len(self.now) - 1
        return first_now if above and below else None

    def _is_anew(self, i: int, j: int) -> bool:
        """Whether previous line i could have been written anew as line j of now: the text of i stands at fewer places than
        before, and that of j at more, and neither is another line reworded (_reworded) or named (named). A line that
        changed places with another leaves both as they were, and one that was sorted away and changed is nearer to
        itself than to what stands in its place."""
        if not self._is_new(i, j):
            return False
        if self.named.get(i, j) != j or self.named_from.get(j, i) != i or self._reworded is None:
            return False
        came_from, went_to = self._reworded
        return i in came_from[j] if j in came_from else went_to.get(i, {j}) == {j}

    def _is_new(self, i: int, j: int) -> bool:
        """Whether the text of previous line i stands at fewer places than before, and that of line j of now at more."""
        (before, after), old, new = (self.before.spots, self.after.spots), self.before.lines[i], self.after.lines[j]
        return len(after.get(old, ())) < len(before[old]) and len(after[new]) > len(before.get(new, ()))

    @cached_property
    def _reworded(self) -> tuple[Mapping[int, Set[int]], Mapping[int, Set[int]]] | None:
        """For each line that came and is a replaced one reworded, as far as words tell, the replaced lines that it is
        nearest to (_Likeness) and shares half its words with; and the same the other way. None when telling so takes too
        long."""
        came = [j for j, text in enumerate(self.after.lines) if text and j not in self.origin]
        if sum(map(self.likeness.steps, came)) > REWORDING_STEPS:
            return None
        came_from: dict[int, Set[int]] = {}
        went_to: dict[int, set[int]] = {}
        for j in came:
            near = self.likeness.near(j)
            most = max(near.values(), default=0)
            nearest = {k for k, much in near.items() if much == most and self.likeness.half(k, j)}
            if nearest:
                came_from[j] = nearest
            for k in nearest:
                went_to.setdefault(k, set()).add(j)
        return came_from, went_to

    @cached_property
    def _linked(self) -> tuple[Sequence[bool], Sequence[bool]]:
        """For each previous line whether an unbroken run of lines leads from it up to a line the diff kept or to the first
        line of both versions, and whether one leads down to such a line or the last: lines paired next to one another, and
        as many new ones where others stood, when each was written anew there (_is_anew)."""
        return self._links(self._is_anew)

    @cached_property
    def _linked_at_most(self) -> tuple[Sequence[bool], Sequence[bool]]:
        """_linked, with every new line that may be written anew (_is_new) taken for such a one."""
        return self._links(self._is_new)

    @cached_property
    def _linked_by_pairs(self) -> tuple[Sequence[bool], Sequence[bool]]:
        """_linked, by the paired lines alone."""
        return self._links(lambda i, j: False)

    def _links(self, is_anew: Callable[[int, int], bool]) -> tuple[Sequence[bool], Sequence[bool]]:
        """What _linked says, by who is_anew takes for a line written anew. Counted in one pass each way for all the
        pins."""
        pairs, size = list(self.pairs), len(self.pairs)
        for first, stop, start, end in self._runs:
            if stop - first == end - start and all(map(is_anew, range(first, stop), range(start, end))):
                pairs[first:stop] = range(start, end)
        before = [self.kept(i) or i == pair == 0 for i, pair in enumerate(pairs)]
        behind = [self.kept(i) or (i == size - 1 and pair == len(self.now) - 1) for i, pair in enumerate(pairs)]
        for i in range(1, size):
            before[i] = before[i] or (before[i - 1] and _next_to(pairs, i - 1, i))
        for i in range(size - 2, -1, -1):
            behind[i] = behind[i] or (behind[i + 1] and _next_to(pairs, i, i + 1))
        return before, behind


def line_diff(prev: Sequence[str], now: Sequence[str]) -> LineDiff:
    """The line diff a pin follows from prev to now (LineDiff)."""
    return LineDiff(prev, now, line_pairs(prev, now), _once(prev), _once(now))


def line_pairs(prev: Sequence[str], now: Sequence[str]) -> list[int | None]:
    """For each line of prev the 0-based line of now it is paired with, or None - the pairing pick carries ranges by
    (paired_lines), each unpaired run paired again within itself (pair_stretches), and once more without regard to
    spaces: a line that was indented is the same line. A run too long for that, such as a whole file indented, is
    paired as paired_lines pairs a file."""
    pairs = pair_stretches(prev, now, paired_lines(prev, now))
    if None not in pairs:
        return pairs
    before, after = [norm(line) for line in prev], [norm(line) for line in now]
    for first, last, start, stop in _unpaired(pairs, len(now)):
        if (last - first) * (stop - start) > STRETCH_CELLS:
            found = paired_lines(before[first:last], after[start:stop])
            pairs[first:last] = [None if j is None else start + j for j in found]
    return pair_stretches(before, after, pairs)


def _unpaired(pairs: Sequence[int | None], size: int) -> list[tuple[int, int, int, int]]:
    """Each run of previous lines without a pair as first, last + 1, and the lines of now between the pairs around it,
    start, stop. size is len(now)."""
    runs: list[tuple[int, int, int, int]] = []
    first, start = 0, 0
    for i, pair in enumerate([*pairs, size]):
        if pair is not None:
            if i > first:
                runs.append((first, i, start, pair))
            first, start = i + 1, pair + 1
    return runs


@final
class Previous:
    """A file's lines as its pins were last matched on them (the run's copy, limn.pins.location.copies_store) and
    their line diff to now, the file as read now (line_diff). The diff, and the whole texts a suggested edit is
    looked for in (_applied), are counted at the first pin that asks and shared by the others: one re-sync compares the
    same two versions for every pin on the file."""

    def __init__(self, lines: Sequence[str], now: Sequence[str]) -> None:
        """The copy lines, to be diffed against now when a pin first asks."""
        self.lines: Sequence[str] = lines
        self._now: Sequence[str] = now
        self._diff: LineDiff | None = None

    @property
    def diff(self) -> LineDiff:
        """line_diff(lines, now), counted once."""
        if self._diff is None:
            self._diff = line_diff(self.lines, self._now)
        return self._diff

    def as_often(self, block: Sequence[str]) -> bool:
        """Whether block (norm()-ed lines) stands in the file as read now, line by line, and at no fewer places than in
        the copy. False when either is too much to count (_Passage.times)."""
        before, after = self._before.times(block), self._after.times(block)
        return before is not None and after is not None and after >= max(1, before)

    @cached_property
    def _before(self) -> _Passage:
        """The copy's norm()-ed lines."""
        return _Passage([norm(line) for line in self.lines])

    @cached_property
    def _after(self) -> _Passage:
        """The same of the file as read now."""
        return _Passage([norm(line) for line in self._now])

    @cached_property
    def passage(self) -> str:
        """The copy's norm()-ed lines joined with one space each, as _reflowed reads them."""
        return " ".join(norm(line) for line in self.lines)

    @cached_property
    def passage_now(self) -> str:
        """The same of the file as read now."""
        return " ".join(norm(line) for line in self._now)


# What ended a line for str.splitlines() and is a character of its line for split_lines.
_ENDS_NO_MORE = "\v\f\x1c\x1d\x1e\x85\u2028\u2029"


@final
class NormedLines(Sequence[str]):
    """The lines of a file as read now, each norm()-ed, worked out when one of them is first asked for: a write re-reads
    every file with an open pin, and a pin of a file that has not changed asks for none."""

    def __init__(self, now: Sequence[str]) -> None:
        """The file as read now, one entry per line."""
        self._now: Sequence[str] = now

    @cached_property
    def _all(self) -> list[str]:
        """Every line norm()-ed."""
        return [norm(line) for line in self._now]

    def __len__(self) -> int:
        """How many lines the file has."""
        return len(self._now)

    @overload
    def __getitem__(self, index: int) -> str: ...
    @overload
    def __getitem__(self, index: slice) -> list[str]: ...
    def __getitem__(self, index: int | slice) -> str | list[str]:
        """The norm()-ed line at index, or a list of those in a slice, as a list gives them."""
        return self._all[index]

    def __iter__(self) -> Iterator[str]:
        """The norm()-ed lines in order."""
        return iter(self._all)


@final
class EarlierCount:
    """The lines of a file as Limn numbered them through 0.6.0: a form feed, a vertical tab, U+001C-U+001E, U+0085,
    U+2028 and U+2029 ended a line there too (str.splitlines()). A pin stored by such a release past one of them holds
    a number that names another line now, and its anchor may be a piece of today's line; read by this count both are
    right again. Counted at the first pin that asks and shared by the others."""

    def __init__(self, now: Sequence[str]) -> None:
        """The file as read now, split as every reader splits it (limn.platform.text.split_lines)."""
        self._now: Sequence[str] = now

    @cached_property
    def _pieces(self) -> list[tuple[int, str]]:
        """Each line of the earlier count with today's number of the line it stands in; none when the two agree. They
        do in nearly every file, which its text as a whole tells without taking each line apart."""
        text = "\n".join(self._now)
        if text.count("\n") < len(self._now) and "\r" not in text and not any(end in text for end in _ENDS_NO_MORE):
            return []
        found = [(n, piece) for n, line in enumerate(self._now, 1) for piece in (line + "\n").splitlines()]
        return found if len(found) != len(self._now) else []

    @cached_property
    def lines(self) -> list[str]:
        """The lines by the earlier count; none when it is today's count, as in a file without those characters."""
        return [piece for _, piece in self._pieces]

    @cached_property
    def nlines(self) -> list[str]:
        """lines, norm()-ed."""
        return [norm(line) for line in self.lines]

    def today(self, lo: int, hi: int) -> tuple[int, int]:
        """The range lo..hi of lines by today's numbers. Both ends are lines of lines."""
        return self._pieces[lo - 1][0], self._pieces[hi - 1][0]


def follow_by_diff(
    prev: Sequence[str],
    now: Sequence[str],
    lo: int,
    hi: int,
    diff: LineDiff | None = None,
    *,
    paragraphs: bool = False,
) -> tuple[int, int] | None:
    """Where lines lo..hi (1-based, inclusive) of prev - the file as the pin was last matched on it - are in now, or None:
    the pin is lost. Rows whose values alone changed are told by their names (_by_names, ADR-0127). Any other range the
    diff of whole lines answers for (_by_lines); where it cannot vouch for an answer, the words that are sure to have been
    kept do (_by_words, ADR-0110). An answer that the names speak against is none (_says_otherwise).

    A range of several lines is widened to those of its lines that the answer leaves out (_with_own).

    paragraphs says that a line is a paragraph of a HWP or Word document. There a line is a thing, not a piece of a
    figure or an equation: one that alone was written anew between lines that stayed is still the pinned one, whatever
    it says now (_written_anew).

    diff is line_diff(prev, now) when the caller already has it: a sync reads it once for all the pins of a file."""
    if not 1 <= lo <= hi <= len(prev):
        return None
    diff = line_diff(prev, now) if diff is None else diff
    place = _followed(prev, now, lo, hi, diff)
    if lo < hi:
        return _with_own(diff, lo - 1, hi - 1, place, paragraphs)
    return _written_anew(diff, lo - 1) if place is None and paragraphs else place


def _followed(prev: Sequence[str], now: Sequence[str], lo: int, hi: int, diff: LineDiff) -> tuple[int, int] | None:
    """The answer of follow_by_diff by names, the diff of lines or words, before the range's own lines are counted."""
    named = _by_names(diff, lo - 1, hi - 1)
    if named is not None and not _is_beside_new(diff, named):
        return named
    place = _by_lines(prev, now, lo, hi, diff) or _by_words(diff, lo - 1, hi - 1)
    if place is None or _says_otherwise(diff, lo - 1, hi - 1, place):
        return named
    # A row that was parted into two lines is on both, and its name on the first.
    return place if named is None or place[0] <= named[0] <= named[1] <= place[1] else named


@final
class _Stretches:
    """The stretches of a diff between two certain lines (LineDiff.certain) as words (SureStretch), each read when a pin
    first asks. Together they cost at most STRETCHES_CELLS: the search runs under the pin lock."""

    def __init__(self, diff: LineDiff) -> None:
        """Nothing read yet."""
        self._diff = diff
        self._left = STRETCHES_CELLS
        self._read: dict[tuple[int, int, bool], SureStretch | None] = {}

    def carried(self, first: int, last: int) -> tuple[int, int] | None:
        """Where the words of the previous lines first..last (0-based) are now, or None when they do not tell or reading
        them would take too long. A range over a certain line is read with the stretches on both its sides.

        Text that is now a comment is the range's only when nothing took its place: the old wording is often left as a
        comment beside the new. So the stretch is read again without its comments, and when that tells nothing either, a
        line beside the comment that is not one and is new leaves the pin lost."""
        now = self._diff.now
        place = self._place(first, last, False) or self._by_ends(first, last)
        if place is None or any(map(_is_comment, self._diff.prev[first : last + 1])):
            return place
        if not all(_is_comment(line) for line in now[place[0] : place[1] + 1] if line.strip()):
            return place
        beside = (j for j in (place[0] - 1, place[1] + 1) if 0 <= j < len(now) and j not in self._diff.origin)
        rewritten = any(now[j].strip() and not _is_comment(now[j]) for j in beside)
        return self._place(first, last, True) or (None if rewritten else place)

    def _by_ends(self, first: int, last: int) -> tuple[int, int] | None:
        """Where a range too long to be read as a whole is, by its lines before its first certain line and after its last
        alone, when one of its lines and at least half of them are certain. An end that is no certain line is where its own lines are carried, or,
        with none there now, at the certain line. When its words do not tell and no line outside the range stands before
        the next certain one, all that is new there took the place of the range's lines."""
        diff, certain = self._diff, self._diff.certain
        a, b = bisect_left(certain, first), bisect_right(certain, last) - 1
        written = sum(1 for line in diff.prev[first : last + 1] if line.strip())
        if a > b or 2 * (b - a + 1) < written or self._read_whole(first, last):
            return None
        top, bottom = diff.pairs[certain[a]] or 0, diff.pairs[certain[b]] or 0
        if first < certain[a]:
            above = certain[a - 1] if a else -1
            fresh = range((diff.pairs[above] or 0) + 1 if a else 0, top)
            top = self._end(first, certain[a] - 1, above + 1 == first, [*fresh, top])[0]
        if last > certain[b]:
            below = certain[b + 1] if b + 1 < len(certain) else len(diff.prev)
            fresh = range(bottom + 1, (diff.pairs[below] or 0) if below < len(diff.prev) else len(diff.now))
            bottom = self._end(certain[b] + 1, last, below - 1 == last, [*reversed(fresh), bottom])[1]
        return None if top < 0 or bottom < 0 else (top, bottom)

    def _read_whole(self, first: int, last: int) -> bool:
        """Whether _place has read the stretch around first..last, so that its answer was the words' own."""
        return self._read.get(self._around(first, last), None) is not None

    def _around(self, first: int, last: int, uncommented: bool = False) -> tuple[int, int, bool]:
        """The previous lines between the certain lines around first..last, as the first and the one past the last."""
        certain = self._diff.certain
        a, b = bisect_left(certain, first), bisect_right(certain, last)
        return certain[a - 1] + 1 if a else 0, certain[b] if b < len(certain) else len(self._diff.prev), uncommented

    def _end(self, first: int, last: int, alone: bool, places: Sequence[int]) -> tuple[int, int]:
        """The lines now of the previous lines first..last, which end a range before or after its certain line. places are
        the lines now from the certain line outside to the one inside, that one included; alone says that first..last
        are all that stood there. (-1, -1) when nothing tells."""
        said = next((j for j in places if self._diff.now[j].strip()), places[-1])
        if said == places[-1]:
            return said, said
        return self._place(first, last, False) or ((said, said) if alone else (-1, -1))

    def _place(self, first: int, last: int, uncommented: bool) -> tuple[int, int] | None:
        """carried() by one reading of the stretch, with the comments that are there now left out if uncommented."""
        diff = self._diff
        key = top, below, _ = self._around(first, last, uncommented)
        start = (diff.pairs[top - 1] or 0) + 1 if top else 0
        if key not in self._read:
            now = diff.now[start : (diff.pairs[below] or 0) if below < len(diff.prev) else len(diff.now)]
            now = ["" if _is_comment(line) else line for line in now] if uncommented else now
            self._read[key] = self._stretch(diff.prev[top:below], now)
        stretch = self._read[key]
        place = None if stretch is None else stretch.carried(SourceLine(first - top), SourceLine(last - top))
        return None if place is None else (start + place[0], start + place[1])

    def _stretch(self, old: Sequence[str], new: Sequence[str]) -> SureStretch | None:
        """The lines of one stretch as words, or None when one side has none or comparing them takes more than may be
        spent; what it takes is counted, and a line is not read before the count of lines says that it can fit."""
        if not old or not new or len(old) * len(new) > SURE_CELLS:
            return None
        reading = sum(LINE_COST + CHARACTER_COST * len(line) for lines in (old, new) for line in lines)
        if reading > self._left:
            return None
        self._left -= reading
        stretch = SureStretch([LineText(line) for line in old], [LineText(line) for line in new])
        if stretch.cells > min(SURE_CELLS, self._left):
            return None
        self._left -= stretch.cells
        return stretch


def _is_comment(line: str) -> bool:
    """Whether line starts as a comment does in one of the sources a pin can be on (COMMENT_STARTS)."""
    return line.lstrip().startswith(COMMENT_STARTS)


def _by_words(diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range the previous lines first..last (0-based) are on by their words, when the diff of whole lines does
    not tell; None when the words do not either, or an end of the answer is a line outside the range reworded."""
    place = diff.stretches.carried(first, last)
    if place is None:
        return None
    rewordings = _Rewordings(diff, (first, last))
    return None if any(rewordings.came_from_another(j) for j in place) else (place[0] + 1, place[1] + 1)


def _by_names(diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range the previous lines first..last (0-based) are on, told by names (LineDiff.named), those that left
    the file (LineDiff.left) set aside. Where every line of them has one, in whatever order they stand now, as in a table
    that was sorted anew; else from the first to the last, when these have one. None when the diff kept both ends, which
    answers better, or when the lines there are not the range's alone: a named line of it stands elsewhere, or another
    line there, named or reworded."""
    if diff.pairs[first] is not None and diff.pairs[last] is not None:
        return None
    if diff.named.keys().isdisjoint(range(first, last + 1)):
        return None
    rows = [i for i in range(first, last + 1) if diff.prev[i].strip() and i not in diff.left]
    places = [diff.named.get(i) for i in rows]
    known = [j for j in places if j is not None]
    if not rows or places[0] is None or places[-1] is None:
        return None
    top, bottom = min(known), max(known)
    if len(known) < len(places) and (top, bottom) != (places[0], places[-1]):
        return None
    if any(not first <= diff.named_from.get(j, first) <= last for j in range(top, bottom + 1)):
        return None
    if bottom - top > last - first or len(known) < len(places):
        rewordings = _Rewordings(diff, (first, last))
        brought = (j for j in range(top, bottom + 1) if j not in diff.named_from and diff.now[j].strip())
        if any(rewordings.came_from_another(j) for j in brought):
            return None
    return top + 1, bottom + 1


def _written_anew(diff: LineDiff, i: int) -> tuple[int, int] | None:
    """The 1-based place of previous line i (0-based), without a pair, when its text alone was replaced between two lines
    that stayed (LineDiff.put_for). None when the text there is a line of another place, moved or reworded, or when the
    pinned text itself went elsewhere."""
    j = diff.put_for(i) if diff.pairs[i] is None else None
    if j is None:
        return None
    return None if _Rewordings(diff, (i, i)).came_from_another(j) else (j + 1, j + 1)


def _with_own(
    diff: LineDiff, first: int, last: int, place: tuple[int, int] | None, paragraphs: bool
) -> tuple[int, int] | None:
    """The 1-based range place, where the previous lines first..last (0-based) were followed to, widened to the lines
    beside it that are the range's own: their text stood nowhere else before and stands no more often now. Rows that
    change places, and a row or a copy put in among them, pair one end of a table with a line inside it. A line is
    taken in only when nothing stands between it and the range but lines of the range and new ones (_strangers), and no
    more of these than lines that are won: a line that went into another paragraph does not bring that along.

    A lost range (place None) is where its lines are when all of them stand, in whatever order, with nothing of another
    between them and no more new lines than its own."""
    block = diff.before.lines[first : last + 1]
    own: set[int] = set()
    for text in filter(None, dict.fromkeys(block)):
        there, before = diff.after.spots.get(text, ()), diff.before.spots[text]
        only = len(there) <= len(before) and first <= before[0] and before[-1] <= last
        if only and (place is not None or len(there) == len(before)):
            own.update(there)
        elif place is None:
            return None
    rewordings = _Rewordings(diff, (first, last))
    is_parted = paragraphs or "" in block
    if place is None:
        if not own:
            return None
        top, bottom = min(own), max(own)
        strangers = _strangers(diff, rewordings, set(range(top, bottom + 1)) - own, is_parted)
        return None if strangers is None or strangers > len(own) else (top + 1, bottom + 1)
    top, bottom = place[0] - 1, place[1] - 1
    above = _reach(diff, rewordings, top, sorted((j for j in own if j < top), reverse=True), is_parted)
    return above + 1, _reach(diff, rewordings, bottom, sorted(j for j in own if j > bottom), is_parted) + 1


def _reach(diff: LineDiff, rewordings: "_Rewordings", edge: int, own: Sequence[int], is_parted: bool) -> int:
    """The line of now (0-based) that the range whose end is at edge goes to, by the lines of its own beyond it, the nearest
    first (_with_own)."""
    reached, at, strangers = edge, edge, 0
    for won, j in enumerate(own, 1):
        crossed = _strangers(diff, rewordings, range(min(at, j) + 1, max(at, j)), is_parted)
        if crossed is None:
            break
        at, strangers = j, strangers + crossed
        if strangers <= won:
            reached = j
    return reached


def _strangers(diff: LineDiff, rewordings: "_Rewordings", places: Collection[int], is_parted: bool) -> int | None:
    """How many of these lines of now (0-based) are new, or one more copy of a line of the range of rewordings. None when
    one of them was a line outside the range: paired, named, of a text that stood outside only, or reworded; when one is
    blank, which ends the paragraph or the table, and another is a stranger, unless is_parted: the range has such a line
    itself, or an empty paragraph ends nothing; and for more than OWN_REACH new lines: the search runs under the pin
    lock."""
    first, last = rewordings.own
    new, copies, is_over = 0, 0, False
    for j in places:
        was = diff.origin.get(j, diff.named_from.get(j))
        text = diff.after.lines[j]
        is_over = is_over or (not text and not is_parted)
        if was is not None or not text:
            if not first <= (first if was is None else was) <= last:
                return None
        elif text in diff.before.spots:
            spots = diff.before.spots[text]
            if bisect_left(spots, first) == bisect_right(spots, last):
                return None
            copies += 1
        else:
            new += 1
            if new > OWN_REACH or rewordings.came_from_another(j):
                return None
    return None if is_over and new + copies else new + copies


def _is_beside_new(diff: LineDiff, place: tuple[int, int]) -> bool:
    """Whether the line above or below this 1-based range came in the save and no name tells what it was."""
    around = (j for j in (place[0] - 2, place[1]) if 0 <= j < len(diff.now) and diff.now[j].strip())
    return any(j not in diff.origin and j not in diff.named_from for j in around)


def _says_otherwise(diff: LineDiff, first: int, last: int, place: tuple[int, int]) -> bool:
    """Whether a name, also one that is not sure (LineDiff.heard), tells that the 1-based range place is not where the
    previous lines first..last (0-based) are: it ends on a line that was another one outside the range. Where the diff did
    not keep both ends itself, also when any line in it was, or when one of the range's own stands outside it, or when
    the name of every row in the range is gone and nothing that only these rows had is there (LineDiff.renamed)."""
    top, bottom = place[0] - 1, place[1] - 1
    if (top, bottom) == (diff.pairs[first], diff.pairs[last]) and diff.once[first] and diff.once[last]:
        return False
    rows = [i for i in range(first, last + 1) if diff.prev[i].strip()]
    if rows and all(i in diff.renamed and not any(top <= j <= bottom for j in diff.renamed[i]) for i in rows):
        return True
    if diff.pairs[first] is not None and diff.pairs[last] is not None:
        ends, own = [top, bottom], range(0)
    else:
        ends, own = range(top, bottom + 1), range(first, last + 1)
    return any(not first <= diff.heard_from.get(j, first) <= last for j in ends) or any(
        not top <= diff.heard.get(i, top) <= bottom for i in own
    )


def _by_lines(
    prev: Sequence[str],
    now: Sequence[str],
    lo: int,
    hi: int,
    diff: LineDiff | None = None,
) -> tuple[int, int] | None:
    """Where lines lo..hi (1-based, inclusive) of prev - the file as the pin was last matched on it - are in now, or
    None when the line diff cannot vouch for an answer: the pin is lost.

    The diff (line_diff) pairs each line with an equal line, in order. When an edge has no pair, line wrapping alone
    can account for the changed range if its passage is unique in both versions and stays between the same neighbours
    (_reflowed). When no line of the range is paired, its whole text found at one place is a moved block if that text
    holds a line that occurs once in prev (_moved). Otherwise the range's first and
    last lines go to their pairs; an unpaired one goes to the first (or last) line of the range still there when its
    stretch was deleted, and, when the stretch was replaced, to the line as far from the range's paired lines as it was
    - lines that arrived beyond the range's edge stay outside it - unless the line as far from the stretch's other end
    keeps most of its words, or the line it would go to is a line outside the range reworded, not one of the range's
    (_Rewordings.of_another): lost (_edge_in_doubt). When the answer holds two copies of the range's lines, the range
    goes where its lines stand whole, or is lost (_settled). The answer counts only when it holds something of the
    range's own (LineDiff.kept: a line that occurs once, paired with a line that occurs once now): (1) the pair of such
    a line, (2) a line of mostly the same words that replaced a line occurring once and is no line outside the range
    reworded, or (3) the diff's own answer, every line of the range paired and each one's run of paired neighbours,
    reaching at most RUN_REACH lines past the range, holding such a line, or (4) the diff's own answer, every line of
    the range between two such lines with nothing changed from one to the other (LineDiff.is_enclosed). A figure replaced
    in place pairs only its structure lines, which every figure holds, and is lost, unless its whole text stands at one
    other place: two figures that changed places (_moved). The caller can share line_diff(prev, now) across a file's
    pins."""
    if not 1 <= lo <= hi <= len(prev):
        return None
    diff = line_diff(prev, now) if diff is None else diff
    if diff.pairs[lo - 1] is None or diff.pairs[hi - 1] is None:
        block = [norm(line) for line in prev[lo - 1 : hi]]
        reflow = _reflowed(block, diff.after)
        if reflow == "ambiguous":
            return None
        if reflow is not None:
            # A line paired outside the old range bounds this edit. A copy beyond it, or one already present
            # with different wrapping in the previous version, cannot vouch for the pin.
            start, end = reflow
            if any(pair is not None and pair >= start - 1 for pair in diff.pairs[: lo - 1]) or any(
                pair is not None and pair < end for pair in diff.pairs[hi:]
            ):
                return None
            before, text = diff.before.text, " ".join(block)
            return reflow if before.find(text, before.find(text) + 1) < 0 else None
    paired = any(pair is not None for pair in diff.pairs[lo - 1 : hi])
    if not paired and (moved := _moved(diff, lo - 1, hi - 1)) is not None:
        return moved
    carried = _carried(prev, now, diff, lo - 1, hi - 1)
    return _moved(diff, lo - 1, hi - 1) if carried is None and paired else carried


def _reflowed(block: list[str], passage: _Passage) -> tuple[int, int] | Literal["ambiguous"] | None:
    """The 1-based complete lines of passage holding the same text as block (norm()-ed lines) with different line breaks.
    Joining with one space preserves blank lines as paragraph barriers. A duplicate, including an overlapping copy, must
    not fall through to a weaker partial match. Substrings of larger lines cannot replace a whole range."""
    if not block or any(not line for line in block):
        return None
    text = " ".join(block)
    start = passage.text.find(text)
    if start < 0 or len(_words(text)) < REFLOW_MIN_WORDS:
        return None
    if passage.text.find(text, start + 1) >= 0:
        return "ambiguous"
    stop = start + len(text)
    first = bisect_left(passage.starts, start)
    last = bisect_left(passage.starts, stop) - 1
    if first == len(passage.starts) or passage.starts[first] != start:
        return None
    if passage.starts[last] + len(passage.lines[last]) != stop:
        return None
    candidate = list(passage.lines[first : last + 1])
    # A new break can turn inline text into a source comment or expose words previously in a comment.
    if candidate == block or any("%" in t or "//" in t or t.startswith("#") for t in block + candidate):
        return None
    return first + 1, last + 1


def _carried(prev: Sequence[str], now: Sequence[str], diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range prev[first..last] (0-based) is carried to by the diff, when the place holds a line of the
    range's own: what vouches for a place is checked on the place the range goes to, not on the span the diff gave
    before _settled chose between two copies."""
    pairs = diff.pairs
    rewordings = _Rewordings(diff, (first, last))
    start, end = _start(prev, now, pairs, rewordings), _end(prev, now, pairs, rewordings)
    if start is None or end is None or end < start:
        return None
    settled = _settled(prev, now, pairs, (first, last), (start, end))
    if settled is None:
        return None
    s, e = settled
    lines = range(first, last + 1)
    trusted = any(diff.kept(i) and (pair := pairs[i]) is not None and s <= pair <= e for i in lines) or any(
        diff.once[i] and _replaced_alike(prev, now, pairs, i, settled, rewordings) for i in lines
    )
    if not trusted and settled == (start, end) and all(pairs[i] is not None for i in lines):
        trusted = all(map(diff.is_enclosed, lines)) or _runs_anchored(diff, first, last)
    return (s + 1, e + 1) if trusted else None


def _settled(
    prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], old: tuple[int, int], new: tuple[int, int]
) -> tuple[int, int] | None:
    """new, the diff's ends (0-based in now) of the range old (0-based in prev), unless the lines between them hold
    one of the range's own lines more often than the range itself does. Then the place where the range's lines stand
    whole, at the shift of one of its paired lines, must match more of them than any other such place and more than
    half, else None (None too when finding it would take over SETTLE_CELLS comparisons); the range goes there when it
    misses fewer of them than new takes in lines that are not the range's, and keeps new otherwise. Equal lines pair
    in order, so two copies of a block - one inserted right before or after the range, a copy pasted beside it, a
    block moved in after the range's last line - can pair the range's first lines with one copy and its last with the
    other, and the range would take in both; a line added inside the range that it already holds (a second
    \\midrule) is not two copies, and the whole block that skips it misses more lines than the one line new takes
    in."""
    first, last = old
    start, end = new
    own = _counts(prev[first : last + 1])
    there = _counts(now[start : end + 1])
    if all(there.get(t, 0) <= n for t, n in own.items()):
        return new
    size = last - first + 1
    paired = [pair - i for i in range(first, last + 1) if (pair := pairs[i]) is not None]
    shifts = set(paired)
    if size * len(shifts) > SETTLE_CELLS:
        return None
    scored = sorted(
        (
            (_matched(prev, now, old, shift), shift)
            for shift in shifts
            if first + shift >= 0 and last + shift < len(now)
        ),
        reverse=True,
    )
    if not scored:
        return None
    best, shift = scored[0]
    if 2 * best <= size or (len(scored) > 1 and scored[1][0] == best):
        return None
    if size - best >= (end - start + 1) - len(paired):  # the diff's ends are off by no more lines
        return new
    return first + shift, last + shift


def _counts(lines: Sequence[str]) -> dict[str, int]:
    """How often each line occurs (norm()-ed, blank lines left out)."""
    counts: dict[str, int] = {}
    for line in lines:
        text = norm(line)
        if text:
            counts[text] = counts.get(text, 0) + 1
    return counts


def _matched(prev: Sequence[str], now: Sequence[str], old: tuple[int, int], shift: int) -> int:
    """How many lines of prev[old] (0-based, inclusive) stand as they are in now, shift lines away."""
    return sum(1 for j in range(old[0], old[1] + 1) if now[j + shift] == prev[j])


@dataclass(frozen=True)
class _Said:
    """What a line says (_Likeness): pieces, its start and every word and number; and runs, what it is told by - its words
    and its runs of two and three neighbouring pieces."""

    pieces: Set[str]
    runs: Set[tuple[str, ...]]


@final
class _Likeness:
    """How near the lines a save brought are to the lines it replaced.

    A line is read as its words and numbers in order, behind a mark for its start. Two lines are as near as what both
    say weighs: each word, and each two and three neighbouring pieces, weighing the less the more of the previous lines
    say it. What all rows of a table say tells none of them from another; the name one of them starts with does. A
    number says something only beside a word or the line's start, and nothing when the save drew its kind (_kinds) anew:
    the replaced lines hold a number of that kind that the new ones do not, and the new ones one that the replaced do
    not. So are the values of a table run again, of which some fall on a neighbour's old ones, and not the numbers that
    name its rows."""

    def __init__(self, prev: Sequence[str], replaced: Set[int], new: Mapping[int, str]) -> None:
        """The previous lines, which of them the save replaced, and the lines it brought by their place (0-based)."""
        rows = [_PIECE_RE.findall(line) for line in prev]
        self._new = {j: _PIECE_RE.findall(line) for j, line in new.items()}
        self._read_new: dict[int, _Said] = {}
        before, after = _numbers(rows[k] for k in replaced), _numbers(self._new.values())
        kinds = before.keys() & after.keys()
        self._anew = {kind for kind in kinds if before[kind] - after[kind] and after[kind] - before[kind]}
        self._old = {k: self._read(rows[k]) for k in replaced}
        self._sayers: dict[tuple[str, ...], list[int]] = {}
        for k, said in self._old.items():
            for run in said.runs:
                self._sayers.setdefault(run, []).append(k)
        count = {run: len(sayers) for run, sayers in self._sayers.items()}
        for k, row in enumerate(rows):
            if k not in replaced:
                for run in self._read(row).runs & count.keys():
                    count[run] += 1
        self._weight = {run: RUN_WEIGHT // n for run, n in count.items()}

    def _read(self, row: Sequence[str]) -> _Said:
        """What a line of these pieces says. A number drawn anew parts what stands on its two sides."""
        parts = [[_LINE_START]]
        for piece, kind in _kinds(row):
            if kind in self._anew:
                parts.append([])
            else:
                parts[-1].append(piece)
        pieces = {_LINE_START, *row}
        words = {piece for piece in pieces if not piece[0].isdigit()}
        runs: set[tuple[str, ...]] = set()
        for part in parts:
            runs.update(zip(part, part[1:], strict=False))
            runs.update(zip(part, part[1:], part[2:], strict=False))
        runs = {run for run in runs if not words.isdisjoint(run)}
        runs.update((word,) for word in words - {_LINE_START})
        return _Said(pieces, runs)

    def _said(self, j: int) -> _Said:
        """What new line j says, read when first asked."""
        if j not in self._read_new:
            self._read_new[j] = self._read(self._new[j])
        return self._read_new[j]

    def steps(self, j: int) -> int:
        """How many steps near(j) takes: for each thing new line j says, the replaced lines that say it."""
        return sum(len(self._sayers.get(run, ())) for run in self._said(j).runs)

    def near(self, j: int) -> dict[int, int]:
        """How near new line j each replaced line is that says something it does."""
        near: dict[int, int] = {}
        for run in self._said(j).runs & self._sayers.keys():
            weight = self._weight[run]
            for k in self._sayers[run]:
                near[k] = near.get(k, 0) + weight
        return near

    def half(self, k: int, j: int) -> bool:
        """Whether replaced line k and new line j share SIMILAR_WORDS of the pieces they hold. A number that only one of
        them holds is not counted: a value that was measured again makes no other line of a short row."""
        old, new = self._old[k].pieces, self._said(j).pieces
        both = len(old & new)
        words_apart = sum(1 for piece in old ^ new if not piece[0].isdigit())
        return both >= SIMILAR_WORDS * (both + words_apart)

    def keeps(self, mine: int, k: int, j: int) -> bool:
        """Whether new line j still says SIMILAR_WORDS, by weight, of what line mine says and line k does not."""
        own = {run: self._weight[run] for run in self._old[mine].runs - self._old[k].runs}
        kept = [weight for run, weight in own.items() if run in self._said(j).runs]
        return bool(kept) and sum(kept) >= SIMILAR_WORDS * sum(own.values())


def _kinds(row: Sequence[str]) -> Iterator[tuple[str, tuple[str, int] | None]]:
    """Each piece of a line with the kind of number it is, None for a word. A kind is the word last before the number, or
    the mark for the line's start, and how many numbers have come since: the numbers that name the rows of a table stand
    behind the word they all start with, and are not drawn anew by a year changed in a sentence elsewhere."""
    word, since = _LINE_START, 0
    for piece in row:
        if piece[0].isdigit():
            since += 1
            yield piece, (word, since)
        else:
            word, since = piece, 0
            yield piece, None


def _numbers(rows: Iterable[Sequence[str]]) -> dict[tuple[str, int], set[str]]:
    """The numbers of the lines by their kind (_kinds)."""
    numbers: dict[tuple[str, int], set[str]] = {}
    for row in rows:
        for piece, kind in _kinds(row):
            if kind is not None:
                numbers.setdefault(kind, set()).add(piece)
    return numbers


@final
class _Rewordings:
    """Whose rewording a new line of a replaced stretch is: a line of the pin's range, or one of the lines outside it
    that were replaced in the same save. A table row, a list item or a sentence of one kind keeps half the words of the
    row next to it, so being like the pin's old line is not enough to be it: when a row is deleted and the next one
    edited, or two rows change places and both are edited, the new line is nearer to its own old self (_Likeness). The
    answers of one pin share one bound of REWORDING_STEPS, and once it is spent every line is another's, at no cost: the
    search runs under the pin lock."""

    def __init__(self, diff: LineDiff, own: tuple[int, int]) -> None:
        """The diff the pin follows, and the pin's range own (0-based first and last line of prev)."""
        self.own = own
        self._diff = diff
        self._left = REWORDING_STEPS
        self._answers: dict[int, bool] = {}
        self._grown: dict[tuple[int, int, int, int], tuple[int, int] | None] = {}

    def stretch(self, i: int) -> tuple[int, int, int, int]:
        """The unpaired stretch around line i of prev (LineDiff.stretch)."""
        return self._diff.stretch(i)

    @cached_property
    def _alone(self) -> bool:
        """Whether the save replaced no line outside the range: every new line is the range's own."""
        return all(self.own[0] <= k <= self.own[1] for k in self._diff.replaced)

    def of_another(self, i: int, j: int) -> bool:
        """Whether line j of now, in the stretch that replaced line i of the range, is a line outside the range
        reworded, or cannot be told from one (_anothers). True as well once the steps run out."""
        if self._alone:
            return False
        if j not in self._answers:
            self._answers[j] = self._anothers(self.stretch(i), j)
        return self._answers[j] or self._left <= 0

    def came_from_another(self, j: int) -> bool:
        """of_another for a line j of now wherever it stands: a line paired with one of prev is another's when that one
        is outside the range."""
        at = self._diff.origin
        if j in at:
            return not self.own[0] <= at[j] <= self.own[1]
        if self._alone:
            return False
        places = self._diff.places
        n = bisect_left(places, j)
        before = places[n - 1] if n else None
        i = 0 if before is None else at[before] + 1
        if i < len(self._diff.pairs) and self._diff.pairs[i] is None:
            return self.of_another(i, j)
        return self._anothers((i, i - 1, 0 if before is None else before + 1, j), j) or self._left <= 0

    def grown(self, i: int) -> tuple[int, int] | None:
        """The first and last line of now (0-based) that hold the text of the range's lines around line i, when more lines
        replaced them than there were and the range held every line replaced there. With no neighbour among those
        lines, a new one that keeps their words is not a neighbour reworded alike: a paragraph was split, or lines
        arrived beside or inside it (_text_kept). None when words do not tell, or one of the two lines is a line of
        another place reworded: the edge is then told by its distance (_start, _end)."""
        stretch = self.stretch(i)
        start, end, first_now, last_now = stretch
        were, are = end - start + 1, last_now - first_now + 1
        if are <= were or start < self.own[0] or end > self.own[1] or were + are > GROWN_LINES:
            return None
        if stretch not in self._grown:
            kept = _text_kept(self._diff.prev[start : end + 1], self._diff.now[first_now : last_now + 1])
            span = None if kept is None else (first_now + kept[0], first_now + kept[1])
            self._grown[stretch] = None if span is None or any(self.of_another(i, j) for j in span) else span
        return self._grown[stretch]

    def _anothers(self, stretch: tuple[int, int, int, int], j: int) -> bool:
        """Whether line j of now, in this stretch, is a line outside the range reworded, or cannot be told from one.

        It is when the replaced line nearest to it (_Likeness) lies outside the range, unless the two share less than
        half their pieces, or j still says half of what the range's own nearest line says and that one does not: two
        lines joined into one keep the pin of each. In a stretch that lost or gained lines, a line of that stretch as
        near as the range's is enough, since nothing there tells which line went. Otherwise j stands where the range's
        line did and stays the range's, unless one line alone is nearer and has left its own place (_displaced): when
        a table is run again its values fall on a neighbour's old ones now and then, and its rows stand where they
        stood."""
        first, last = self.own
        start, end, first_now, last_now = stretch
        near = self._near(j)
        mine = max((k for k in near if first <= k <= last), key=lambda k: (near[k], -k), default=None)
        own = 0 if mine is None else near[mine]
        top = max((near[k] for k in near if not first <= k <= last), default=0)
        nearest = [k for k in near if near[k] == top and not first <= k <= last] if top >= own else []
        for k in nearest:
            untold = start <= k <= end and end - start != last_now - first_now
            if not untold and (top == own or len(nearest) > 1):
                continue
            if not self._diff.likeness.half(k, j) or (mine is not None and self._diff.likeness.keeps(mine, k, j)):
                continue
            if untold or self._displaced(k):
                return True
        return False

    def _displaced(self, k: int) -> bool:
        """Whether line k of prev has left its place: its stretch was deleted, or the line that stands as far from the
        stretch's start as k did says nothing k said, or is nearer to another replaced line."""
        start, _, first_now, last_now = self.stretch(k)
        place = min(last_now, first_now + (k - start))
        if place < first_now:
            return True
        near = self._near(place)
        return max(near.values(), default=1) > near.get(k, 0)

    def _near(self, j: int) -> dict[int, int]:
        """_Likeness.near of line j of now, its steps counted against the bound; nothing once they run out."""
        if self._left > 0:
            self._left -= self._diff.likeness.steps(j)
        return self._diff.likeness.near(j) if self._left > 0 else {}


def _start(prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], rewordings: _Rewordings) -> int | None:
    """The line of now (0-based) the range's first line i goes to: its pair, the first line of the range still there
    when its stretch was deleted, or the line of the stretch that replaced it as far from the stretch's end - from the
    range's paired lines after it - as i was: lines that arrived above the range stay outside it. When the stretch
    gained lines and was the range's alone, the first line that holds its text (_Rewordings.grown). None when the line
    as far from the stretch's start keeps most of i's words, or the line i goes to is a neighbour's (_edge_in_doubt)."""
    i, last = rewordings.own
    pair = pairs[i]
    if pair is not None:
        return pair
    start, end, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return next((p for p in pairs[i : last + 1] if p is not None), None)
    if (grown := rewordings.grown(i)) is not None:
        return grown[0]
    usual = max(first_now, last_now - (end - i))
    return None if _edge_in_doubt(prev, now, i, usual, min(last_now, first_now + (i - start)), rewordings) else usual


def _end(prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], rewordings: _Rewordings) -> int | None:
    """The line of now (0-based) the range's last line i goes to, as _start does from the other end: the last line that
    holds the range's text, as far from the stretch's start as i was, or None when the line as far from its end may be i reworded, or the line i goes to is a
    neighbour's (_edge_in_doubt)."""
    first, i = rewordings.own
    pair = pairs[i]
    if pair is not None:
        return pair
    start, end, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return next((p for p in reversed(pairs[first : i + 1]) if p is not None), None)
    if (grown := rewordings.grown(i)) is not None:
        return grown[1]
    usual = min(last_now, first_now + (i - start))
    return None if _edge_in_doubt(prev, now, i, usual, max(first_now, last_now - (end - i)), rewordings) else usual


def _edge_in_doubt(
    prev: Sequence[str], now: Sequence[str], i: int, usual: int, other: int, rewordings: _Rewordings
) -> bool:
    """Whether the range's edge line i of prev, replaced by other lines, may not be usual, the line of now as far from
    the range's paired lines as i was. In a stretch that changed length, other - as far from its other end - keeps
    most of i's words (_similar): i was either reworded with lines added on the range's side of it, or a neighbour was
    reworded into its words - two sentences that differ in their subject keep half their words - and words cannot tell
    which, nor which of the two is i when usual keeps them too. In any stretch, usual is a line outside the range
    reworded (_Rewordings.of_another): i was deleted, or the two changed places."""
    return (usual != other and _similar(prev[i], now[other])) or rewordings.of_another(i, usual)


def _once(lines: Sequence[str]) -> list[bool]:
    """For each line, whether its text (norm()-ed, not blank) occurs on no other line."""
    texts = [norm(t) for t in lines]
    counts: dict[str, int] = {}
    for t in texts:
        counts[t] = counts.get(t, 0) + 1
    return [bool(t) and counts[t] == 1 for t in texts]


def _replaced_alike(
    prev: Sequence[str],
    now: Sequence[str],
    pairs: Sequence[int | None],
    i: int,
    answer: tuple[int, int],
    rewordings: _Rewordings,
) -> bool:
    """Whether unpaired line i of prev was replaced by a line of mostly its words (_similar) inside answer (0-based
    first and last lines of now): the line of the stretch that replaced it as far from the stretch's start as i was,
    or as far from its end - and not a line outside the range reworded (_Rewordings.of_another); or by more lines that
    hold its stretch's text between them (_Rewordings.grown). A line left outside the answer vouches for nothing in it - two sentences that differ in their subject keep half their words, and words
    cannot tell a rewording from its neighbour."""
    if pairs[i] is not None:
        return False
    first, last, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return False
    grown = rewordings.grown(i)
    if grown is not None and answer[0] <= grown[0] and grown[1] <= answer[1]:
        return True
    near = {min(last_now, first_now + (i - first)), max(first_now, last_now - (last - i))}
    return any(
        answer[0] <= j <= answer[1] and _similar(prev[i], now[j]) and not rewordings.of_another(i, j) for j in near
    )


def _text_kept(old: Sequence[str], new: Sequence[str]) -> tuple[int, int] | None:
    """The first and last of the new lines (0-based) that hold the old lines' text between them, or None when words do
    not tell.

    One line is the old text reworded: the one that shares the most words with it. A further line holds some of that text
    too when most of what it says beyond the lines already taken is the old text's: the rest of a paragraph that was
    split says what the first part left out, while a sentence of the same kind that arrived beside it repeats what the
    reworded one says and adds words of its own. The lines taken keep mostly the old text's words between them, as one
    reworded line must (_similar). Two lines equally like the old text, neither with more of it than the other, may
    each be it reworded. A comment is no text of the range - the old wording is often left as one above the new -
    unless the range held one."""
    said = set[str]().union(*map(_words, old))
    held_comment = any(line.lstrip().startswith(COMMENT_STARTS) for line in old)
    words = {
        j: found
        for j, line in enumerate(new)
        if (found := _words(line)) and (held_comment or not line.lstrip().startswith(COMMENT_STARTS))
    }
    if not words:
        return None
    alike = {j: len(found & said) / len(found | said) for j, found in words.items()}
    best, *others = sorted(words, key=lambda j: (-alike[j], j))
    held, taken = set(words[best]), [best]
    for j in others:
        beyond = words[j] - held
        if 2 * len(beyond & said) > len(beyond):
            taken.append(j)
            held |= words[j]
    if not _alike(said, held):
        return None
    if any(alike[j] == alike[best] and j not in taken for j in others):
        return None
    return min(taken), max(taken)


def _words(line: str) -> set[str]:
    """The words of a line (TOKEN_RE) outside command names and [...] options."""
    return set(TOKEN_RE.findall(_COMMAND_RE.sub(" ", _OPTION_RE.sub(" ", line))))


def _similar(old: str, new: str) -> bool:
    """Whether new keeps mostly old's words (_alike). By words, not characters: two image paths that differ in a name
    and a number are alike character by character, and a figure replaced in place would be followed."""
    return _alike(_words(old), _words(new))


def _alike(old: Set[str], new: Set[str]) -> bool:
    """Whether the words new are the words old reworded, for an old line of SIMILAR_MIN_WORDS words or more: at least
    SIMILAR_WORDS of the words either holds are in both; or, when one of the two is much shorter, CUT_WORDS of the
    shorter one's words are in the longer and it is at least CUT_LEAST of its size - a paragraph asked to be shorter
    says a third of what it said, in its own words, while another paragraph of the document has words of its own."""
    if len(old) < SIMILAR_MIN_WORDS:
        return False
    both, (short, long) = len(old & new), sorted((len(old), len(new)))
    cut = short >= SIMILAR_MIN_WORDS and short >= CUT_LEAST * long and both >= CUT_WORDS * short
    return cut or both >= SIMILAR_WORDS * len(old | new)


def _runs_anchored(diff: LineDiff, first: int, last: int) -> bool:
    """Whether every line of the range first..last (0-based, all paired) sits in a run of lines paired next to one
    another that holds a line the diff kept (LineDiff.kept), a run reaching at most RUN_REACH lines past either end of
    the range. One pass numbers the runs, so a long run of one repeated line is not walked again for each of its
    lines."""
    pairs = diff.pairs
    floor, ceiling = max(0, first - RUN_REACH), min(len(pairs) - 1, last + RUN_REACH)
    run: list[int] = []  # the run number of each line from floor
    held: list[bool] = []  # whether each run holds a line the diff kept
    for k in range(floor, ceiling + 1):
        if k > floor and _next_to(pairs, k - 1, k):
            held[-1] = held[-1] or diff.kept(k)
        else:
            held.append(diff.kept(k))
        run.append(len(held) - 1)
    return all(held[run[i - floor]] for i in range(first, last + 1))


def _next_to(pairs: Sequence[int | None], a: int, b: int) -> bool:
    """Whether lines a and b = a + 1 of prev are both paired, with lines next to each other in now."""
    pa, pb = pairs[a], pairs[b]
    return pa is not None and pb is not None and pb == pa + 1


def _moved(diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """Where the range first..last (0-based) of the previous lines went as a whole: the one place of now where its text
    stands, line by line (norm()-ed), as a 1-based range. None when
    it stands nowhere or at several places.

    The text must hold a line that occurs once among the previous lines, so that it stood nowhere else before: a line
    every figure holds (\\centering) found elsewhere is another block's. The block is looked for only where that line now
    stands, and not at all (None) when checking those places would take over SETTLE_CELLS comparisons: the search runs
    under the pin lock."""
    if not any(diff.once[first : last + 1]):
        return None
    old, fresh = diff.before.lines[first : last + 1], diff.after.lines
    key = next(i for i in range(first, last + 1) if diff.once[i]) - first
    n = len(old)
    starts = [j - key for j in diff.after.spots.get(old[key], ()) if key <= j <= len(fresh) - n + key]
    if len(starts) * n > SETTLE_CELLS:
        return None
    hits = [s for s in starts if all(fresh[j] == old[j - s] for j in range(s, s + n))]
    return (hits[0] + 1, hits[0] + n) if len(hits) == 1 else None


# ---------------------------------------------------------------- Finding an anchor without a copy
#
# After a restart, for a pin matched on another version, a lost pin or a moved checkout there is no copy to diff
# against, and the anchor is looked up in the file. A head line that recurs (\begin{figure}[t]) does not say which one
# is the pin's; the candidates are told apart by the drag's words or by the pin still standing where it was, and a pin
# that cannot be told apart is lost (ADR-0064 D4-D6).

# The drag's words a candidate must hold (score_range) to be chosen, and how far it must lead the next candidate.
QUOTE_SCORE = 0.5
QUOTE_LEAD = 0.2
# The fewest weighted words a quote chooses by: one word names no place, as a pick's by_text needs two.
QUOTE_WORDS = 2
# The least half-width of the window the tail is looked for in around where the head puts it.
TAIL_WINDOW = 10

_BEGIN_RE = re.compile(r"\\begin\{([^}]+)\}")
_END_RE = re.compile(r"\\end\{([^}]+)\}")
_ENV_LINE_RE = re.compile(r"\\(?:begin|end)\{[^}]*\}")


@dataclass(frozen=True)
class Found:
    """The anchor was found at lo..hi. exact means the anchor can be taken again without changing what it names:
    both ends matched as they are, or the entire anchored passage matched across new line breaks."""

    lo: int
    hi: int
    exact: bool


def find_anchor(
    anchor: Mapping[str, object],
    lo: int,
    hi: int,
    nlines: Sequence[str],
    lines: Sequence[str],
    weights: TokenWeights,
    stale: bool,
) -> Found | None:
    """Where the pin at lo..hi with anchor is in the file whose lines are lines (nlines norm()-ed), or None: lost.

    When the anchor holds the entire passage (one or two lines), a unique reflow precedes partial edge matches
    for a pin not already lost. Otherwise the candidates are the lines equal to the head. Without one, a pin not
    yet lost tries the first 40 characters of a head that names its place at its old place only - elsewhere they
    may start another paragraph, and those of \\begin{figure} start \\begin{figure}[t] - and then the lines equal to
    its tail. Each candidate's range ends at the \\end that pairs with a \\begin head, else at the tail found within max(TAIL_WINDOW, d)
    lines of where the head puts it (d: the old head-to-tail distance), else at the old length.

    weights are the drag's words (the pin's quote; empty when the pin has none to use), counted as whole words. With
    QUOTE_WORDS of them or more, a candidate scoring QUOTE_SCORE that leads the next by QUOTE_LEAD is chosen, else one
    exact head that names its place (its words were edited). With fewer, as without them, one exact head that names
    its place is taken; a tail alone only when it names its place and is the only one; and a head that names nothing
    (\\begin{figure}[t]) only where the anchor's head and tail still stand as they are at lo..hi. A lost pin (stale)
    comes back only on a head equal to its own with its tail found as it is too, even where its quote chose it: its
    old place may hold other text by now, and a copy of its block made before its text was edited is the one place
    left with its old head, which no other candidate contests. A range cut shorter than its anchor (its tail line would come before
    its head line) is lost: its anchor no longer says where it is."""
    head, tail = _text(anchor.get("head")), _text(anchor.get("tail"))
    ho, to = anchor_offset(anchor.get("head_off")), anchor_offset(anchor.get("tail_off"))
    reach = (hi - to) - (lo + ho)
    if reach < 0:  # the range was cut shorter than its anchor: its lines no longer say where the range is
        return None
    shape = _Shape(head, tail, ho, to, reach, hi - lo, _env_of(head, tail))
    kind = "exact"
    heads = [i for i, t in enumerate(nlines) if head and t == head]
    if (
        not stale
        and not ho
        and not to
        and (
            (reach == 0 and head == tail and not heads)
            or (reach == 1 and not any(i + 1 < len(nlines) and nlines[i + 1] == tail for i in heads))
        )
    ):
        reflow = _reflowed([head] if reach == 0 else [head, tail], _Passage(nlines))
        if reflow == "ambiguous":
            return None
        if reflow is not None:
            return Found(*reflow, True)
    old = lo + ho - 1
    key = partial_key(head) if head else None
    if not heads and not stale and key is not None and _strong(head) and 0 <= old < len(nlines) and key in nlines[old]:
        heads, kind = [old], "partial"
    if heads:
        found = [_from_head(shape, nlines, h, kind == "exact") for h in heads]
    elif tail and not stale:
        found, kind = [_from_tail(shape, len(nlines), t) for t, text in enumerate(nlines) if text == tail], "tail"
    else:
        found = []
    if not found:
        return None
    one = found[0] if kind == "exact" and len(found) == 1 and _strong(head) and (found[0].exact or not stale) else None
    if len(weights) >= QUOTE_WORDS:
        scored = sorted(
            (
                (score_range(weights, lines, f.lo, f.hi, include_neighbors=False, whole_words=True), n)
                for n, f in enumerate(found)
            ),
            reverse=True,
        )
        best, runner_up = scored[0][0], scored[1][0] if len(scored) > 1 else 0.0
        if best >= QUOTE_SCORE and best - runner_up >= QUOTE_LEAD:
            chosen = found[scored[0][1]]
            return chosen if chosen.exact or not stale else None  # a lost pin needs its tail as it is, quote or not
        return one
    if kind == "tail":
        return found[0] if len(found) == 1 and _strong(tail) else None
    if kind == "partial" or one is not None:
        return found[0]
    return Found(lo, hi, True) if not stale and _stands_as_it_was(shape, lo, hi, nlines) else None


@dataclass(frozen=True)
class _Shape:
    """What find_anchor knows of the pin's range: its anchor lines and offsets, the head-to-tail distance, the
    range's length less one, and the environment a \\begin head and its \\end tail name (None otherwise)."""

    head: str
    tail: str
    head_off: int
    tail_off: int
    reach: int
    span: int
    env: str | None


def _from_head(shape: _Shape, nlines: Sequence[str], h: int, exact: bool) -> Found:
    """The range of a candidate head on line h (0-based): to its paired \\end, or to the tail within the window, or the
    old length."""
    if shape.env is not None:
        t = _env_end(nlines, h, shape.env)
    else:
        k = max(TAIL_WINDOW, shape.reach)
        aim = h + shape.reach
        near = [j for j in range(max(h, aim - k), min(len(nlines), aim + k + 1)) if _matches(shape.tail, nlines[j])]
        as_is = [j for j in near if nlines[j] == shape.tail]  # a tail as it is before one by its first 40 characters
        t = min(as_is or near, key=lambda j: abs(j - aim)) if near else None
    new_lo = max(1, h + 1 - shape.head_off)
    new_hi = t + 1 + shape.tail_off if t is not None else new_lo + shape.span
    new_hi = max(new_lo, min(len(nlines), new_hi))
    return Found(new_lo, new_hi, exact and t is not None and nlines[t] == shape.tail)


def _from_tail(shape: _Shape, size: int, t: int) -> Found:
    """The range of a candidate tail on line t (0-based), the head the old distance above it."""
    new_lo = max(1, t - shape.reach + 1 - shape.head_off)
    return Found(new_lo, max(new_lo, min(size, t + 1 + shape.tail_off)), False)


def _stands_as_it_was(shape: _Shape, lo: int, hi: int, nlines: Sequence[str]) -> bool:
    """Whether the anchor's head and tail are at lo..hi as they are, not only by their first 40 characters: a longer
    head of another block (\\begin{figure}[t] for \\begin{figure}) holds those."""
    h, t = lo + shape.head_off - 1, hi - shape.tail_off - 1
    return (
        bool(shape.head and shape.tail)
        and 0 <= h < len(nlines)
        and 0 <= t < len(nlines)
        and (nlines[h], nlines[t]) == (shape.head, shape.tail)
    )


def _text(value: object) -> str:
    """An anchor line as stored, or "" for a value that is not a string."""
    match value:
        case str():
            return value
        case object():
            return ""


def _matches(needle: str, text: str) -> bool:
    """An anchor line's matching on one line, as anchor_holds and anchor_stands match (line_anchors._line_is): equal, or
    holding the first 40 characters of a needle of 12 or more."""
    key = partial_key(needle) if needle else None
    return bool(needle) and (text == needle or (key is not None and key in text))


def _env_of(head: str, tail: str) -> str | None:
    """The environment a head starting with \\begin{X} and a tail that is \\end{X} name, else None."""
    begin, end = _BEGIN_RE.match(head), _END_RE.fullmatch(tail)
    return begin.group(1) if begin and end and begin.group(1) == end.group(1) else None


def _env_end(nlines: Sequence[str], h: int, name: str) -> int | None:
    """The line (0-based) of the \\end{name} that closes the \\begin{name} on line h, counting nested ones and not
    those in a comment."""
    depth = 0
    for j in range(h, len(nlines)):
        code = strip_comment(nlines[j])
        depth += sum(1 for m in _BEGIN_RE.finditer(code) if m.group(1) == name)
        depth -= sum(1 for m in _END_RE.finditer(code) if m.group(1) == name)
        if depth <= 0:
            return j
    return None


def _strong(line: str) -> bool:
    """Whether a line names its place by itself: a word is left outside \\begin/\\end, [...] options and command
    names. \\begin{figure}[t] and \\centering name nothing; a caption or a sentence does."""
    return bool(_words(_ENV_LINE_RE.sub(" ", line)))


def no_weights(_quote: str) -> TokenWeights:
    """No words to weigh a quote by: the default of a caller that has no file version to weigh it in."""
    return ()


def _applied(text: str, nlines: Sequence[str], span: LineSpan, prev: Previous) -> tuple[int, int] | None:
    """Where the suggested text of a pin at span stands in the file as read now (nlines, norm()-ed) once the edit was
    made as it was suggested, as a 1-based range; None when it does not say. prev is the version the pin was last
    matched on, with its lines at span.

    The author wrote these lines to stand in the place of the pin's, so where they stand whole is the pin's place
    however few words they share with the lines they replaced. That holds only of a text that this edit put in. It must
    stand at one place, as it is or wrapped anew (_reflowed), between the nearest lines the diff paired above and below
    the range; where else the file says it - a heading or a table's cell often does - tells nothing. No line of the range
    may be paired with one beside it, also where the file says that line elsewhere too, as cells of a table do: then the
    text was written next to the pin's lines, not for them. And where
    prev says the text already - in the middle of a line or over other lines too - it must be all that stands between
    those two: the pin's lines may hold it, and parting or filling them leaves it on lines of its own beside the rest of
    them. What is not told here the diff judges. An empty text deletes the lines and leaves nothing to follow."""
    block = [norm(line) for line in text.split("\n")]
    joined = " ".join(block)
    if not any(block) or joined not in prev.passage_now:
        return None
    pairs = prev.diff.pairs
    above = max((pair for pair in pairs[: span.lo - 1] if pair is not None), default=-1)
    below = min((pair for pair in pairs[span.hi :] if pair is not None), default=len(nlines))
    between = nlines[above + 1 : below]
    place = _standing(block, between) or _reflowed(block, _Passage(between))
    if place is None or place == "ambiguous":
        return None
    first, last = above + place[0], above + place[1]
    beside = any((pair := pairs[i]) is not None and not first <= pair <= last for i in range(span.lo - 1, span.hi))
    alone = not any(nlines[above + 1 : first]) and not any(nlines[last + 1 : below])
    return (first + 1, last + 1) if not beside and (alone or joined not in prev.passage) else None


def _standing(block: Sequence[str], nlines: Sequence[str]) -> tuple[int, int] | Literal["ambiguous"] | None:
    """The 1-based range of nlines where the block (norm()-ed lines) stands whole, line by line; None when nowhere,
    "ambiguous" when at several places or when telling would take over SETTLE_CELLS comparisons."""
    size = len(block)
    starts = [start for start in range(len(nlines) - size + 1) if nlines[start] == block[0]]
    if len(starts) * size > SETTLE_CELLS:
        return "ambiguous"
    places = [start for start in starts if all(nlines[start + i] == line for i, line in enumerate(block))]
    if len(places) > 1:
        return "ambiguous"
    return (places[0] + 1, places[0] + size) if places else None


def _recounted(
    pin: OpenPin,
    span: LineSpan,
    anchor: Mapping[str, object],
    lines: Sequence[str],
    nlines: Sequence[str],
    path: str,
    earlier: EarlierCount,
) -> OpenPin | None:
    """The pin with today's numbers when it holds an earlier release's: the file is the version it was synced at, its
    anchor does not stand at lo..hi by today's count and does by the earlier one. None otherwise, for a lost pin too.

    The text did not move, so sync stays as it was: the mark is as exact as before. rev grows when the range has other
    numbers, as for any change of them. A pin whose anchor stands at lo..hi by both counts (the file repeats those
    lines exactly as far apart as the counts differ) cannot be told from one numbered today and is left alone."""
    if not earlier.lines or pin.core.stale or anchor_stands(anchor, span.lo, span.hi, nlines):
        return None
    if not anchor_stands(anchor, span.lo, span.hi, earlier.nlines) or span.hi > len(earlier.lines):
        return None
    out = dict(pin.record)
    lo, hi = earlier.today(span.lo, span.hi)
    out["lo"], out["hi"] = lo, hi
    out["anchor"] = anchor_of(lines, lo, hi, comment_marker(path)) or anchor
    if (lo, hi) != (span.lo, span.hi):
        out["rev"] = rev_after(pin.core.rev)
    return OpenPin.from_record(out)


def resync(
    pin: OpenPin,
    span: LineSpan,
    lines: Sequence[str],
    nlines: Sequence[str],
    mtime: float,
    path: str,
    prev: Previous | None = None,
    weigh: Callable[[str], TokenWeights] = no_weights,
    earlier: EarlierCount | None = None,
    *,
    renamed: bool = False,
    stood: Previous | None = None,
) -> OpenPin | None:
    """Open line pin `pin`, placed at span (its core.place), re-matched against its file as read now - the file at
    path (where the pin's file is found today, ADR-0006), its lines, their normalised form nlines and its mtime.
    Returns the pin re-matched (its record keeps the stored field order, new fields last) or None when nothing
    changes. A synced_at that is missing or null counts as 0 (never synced).

    - A legacy pin saved without an anchor gets one from its current lines, once (skipping the comment lines of that
      file's kind, limn.pins.location.line_anchors.comment_marker) - never from a file the record does not name (path differs
      from the stored file: it may be a guess).
    - A pin that selected only blank lines (empty anchor) has nothing to follow.
    - When the file still has the time synced_at the pin is left alone - unless path is another file than the stored
      one (a moved checkout: synced_at was measured on the old file) and the anchor no longer holds at lo, or the pin
      was numbered by an earlier release's count of the file's lines (earlier, the same file by that count): then it
      gets today's numbers of the same text (_recounted).
    - Otherwise prev - the file's lines as the pin was last matched on them, when the caller kept them, diffed
      against lines (Previous) - is followed if the pin is not lost, the record is not moved and its anchor stands in
      prev at lo..hi: to the pin's own suggested edit when that was put in as it was suggested (_applied), else by the
      diff (follow_by_diff). The anchor is then taken again from the lines it follows to. A lost pin is
      back where the diff from stood - the version it stood on last, when that is known - finds its text unchanged
      (_returned). Without such a copy, or when a lost pin's text is not back, the anchor is looked up (find_anchor), with the words of the pin's quote weighed by weigh only for a pin placed by a pick (via): an edit
      of lo/hi drops via and keeps a quote of the old place. An anchor not found is looked up once more by the count of
      an earlier release (earlier), whose lines may be pieces of today's. The anchor is taken again there only on an
      exact match (Found.exact). Moved lines or a lost anchor bump rev; a re-match on a moved record writes path into
      `file`, so lines, synced_at and file describe one file again. `file_rel` is never added here.

    renamed says that path is the file the pin's file became (sync_all): prev is then the text the old file had, it is
    followed although the paths differ, the new file name alone bumps rev, and `name` becomes the new file's. A pin that lost
    its file (lose_file) and has it again is matched like one that was never lost: its lines were right in the text the
    file had."""
    moved = path != span.file  # measured on another file than the stored one (ADR-0006)
    anchor = pin.core.anchor
    back = bool(pin.core.stale) and pin.core.synced_at is None  # marked by lose_file, and the file is there again
    if anchor is None:  # backfill a legacy pin saved without an anchor, once
        if moved:
            return None  # never from a file the record does not name (it may be a guess)
        out = dict(_found_again(pin) if back else pin.record)
        out["anchor"] = anchor_of(lines, span.lo, span.hi, comment_marker(span.file))
        out["synced_at"] = mtime
        return OpenPin.from_record(out)
    if not anchor:  # a pin that selected only blank lines has no anchor to follow
        return OpenPin.from_record({**_found_again(pin), "synced_at": mtime}) if back and not moved else None
    synced_at = pin.core.synced_at if pin.core.synced_at is not None else 0
    same = synced_at >= mtime and anchor_holds(anchor, span.lo, nlines) if moved else synced_at == mtime
    if same and not renamed:
        return None if earlier is None else _recounted(pin, span, anchor, lines, nlines, path, earlier)
    out = dict(pin.record)
    stale = bool(pin.core.stale) and not back
    copy = prev if (renamed or not moved) and not stale and prev is not None else None
    if copy is not None and not anchor_stands(anchor, span.lo, span.hi, copy.lines):
        copy = None
    returned = None
    if stale and not moved and stood is not None and anchor_stands(anchor, span.lo, span.hi, stood.lines):
        returned = _returned(stood, span, nlines)
    suggested = suggestion_of(pin.record.get("suggest"))
    applied = None if suggested is None or copy is None else _applied(suggested.text, nlines, span, copy)
    if returned is not None:
        found = returned
    elif applied is not None:
        found = Found(applied[0], applied[1], True)
    elif copy is not None:
        carried = follow_by_diff(copy.lines, lines, span.lo, span.hi, copy.diff, paragraphs=holds_paragraphs(path))
        found = None if carried is None else Found(carried[0], carried[1], True)
    else:
        quote = _text(pin.record.get("quote"))
        words = weigh(quote) if quote and pin.core.via else ()
        found = find_anchor(anchor, span.lo, span.hi, nlines, lines, words, stale)
        if found is None and earlier is not None and earlier.lines:
            then = find_anchor(anchor, span.lo, span.hi, earlier.nlines, earlier.lines, words, stale)
            found = None if then is None else Found(*earlier.today(then.lo, then.hi), then.exact)
    if found is None:
        out["stale"], out["sync"] = True, "lost"
        after = (span.lo, span.hi, True)
    else:
        out["sync"] = "ok" if (found.lo, found.hi) == (span.lo, span.hi) else "moved %+d" % (found.lo - span.lo)
        out["lo"], out["hi"] = found.lo, found.hi
        out.pop("stale", None)
        if found.exact:
            out["anchor"] = anchor_of(lines, found.lo, found.hi, comment_marker(path)) or anchor
        after = (found.lo, found.hi, False)
    if renamed or after != (span.lo, span.hi, bool(pin.core.stale)):
        out["rev"] = rev_after(pin.core.rev)
    if moved:
        out["file"] = path  # the new numbers describe this file
    if renamed:
        out["name"] = path.rpartition("/")[2]  # what a card shows
    out["synced_at"] = mtime
    return OpenPin.from_record(out)


def _returned(stood: Previous, span: LineSpan, nlines: Sequence[str]) -> Found | None:
    """Where the text of a lost pin is again in the file as read now (nlines, norm()-ed), None when it is not. stood is
    the version the pin stood on last, at span.

    The diff from that version tells which lines are the pin's among lines like them, as it would have had the text
    never gone. The pin has been lost since, so nothing but its whole text as it was brings it back: a block that begins
    and ends alike may have come in its place. The files are not compared while the text stands at fewer places than it
    did: it is not back."""
    was = [norm(line) for line in stood.lines[span.lo - 1 : span.hi]]
    if not stood.as_often(was):
        return None
    place = follow_by_diff(stood.lines, nlines, span.lo, span.hi, stood.diff)
    return Found(*place, True) if place is not None and list(nlines[place[0] - 1 : place[1]]) == was else None


def lose_file(pin: OpenPin) -> OpenPin | None:
    """pin, whose file is gone and was not found anywhere else, marked as lost where it was: stale and sync "lost", like a
    pin whose text is gone from its file, with rev bumped. synced_at goes, since the pin is matched on no file: that is
    how resync knows the pin when the file is back, and why it then takes the lines at their word. None for a pin that is
    lost already. Pure."""
    if pin.core.stale:
        return None
    out = dict(pin.record)
    out.pop("synced_at", None)
    out["stale"], out["sync"] = True, "lost"
    out["rev"] = rev_after(pin.core.rev)
    return OpenPin.from_record(out)


def _found_again(pin: OpenPin) -> Record:
    """The record of a pin lose_file marked, without the mark and with rev bumped: its file is back."""
    out = dict(pin.record)
    out.pop("stale", None)
    out.pop("sync", None)
    out["rev"] = rev_after(pin.core.rev)
    return out
