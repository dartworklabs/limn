"""Two versions of a file line by line: which old line is which new one (LineDiff), the version a pin was last matched
on (Previous) and what of it is read once for all pins. No files, clock or processes."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from functools import cached_property
from itertools import accumulate
from typing import final, overload

from limn.pins.location.likeness import Likeness, starts_comment
from limn.pins.location.rows_rules import SameRows, same_rows
from limn.pins.location.synctex_lines import STRETCH_CELLS, pair_stretches, paired_lines
from limn.pins.location.tex_lines import norm
from limn.pins.location.words_rules import SURE_CELLS, LineText, SureStretch
from limn.platform.hangul_spacing import spaced_as
from limn.platform.text import SourceLine

# The most line comparisons settling two copies makes for one pin; past it the pin is lost.
SETTLE_CELLS = 250_000
# The most steps telling whose rewording a line is (Rewordings) takes for one pin, each a run of pieces looked up on one
# line: a tenth or two of a second. Past it the pin is lost.
REWORDING_STEPS = 2_000_000
# The most reading a diff's stretches as words may cost for all its pins (_Stretches), in pairs of equal words looked at:
# about a second.
STRETCHES_CELLS = 5_000_000
# What reading a line as words costs, and each of its characters.
LINE_COST = 100
CHARACTER_COST = 2


@final
class Passage:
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
    """A file's previous lines (prev) diffed to its lines now (now, with a corrected Korean spacing undone: line_diff): each
    previous line's 0-based pair in now, or None (line_pairs), and which lines occur once - among the previous lines (once)
    and among those of now (alone)."""

    prev: Sequence[str]
    now: Sequence[str]
    pairs: Sequence[int | None]
    once: Sequence[bool]
    alone: Sequence[bool]

    @cached_property
    def before(self) -> Passage:
        """The previous lines, norm()-ed."""
        return Passage([norm(line) for line in self.prev])

    @cached_property
    def after(self) -> Passage:
        """The lines now, norm()-ed."""
        return Passage([norm(line) for line in self.now])

    @cached_property
    def replaced(self) -> Set[int]:
        """The previous lines without a pair (0-based): what the save replaced or deleted."""
        return {i for i, pair in enumerate(self.pairs) if pair is None}

    @cached_property
    def likeness(self) -> "Likeness":
        """How near the lines that came are to those replaced, read once for all the pins that follow by this diff."""
        taken = set(self.pairs)
        return Likeness(self.prev, self.replaced, {j: line for j, line in enumerate(self.now) if j not in taken})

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
        between them, when no line that came without a name is nearer to such a line than to any other (Likeness): it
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
        nearest to (Likeness) and shares half its words with; and the same the other way. None when telling so takes too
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
            before[i] = before[i] or (before[i - 1] and are_neighbours(pairs, i - 1, i))
        for i in range(size - 2, -1, -1):
            behind[i] = behind[i] or (behind[i + 1] and are_neighbours(pairs, i, i + 1))
        return before, behind


def line_diff(prev: Sequence[str], now: Sequence[str]) -> LineDiff:
    """The line diff a pin follows from prev to now (LineDiff). The lines that changed are read with their Korean spaces where
    prev has them (spaced_as), and paired once more when that changes one."""
    pairs = line_pairs(prev, now)
    gone = {i for i, pair in enumerate(pairs) if pair is None}
    read = spaced_as(prev, now, gone, set(range(len(now))) - set(pairs)) if gone else now
    if read is not now:
        pairs = line_pairs(prev, read)
    return LineDiff(prev, read, pairs, _once(prev), _once(read))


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
        the copy. False when either is too much to count (Passage.times)."""
        before, after = self._before.times(block), self._after.times(block)
        return before is not None and after is not None and after >= max(1, before)

    @cached_property
    def _before(self) -> Passage:
        """The copy's norm()-ed lines."""
        return Passage([norm(line) for line in self.lines])

    @cached_property
    def _after(self) -> Passage:
        """The same of the file as read now."""
        return Passage([norm(line) for line in self._now])

    @cached_property
    def passage(self) -> str:
        """The copy's norm()-ed lines joined with one space each, as reflowed reads them."""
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
        if place is None or any(map(starts_comment, self._diff.prev[first : last + 1])):
            return place
        if not all(starts_comment(line) for line in now[place[0] : place[1] + 1] if line.strip()):
            return place
        beside = (j for j in (place[0] - 1, place[1] + 1) if 0 <= j < len(now) and j not in self._diff.origin)
        rewritten = any(now[j].strip() and not starts_comment(now[j]) for j in beside)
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
            now = ["" if starts_comment(line) else line for line in now] if uncommented else now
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


def line_counts(lines: Sequence[str]) -> dict[str, int]:
    """How often each line occurs (norm()-ed, blank lines left out)."""
    counts: dict[str, int] = {}
    for line in lines:
        text = norm(line)
        if text:
            counts[text] = counts.get(text, 0) + 1
    return counts


def _once(lines: Sequence[str]) -> list[bool]:
    """For each line, whether its text (norm()-ed, not blank) occurs on no other line."""
    texts = [norm(t) for t in lines]
    counts: dict[str, int] = {}
    for t in texts:
        counts[t] = counts.get(t, 0) + 1
    return [bool(t) and counts[t] == 1 for t in texts]


def are_neighbours(pairs: Sequence[int | None], a: int, b: int) -> bool:
    """Whether lines a and b = a + 1 of prev are both paired, with lines next to each other in now."""
    pa, pb = pairs[a], pairs[b]
    return pa is not None and pb is not None and pb == pa + 1
