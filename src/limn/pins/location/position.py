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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from typing import Any, Literal, TypeAlias, final

from limn.pins.location.mapping import (
    TOKEN_RE,
    TokenWeights,
    anchor_holds,
    anchor_of,
    anchor_offset,
    anchor_stands,
    comment_marker,
    norm,
    pair_stretches,
    paired_lines,
    partial_key,
    score_range,
    strip_comment,
)
from limn.pins.model import LineSpan, OpenPin, Pin
from limn.pins.thread import rev_after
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
        for i, (a, sa) in enumerate(group):
            for b, sb in group[i + 1 :]:
                if (sa.lo, sa.hi) == (sb.lo, sb.hi):
                    rel_a: RangeRel = "contains" if a < b else "inside"
                else:
                    relation = range_rel(sa.lo, sa.hi, sb.lo, sb.hi)
                    if relation is None:
                        continue
                    rel_a = relation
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
# A full rewrap must carry at least two distinct words: a single label or command is too weak.
REFLOW_MIN_WORDS = 2
# How far outside a range a run of paired lines may reach for a line that occurs once.
RUN_REACH = 2
# The most line comparisons settling two copies makes for one pin, and the most telling whose rewording a line is
# (_Rewordings) makes; past either the pin is lost.
SETTLE_CELLS = 250_000

_OPTION_RE = re.compile(r"\[[^\]]*\]")
_COMMAND_RE = re.compile(r"\\[A-Za-z@]+")
# What two versions of a line are compared by (_Rewordings): its numbers, and its words without digits, short ones too.
_PIECE_RE = re.compile(r"\d+(?:\.\d+)?|[^\W\d]+")


@dataclass(frozen=True)
class LineDiff:
    """A file's previous lines diffed to its lines now: each previous line's 0-based pair in now, or None
    (line_pairs), and which lines occur once - among the previous lines (once) and among those of now (alone)."""

    pairs: Sequence[int | None]
    once: Sequence[bool]
    alone: Sequence[bool]

    @cached_property
    def replaced(self) -> tuple[Sequence[int], Sequence[int]]:
        """The lines without a pair, of prev and of now: what was replaced, and by what."""
        taken = {pair for pair in self.pairs if pair is not None}
        old = [i for i, pair in enumerate(self.pairs) if pair is None]
        return old, [j for j in range(len(self.alone)) if j not in taken]

    @cached_property
    def pieces(self) -> dict[str, "_Pieces"]:
        """The pieces of the lines read so far, by text: the pins of a file share them."""
        return {}

    @cached_property
    def holders(self) -> dict[str, list[int]]:
        """The previous lines that hold each word, filled when a pin first asks (_Rewordings) and shared like pieces."""
        return {}

    def kept(self, i: int) -> bool:
        """Whether previous line i occurs once and is paired with a line that occurs once now: a line of the range's own
        that the diff carried. A line that occurs twice now (a block copied beside the range) may be paired with
        the copy."""
        pair = self.pairs[i]
        return self.once[i] and pair is not None and self.alone[pair]


def line_diff(prev: Sequence[str], now: Sequence[str]) -> LineDiff:
    """The line diff a pin follows from prev to now (LineDiff)."""
    return LineDiff(line_pairs(prev, now), _once(prev), _once(now))


def line_pairs(prev: Sequence[str], now: Sequence[str]) -> list[int | None]:
    """For each line of prev the 0-based line of now it is paired with, or None - the pairing pick carries ranges by
    (paired_lines), each unpaired run paired again within itself (pair_stretches)."""
    return pair_stretches(prev, now, paired_lines(prev, now))


@final
class Previous:
    """A file's lines as its pins were last matched on them (the run's copy, limn.pins.location.copies_store) and
    their line diff to now, the file as read now (line_diff). The diff is counted at the first pin that follows by
    it and shared by the others: one re-sync diffs the same two versions for every pin on the file."""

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


def follow_by_diff(
    prev: Sequence[str],
    now: Sequence[str],
    lo: int,
    hi: int,
    diff: LineDiff | None = None,
    *,
    nlines: Sequence[str] | None = None,
) -> tuple[int, int] | None:
    """Where lines lo..hi (1-based, inclusive) of prev - the file as the pin was last matched on it - are in now, or
    None when the line diff cannot vouch for an answer: the pin is lost.

    The diff (line_diff) pairs each line with an equal line, in order. When an edge has no pair, line wrapping alone
    can account for the changed range if its passage is unique in both versions and stays between the same neighbours
    (_reflowed). When no line of the range is paired, its whole text found once among the lines that arrived is a
    moved block if that text holds a line that occurs once in prev. A copy that stood elsewhere before is paired
    with its own old self and is not taken. Otherwise the range's first and
    last lines go to their pairs; an unpaired one goes to the first (or last) line of the range still there when its
    stretch was deleted, and, when the stretch was replaced, to the line as far from the range's paired lines as it was
    - lines that arrived beyond the range's edge stay outside it - unless the line as far from the stretch's other end
    keeps most of its words, or the line it would go to is a line outside the range reworded, not one of the range's
    (_Rewordings.of_another): lost (_edge_in_doubt). When the answer holds two copies of the range's lines, the range
    goes where its lines stand whole, or is lost (_settled). The answer counts only when it holds something of the
    range's own (LineDiff.kept: a line that occurs once, paired with a line that occurs once now): (1) the pair of such
    a line, (2) a line of mostly the same words that replaced a line occurring once and is no line outside the range
    reworded, or (3) the diff's own answer, every line of the range paired and each one's run of paired neighbours,
    reaching at most RUN_REACH lines past the range, holding such a line. A figure replaced in place pairs only its
    structure lines, which every figure holds, and is lost. The caller can share line_diff(prev, now) and now's
    normalised lines across a file's pins."""
    if not 1 <= lo <= hi <= len(prev):
        return None
    diff = line_diff(prev, now) if diff is None else diff
    if diff.pairs[lo - 1] is None or diff.pairs[hi - 1] is None:
        block = [norm(line) for line in prev[lo - 1 : hi]]
        fresh = [norm(line) for line in now] if nlines is None else nlines
        reflow = _reflowed(block, fresh)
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
            before = " ".join(norm(line) for line in prev)
            text = " ".join(block)
            original = before.find(text)
            return reflow if before.find(text, original + 1) < 0 else None
        arrived = _arrived(block, fresh, diff, lo - 1, hi - 1)
        if arrived is not None:
            return arrived
    return _carried(prev, now, diff, lo - 1, hi - 1)


def _reflowed(block: list[str], nlines: Sequence[str]) -> tuple[int, int] | Literal["ambiguous"] | None:
    """The 1-based complete lines now holding the same passage with different line breaks. Both inputs are
    normalised line by line. Joining with one space preserves blank lines as paragraph barriers. A duplicate,
    including an overlapping copy, must not fall through to a weaker partial match. Substrings of larger lines
    cannot replace a whole range."""
    if not block or any(not line for line in block):
        return None
    text = " ".join(block)
    current = " ".join(nlines)
    start = current.find(text)
    if start < 0 or len(_words(text)) < REFLOW_MIN_WORDS:
        return None
    if current.find(text, start + 1) >= 0:
        return "ambiguous"
    stop = start + len(text)
    offset = 0
    lo = 0
    for hi, line in enumerate(nlines, 1):
        if offset == start:
            lo = hi
        offset += len(line)
        if offset >= stop:
            if not lo or offset != stop:
                return None
            candidate = list(nlines[lo - 1 : hi])
            # A new break can turn inline text into a source comment or expose words previously in a comment.
            if candidate == block or any("%" in t or "//" in t or t.startswith("#") for t in block + candidate):
                return None
            return lo, hi
        offset += 1
    return None


def _carried(prev: Sequence[str], now: Sequence[str], diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range prev[first..last] (0-based) is carried to by the diff, when the place holds a line of the
    range's own: what vouches for a place is checked on the place the range goes to, not on the span the diff gave
    before _settled chose between two copies."""
    pairs = diff.pairs
    rewordings = _Rewordings(prev, now, diff, (first, last))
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
        trusted = _runs_anchored(diff, first, last)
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


def _stretch(pairs: Sequence[int | None], i: int, size: int) -> tuple[int, int, int, int]:
    """The unpaired stretch of prev around line i (0-based): its first and last line, and the first and last line of now
    between the pairs on either side (last < first when the stretch was deleted). size is len(now)."""
    a = i
    while a >= 0 and pairs[a] is None:
        a -= 1
    b = i
    while b < len(pairs) and pairs[b] is None:
        b += 1
    left = pairs[a] if a >= 0 else None
    right = pairs[b] if b < len(pairs) else None
    return a + 1, b - 1, 0 if left is None else left + 1, size - 1 if right is None else right - 1


@dataclass(frozen=True)
class _Pieces:
    """What a line is compared by: its words, and its numbers each with its place among them. A number that stands in
    another column of a table is not the same number."""

    words: frozenset[str]
    numbers: frozenset[tuple[int, str]]

    @classmethod
    def of(cls, line: str) -> "_Pieces":
        """The pieces of a line (_PIECE_RE)."""
        found: list[str] = _PIECE_RE.findall(line)
        numbers = [piece for piece in found if piece[0].isdigit()]
        return cls(frozenset(piece for piece in found if not piece[0].isdigit()), frozenset(enumerate(numbers)))

    def alike(self, other: "_Pieces") -> tuple[float, int]:
        """How alike two lines are: the share of the words either holds that both do, then how many numbers both hold.
        Words come first: a table run again has new numbers in every row, and some of them fall on its neighbour's old
        ones, while its rows keep their names."""
        either = len(self.words | other.words)
        return len(self.words & other.words) / either if either else 1.0, len(self.numbers & other.numbers)


@final
class _Rewordings:
    """Whose rewording a new line of a replaced stretch is: a line of the pin's range, or one of the lines outside it
    that were replaced in the same save. A table row, a list item or a sentence of one kind keeps half the words of the
    row next to it, so being like the pin's old line is not enough to be it: when a row is deleted and the next one
    edited, or two rows change places and both are edited, the new line is more like its own old self. The answers of
    one pin share one bound of SETTLE_CELLS comparisons, and once it is spent every line is another's, at no cost: the
    search runs under the pin lock."""

    def __init__(self, prev: Sequence[str], now: Sequence[str], diff: LineDiff, own: tuple[int, int]) -> None:
        """The two versions, their diff, and the pin's range own (0-based first and last line of prev)."""
        self.own = own
        self._prev, self._now, self._diff = prev, now, diff
        self._left = SETTLE_CELLS
        self._around: list[tuple[int, int, int, int]] = []
        self._names: dict[tuple[str, int], bool] = {}

    def stretch(self, i: int) -> tuple[int, int, int, int]:
        """_stretch around line i of prev. The two asked for last are remembered, one around the range and one around
        the lines compared with it: walking a long one again for each of its lines would take longer than the
        comparisons that are bounded."""
        around = next((known for known in self._around if known[0] <= i <= known[1]), None)
        if around is None:
            around = _stretch(self._diff.pairs, i, len(self._now))
        self._around = [around, *(known for known in self._around if known != around)][:2]
        return around

    @cached_property
    def _lines(self) -> tuple[Sequence[int], Sequence[int]]:
        """The replaced lines of prev: those of the range, and those outside it."""
        first, last = self.own
        old = self._diff.replaced[0]
        return [k for k in old if first <= k <= last], [k for k in old if not first <= k <= last]

    def of_another(self, i: int, j: int) -> bool:
        """Whether line j of now, in the stretch that replaced line i of the range, is a line outside the range
        reworded, or cannot be told from one. That line was replaced in the same save, keeps SIMILAR_WORDS of j or
        more, and is nearer to j than any line of the range is (_nearer). Not so when j still holds a name of the
        range's (_named). True as well once the comparisons run out."""
        mine, others = self._lines
        if self._left <= 0 or not self._now[j].strip():
            return self._left <= 0
        own = max((self._alike(k, j) for k in mine), default=(0.0, 0))
        for k in others:
            alike = self._alike(k, j)
            if self._left <= 0:
                return True
            if alike[0] < SIMILAR_WORDS or not self._nearer(k, alike, i, own, j):
                continue
            if not any(self._named(n, k, j) for n in mine):
                return True
        return self._left <= 0

    def _nearer(self, k: int, alike: tuple[float, int], i: int, own: tuple[float, int], j: int) -> bool:
        """Whether line k outside the range, alike to line j of now, is nearer to it than the range's own line, alike
        to it by own. In a stretch that lost or gained lines k is when it is as alike, since nothing there tells which
        line went. One that kept its length, or that k is not in, leaves j to the range unless something shows that k
        moved there: j holds two numbers of k, most of k's, and none of the range's; or it is more like k by words,
        and holds a name of k (_named) or stands where the two changed places (_changed_places)."""
        start, end, first_now, last_now = self.stretch(i)
        if start <= k <= end and end - start != last_now - first_now:
            return alike >= own
        if alike[0] < own[0]:
            return False
        if own[1] == 0 and alike[1] >= 2 and 2 * alike[1] > len(self._pieces(self._prev[k]).numbers):
            return True
        return alike[0] > own[0] and (self._named(k, i, j) or self._changed_places(i, k, j))

    def _changed_places(self, i: int, k: int, j: int) -> bool:
        """Whether line i of the range stands where line k outside it did, as k would at line j of now: the line in
        k's place is more like i than like k, and one of the two new lines still says every word of its row. Rows
        named by two words that other rows say too ("Seoul school", "Busan hotel") have no name to be told by."""
        place = self._place(k)
        if place is None or place == j or self._alike(i, place)[0] <= self._alike(k, place)[0]:
            return False
        return self._words(self._prev[k]) <= self._words(self._now[j]) or self._words(self._prev[i]) <= self._words(
            self._now[place]
        )

    def _place(self, k: int) -> int | None:
        """The new line that stands where line k outside the range did, or None when its stretch was deleted."""
        start, _, first_now, last_now = self.stretch(k)
        place = min(last_now, first_now + (k - start))
        return place if place >= first_now else None

    def _named(self, i: int, k: int, j: int) -> bool:
        """Whether line j of now holds a name of line i of prev that line k has not (_names_line): a row keeps its name
        when its other words are changed to its neighbour's, and a line joined with the next one keeps words of its
        own."""
        self._left -= 1
        words = (self._words(self._prev[i]) - self._words(self._prev[k])) & self._words(self._now[j])
        return any(self._names_line(word, i) for word in words)

    def _names_line(self, word: str, i: int) -> bool:
        """Whether a word of line i names it - or its range, for a line of the range: no other line like line i
        (SIMILAR_WORDS) holds the word. "steel" does not tell one row of a table from another that says it too, and
        "Seoul" does, whatever the paragraphs around the table say of it."""
        known = self._names.get((word, i))
        if known is None:
            first, last = self.own if self.own[0] <= i <= self.own[1] else (i, i)
            known = not any(
                self._alike(i, m, among=self._prev)[0] >= SIMILAR_WORDS or self._left <= 0
                for m in self._holders(word)
                if not first <= m <= last
            )
            self._names[word, i] = known
        return known

    def _alike(self, k: int, j: int, among: Sequence[str] | None = None) -> tuple[float, int]:
        """How alike line k of prev and line j of now, or of among, are (_Pieces.alike), counted against the bound."""
        self._left -= 1
        return self._pieces(self._prev[k]).alike(self._pieces((self._now if among is None else among)[j]))

    def _holders(self, word: str) -> Sequence[int]:
        """The lines of prev that hold a word."""
        holders = self._diff.holders
        if not holders:
            for m, line in enumerate(self._prev):
                for piece in self._words(line):
                    holders.setdefault(piece, []).append(m)
        return holders[word]

    def _words(self, line: str) -> frozenset[str]:
        """The words of a line (_Pieces.words)."""
        return self._pieces(line).words

    def _pieces(self, line: str) -> _Pieces:
        """The pieces of a line, read once for all the pins that share the diff."""
        pieces = self._diff.pieces.get(line)
        if pieces is None:
            pieces = self._diff.pieces[line] = _Pieces.of(line)
        return pieces


def _start(prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], rewordings: _Rewordings) -> int | None:
    """The line of now (0-based) the range's first line i goes to: its pair, the first line of the range still there
    when its stretch was deleted, or the line of the stretch that replaced it as far from the stretch's end - from the
    range's paired lines after it - as i was: lines that arrived above the range stay outside it. None when the line
    as far from the stretch's start keeps most of i's words, or the line i goes to is a neighbour's (_edge_in_doubt)."""
    i, last = rewordings.own
    pair = pairs[i]
    if pair is not None:
        return pair
    start, end, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return next((p for p in pairs[i : last + 1] if p is not None), None)
    usual = max(first_now, last_now - (end - i))
    return None if _edge_in_doubt(prev, now, i, usual, min(last_now, first_now + (i - start)), rewordings) else usual


def _end(prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], rewordings: _Rewordings) -> int | None:
    """The line of now (0-based) the range's last line i goes to, as _start does from the other end: as far from the
    stretch's start as i was, or None when the line as far from its end may be i reworded, or the line i goes to is a
    neighbour's (_edge_in_doubt)."""
    first, i = rewordings.own
    pair = pairs[i]
    if pair is not None:
        return pair
    start, end, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return next((p for p in reversed(pairs[first : i + 1]) if p is not None), None)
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
    or as far from its end - and not a line outside the range reworded (_Rewordings.of_another). A line left outside
    the answer vouches for nothing in it - two sentences that differ in their subject keep half their words, and words
    cannot tell a rewording from its neighbour."""
    if pairs[i] is not None:
        return False
    first, last, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return False
    near = {min(last_now, first_now + (i - first)), max(first_now, last_now - (last - i))}
    return any(
        answer[0] <= j <= answer[1] and _similar(prev[i], now[j]) and not rewordings.of_another(i, j) for j in near
    )


def _words(line: str) -> set[str]:
    """The words of a line (TOKEN_RE) outside command names and [...] options."""
    return set(TOKEN_RE.findall(_COMMAND_RE.sub(" ", _OPTION_RE.sub(" ", line))))


def _similar(old: str, new: str) -> bool:
    """Whether new keeps mostly old's words: at least SIMILAR_WORDS of the words either holds are in both, for an old
    line of SIMILAR_MIN_WORDS words or more. By words, not characters: two image paths that differ in a name and a
    number are alike character by character, and a figure replaced in place would be followed."""
    a, b = _words(old), _words(new)
    return len(a) >= SIMILAR_MIN_WORDS and len(a & b) / len(a | b) >= SIMILAR_WORDS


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


def _arrived(old: Sequence[str], fresh: Sequence[str], diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """Where old (the normalised lines at first..last, 0-based) went when no line of it is paired: its whole text
    found once among the lines of fresh (now, normalised) no pair points at - a moved block - as a 1-based range.
    The text must hold a line that occurs once in prev: a line every figure holds (\\centering) found unpaired
    elsewhere is another block's. The block is looked for only where that line now stands, and not at all (None)
    when checking those places would take over SETTLE_CELLS
    comparisons: the search runs under the pin lock."""
    pairs = diff.pairs
    if any(pairs[i] is not None for i in range(first, last + 1)) or not any(diff.once[first : last + 1]):
        return None
    key = next(i for i in range(first, last + 1) if diff.once[i]) - first
    taken = {p for p in pairs if p is not None}
    n = len(old)
    starts = [j - key for j, t in enumerate(fresh) if t == old[key] and key <= j <= len(fresh) - n + key]
    if len(starts) * n > SETTLE_CELLS:
        return None
    hits = [s for s in starts if all(j not in taken and fresh[j] == old[j - s] for j in range(s, s + n))]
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
        reflow = _reflowed([head] if reach == 0 else [head, tail], nlines)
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
    """An anchor line's matching on one line, as anchor_holds and anchor_stands match (mapping._line_is): equal, or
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


def resync(
    pin: OpenPin,
    span: LineSpan,
    lines: Sequence[str],
    nlines: Sequence[str],
    mtime: float,
    path: str,
    prev: Previous | None = None,
    weigh: Callable[[str], TokenWeights] = no_weights,
) -> OpenPin | None:
    """Open line pin `pin`, placed at span (its core.place), re-matched against its file as read now - the file at
    path (where the pin's file is found today, ADR-0006), its lines, their normalised form nlines and its mtime.
    Returns the pin re-matched (its record keeps the stored field order, new fields last) or None when nothing
    changes. A synced_at that is missing or null counts as 0 (never synced).

    - A legacy pin saved without an anchor gets one from its current lines, once (skipping the comment lines of that
      file's kind, limn.pins.location.mapping.comment_marker) - never from a file the record does not name (path differs
      from the stored file: it may be a guess).
    - A pin that selected only blank lines (empty anchor) has nothing to follow.
    - When the file is not newer than synced_at the pin is left alone - unless path is another file than the stored
      one (a moved checkout: synced_at was measured on the old file) and the anchor no longer holds at lo.
    - Otherwise prev - the file's lines as the pin was last matched on them, when the caller kept them, diffed
      against lines (Previous) - is followed (follow_by_diff) if the pin is not lost, the record is not moved and its
      anchor stands in prev at lo..hi; the anchor is then taken again from the lines it follows to. Without such a
      copy the anchor is looked up
      (find_anchor), with the words of the pin's quote weighed by weigh only for a pin placed by a pick (via): an edit
      of lo/hi drops via and keeps a quote of the old place. The anchor is taken again there only on an exact
      match (Found.exact). Moved lines or a lost anchor bump rev; a re-match on a moved record writes path into
      `file`, so lines, synced_at and file describe one file again. `file_rel` is never added here."""
    moved = path != span.file  # measured on another file than the stored one (ADR-0006)
    anchor = pin.core.anchor
    if anchor is None:  # backfill a legacy pin saved without an anchor, once
        if moved:
            return None  # never from a file the record does not name (it may be a guess)
        out = dict(pin.record)
        out["anchor"] = anchor_of(lines, span.lo, span.hi, comment_marker(span.file))
        out["synced_at"] = mtime
        return OpenPin.from_record(out)
    if not anchor:  # a pin that selected only blank lines has no anchor to follow
        return None
    synced_at = pin.core.synced_at if pin.core.synced_at is not None else 0
    if synced_at >= mtime and (not moved or anchor_holds(anchor, span.lo, nlines)):
        return None
    out = dict(pin.record)
    stale = bool(pin.core.stale)
    if prev is not None and not moved and not stale and anchor_stands(anchor, span.lo, span.hi, prev.lines):
        carried = follow_by_diff(prev.lines, lines, span.lo, span.hi, prev.diff, nlines=nlines)
        found = None if carried is None else Found(carried[0], carried[1], True)
    else:
        quote = _text(pin.record.get("quote"))
        words = weigh(quote) if quote and pin.core.via else ()
        found = find_anchor(anchor, span.lo, span.hi, nlines, lines, words, stale)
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
    if after != (span.lo, span.hi, stale):
        out["rev"] = rev_after(pin.core.rev)
    if moved:
        out["file"] = path  # the new numbers describe this file
    out["synced_at"] = mtime
    return OpenPin.from_record(out)
