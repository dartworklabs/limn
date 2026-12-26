"""Which line a line became in a save that drew the values of a table anew (docs/adr/0127-a-row-is-told-by-its-name.md).

Of a results table that is computed again every number is another one. A row then shares no more than its name with what
it was, too little for a rule that asks how much of a line was kept - and all that is needed when nothing else in that
table has the name. So lines are compared here by what a new computation leaves alone: a row by its first cells, any
other line by all it says but its values (limn.pins.location.cells_rules).

Only lines of one place are compared: the lines of one table or paragraph, told by a line in it that is certainly the same
in both versions, or else the lines between two such lines. What names two lines there names none.

Pure: lines in, line numbers out.
"""

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import cached_property
from itertools import islice
from typing import final

from limn.pins.location.cells_rules import (
    Frame,
    FrameText,
    ValueText,
    cells_of,
    ends_row,
    frame_of,
    goes_on,
    has_value,
    is_next,
    is_number,
    is_worded,
    label_of,
    says_something,
    stops_row,
)
from limn.pins.location.words_rules import LineText
from limn.platform.text import SourceLine

# The most characters both versions may have to be read here. A table of 30,000 rows that are all new takes about two
# seconds, an ordinary save of a file as long a tenth of that.
READ_LIMIT = 2_000_000
# Numbers that stand where a name does are one only when at least so many of them stayed (_said).
NUMBERED = 3
ROW_LINES = 12  # the most lines one row is written on
# The most columns that are searched for the one a column went to, and the most names compared for one that was reworded.
MOVED_COLUMNS = 48
REWORDED_NAMES = 400
ALIKE = 0.8  # how much of two names is the same when one is the other reworded

_TABLE_RE = re.compile(
    r"\\(begin|end)\{(?:tabular[xy*]?|tabulary|longtable|tabu|xltabular|supertabular|tblr|array)\*?\}"
)


@dataclass(frozen=True, slots=True)
class SameRows:
    """What names tell of the lines that changed: the line now that each became (lines); the rows that left their table
    in a save that brought no row it cannot name (gone); where the words a row starts with are now when too few rows kept
    theirs to be sure those are names (perhaps), which is enough to doubt another answer; and the rows whose name is at no
    line now while others kept theirs, each with the lines that have something else that only it had (renamed): it left, or
    has another name on one of those."""

    lines: Mapping[SourceLine, SourceLine]
    gone: Set[SourceLine]
    perhaps: Mapping[SourceLine, SourceLine]
    renamed: Mapping[SourceLine, Set[SourceLine]]


def same_rows(old: Sequence[LineText], new: Sequence[LineText], sure: Mapping[SourceLine, SourceLine]) -> SameRows:
    """For lines of old that changed, the line of new each became, as far as a name tells: by the lines of the same table
    or paragraph, or else by those between the same two sure lines. sure holds the pairs of lines that are certainly the
    same in both versions, in order; none of them is in the answer. It says nothing when there is too much to read."""
    came = frozenset(sure.values())
    if len(sure) == len(old) or len(came) == len(new) or sum(map(len, old)) + sum(map(len, new)) > READ_LIMIT:
        return SameRows({}, frozenset(), {}, {})
    before, after = _Version(old, frozenset(sure)), _Version(new, came)
    found: dict[SourceLine, SourceLine] = {}
    gone: set[SourceLine] = set()
    perhaps: dict[SourceLine, SourceLine] = {}
    renamed: dict[SourceLine, Set[SourceLine]] = {}
    taken = set(came)
    heard: set[SourceLine] = set(sure)
    placed: set[SourceLine] = set(sure)
    for places in (_blocks(before, after, sure), _stretches(before, after, sure)):
        settled = frozenset(heard)  # half a name can look like a whole one between two lines, not in all of a table
        for place in places:
            for told in _told(place, sure):
                if told.line in settled and not (_is_whole(told) and told.line not in placed):
                    continue
                heard.add(told.line)
                match told:
                    case _Doubted(line, is_there):
                        if is_there:
                            placed.add(line)
                    case _Renamed(line, alike):
                        renamed.setdefault(line, alike)
                    case _Left(line):
                        gone.add(line)
                    case _Perhaps(line, now):
                        placed.add(line)
                        perhaps.setdefault(line, now)
                    case _Became(line, now):
                        placed.add(line)
                        if line not in found and now not in taken:
                            found[line] = now
                            taken.add(now)
    return SameRows(found, gone - found.keys(), perhaps, {i: at for i, at in renamed.items() if i not in found})


@dataclass(frozen=True, slots=True)
class _Became:
    """A line that changed is this line now. is_whole: every word of the row came along, and more than its name."""

    line: SourceLine
    now: SourceLine
    is_whole: bool


@dataclass(frozen=True, slots=True)
class _Perhaps:
    """A row that changed starts with words that are at this line now, and those may be a name or not."""

    line: SourceLine
    now: SourceLine


@dataclass(frozen=True, slots=True)
class _Left:
    """A row that changed is in its table no more."""

    line: SourceLine


@dataclass(frozen=True, slots=True)
class _Renamed:
    """The name of a row that changed is at no line now: the row left, or is one of the lines alike under another name."""

    line: SourceLine
    alike: Set[SourceLine]


@dataclass(frozen=True, slots=True)
class _Doubted:
    """The cells of a row that changed speak of it and give no answer: they disagree, or say it is gone and may be no
    names. is_there: none of them says that."""

    line: SourceLine
    is_there: bool


_AnyTold = _Became | _Perhaps | _Left | _Renamed | _Doubted
_Told = Iterator[_AnyTold]


def _is_whole(told: _AnyTold) -> bool:
    """Whether what is told of a row is that all of it is somewhere, so that it is itself, in whatever table."""
    match told:
        case _Became(is_whole=is_whole):
            return is_whole
        case _Perhaps() | _Left() | _Renamed() | _Doubted():
            return False


@dataclass(frozen=True, slots=True)
class _Row:
    """One row of a table: the run it is in, the lines it is written on, its cells as they are written, and their frames.
    The first cell is that of the row above when it is empty (is_under)."""

    run: int
    lines: tuple[SourceLine, ...]
    texts: tuple[LineText, ...]
    cells: tuple[Frame, ...]
    is_under: bool


@final
class _Version:
    """The lines of one version, those that stayed, and its runs: the tables, and between them the lines without a blank
    one. The rows of a run are read when they are asked for."""

    def __init__(self, lines: Sequence[LineText], stayed: Set[SourceLine]) -> None:
        self.lines, self.stayed = lines, stayed
        self.of_line, self.runs = _runs(lines)
        self._rows: dict[int, Sequence[_Row]] = {}
        self._names: dict[int, range] = {}
        self._frames: dict[LineText, Frame] = {}

    def rows(self, run: int) -> Sequence[_Row]:
        """The rows of a run, in order. A name that is written once for several rows is the name of each."""
        if run not in self._rows:
            self._rows[run] = list(self._read(run))
        return self._rows[run]

    def names(self, run: int) -> range:
        """The cells that tell the rows of a run apart, as far as the first ones do: one, two or three behind a count."""
        if run not in self._names:
            rows = self.rows(run)
            first = next((c for c, column in enumerate(_columns(rows)) if not _is_count(column)), 0)
            tried = (range(first, first + size) for size in (1, 2, 3))
            self._names[run] = next((cells for cells in tried if _joint(rows, cells).is_parted), range(0))
        return self._names[run]

    def _read(self, run: int) -> Iterator[_Row]:
        above = LineText(""), _EMPTY
        for lines, text in _written_rows([(n, self.lines[n]) for n in self.runs[run]]):
            if cells := cells_of(text):
                texts = list(cells)
                framed = [self._frames.get(cell) or self._frames.setdefault(cell, frame_of(cell)) for cell in cells]
                is_under = not framed[0].text
                texts[0], framed[0] = above = above if is_under else (texts[0], framed[0])
                yield _Row(run, lines, tuple(texts), tuple(framed), is_under)


_EMPTY = Frame(FrameText(""), ())


def _written_rows(lines: Sequence[tuple[SourceLine, LineText]]) -> Iterator[tuple[tuple[SourceLine, ...], LineText]]:
    """Each text among these lines that may be a row, with the lines it is written on: a line of its own, or in LaTeX the
    lines from one with a cell to the end of the row."""
    at = 0
    while at < len(lines):
        n, line = lines[at]
        span = 1
        if at + 1 < len(lines) and goes_on(line, lines[at + 1][1]):
            for end in range(at + 1, min(at + ROW_LINES, len(lines))):
                if stops_row(lines[end][1]):
                    break
                if ends_row(lines[end][1]):
                    span = end + 1 - at
                    break
        if span == 1:
            yield (n,), line
        else:
            yield (
                tuple(n for n, _ in lines[at : at + span]),
                LineText(" ".join(line for _, line in lines[at : at + span])),
            )
        at += span


def _runs(lines: Sequence[LineText]) -> tuple[Sequence[int], Sequence[Sequence[SourceLine]]]:
    """The run of each line, and the written lines of each run. A run is a LaTeX table from its first line to its last, or
    lines without a blank one between them; a blank line belongs to the run above it."""
    tables = _tables(lines)
    of_line: list[int] = []
    runs: list[list[SourceLine]] = [[]]
    is_over, end = False, -1  # whether the run above is over, and the last line of the table being read
    for n, line in enumerate(lines):
        if n > end and n in tables:
            is_over, end = True, tables[n]
        if line and not line.isspace():
            if is_over and runs[-1]:
                runs.append([])
            runs[-1].append(SourceLine(n))
            is_over = n == end
        elif n > end:
            is_over = True
        of_line.append(len(runs) - 1)
    return of_line, runs


def _tables(lines: Sequence[LineText]) -> Mapping[int, int]:
    """The first line of each LaTeX table that is in no other, to its last."""
    tables: dict[int, int] = {}
    opened: list[int] = []
    for n, line in enumerate(lines):
        if "\\begin{" in line or "\\end{" in line:
            for m in _TABLE_RE.finditer(line):
                if m[1] == "begin":
                    opened.append(n)
                elif opened:
                    first = opened.pop()
                    if not opened and n > first:
                        tables[first] = n
    return tables


@dataclass(frozen=True, slots=True)
class _Part:
    """The lines of one version at one place: the rows among them, the written lines that belong to none, and the lines
    of the version that stayed."""

    rows: Sequence[_Row]
    texts: Sequence[tuple[SourceLine, LineText]]
    stayed: Set[SourceLine]


def _part(side: _Version, rows: Sequence[_Row], lines: Iterable[SourceLine]) -> _Part:
    """These rows and what else is written in these lines."""
    in_rows = {n for row in rows for n in row.lines}
    return _Part(rows, [(n, side.lines[n]) for n in lines if n not in in_rows and side.lines[n].strip()], side.stayed)


_Names = Callable[[int, int], Set[int]]


def _names(before: _Version, after: _Version, sure: Mapping[SourceLine, SourceLine]) -> _Names:
    """Which cells tell the rows of a run before and of one after apart, by the numbers of the runs: in these two tables,
    and in what the save made of the one and what the other was before it."""
    became: dict[int, set[int]] = {}
    was: dict[int, set[int]] = {}
    for run, other in {(before.of_line[i], after.of_line[j]) for i, j in sure.items()}:
        became.setdefault(run, set()).add(other)
        was.setdefault(other, set()).add(run)

    def told_by(run: int, other: int) -> Set[int]:
        """The cells for these two runs."""
        old, new = {run, *was.get(other, ())}, {other, *became.get(run, ())}
        return {c for one in old for c in before.names(one)} | {c for one in new for c in after.names(one)}

    return told_by


@dataclass(frozen=True, slots=True)
class _Place:
    """The lines of both versions that are compared with one another. joined holds the pairs of runs that are the same
    table before and after; is_aligned: a row stayed, so that each column is where it was; names tells which cells tell the
    rows of a run before and of one after apart (_names)."""

    old: _Part
    new: _Part
    joined: Set[tuple[int, int]]
    is_aligned: bool
    names: _Names


def _blocks(before: _Version, after: _Version, sure: Mapping[SourceLine, SourceLine]) -> Iterator[_Place]:
    """The tables and paragraphs that hold a sure line. One that was parted or joined is one with its parts."""
    leader = list(range(len(before.runs) + len(after.runs)))  # the runs before, and behind them those after

    def lead(run: int) -> int:
        """The run that stands for all that are one with this one."""
        while leader[run] != run:
            leader[run] = run = leader[leader[run]]
        return run

    names = _names(before, after, sure)
    joined = {(before.of_line[i], after.of_line[j]) for i, j in sure.items()}
    for run, other in joined:
        leader[lead(run)] = lead(len(before.runs) + other)
    blocks: dict[int, tuple[list[int], list[int]]] = {}
    for run in sorted({run for run, _ in joined}):
        blocks.setdefault(lead(run), ([], []))[0].append(run)
    for run in sorted({run for _, run in joined}):
        blocks.setdefault(lead(len(before.runs) + run), ([], []))[1].append(run)
    for block in blocks.values():
        parts: list[_Part] = []
        for side, runs in zip((before, after), block, strict=True):
            lines = [n for run in runs for n in side.runs[run]]
            if any(n not in side.stayed for n in lines):
                parts.append(_part(side, [row for run in runs for row in side.rows(run)], lines))
        if len(parts) == 2:
            old, new = parts
            is_aligned = any(all(n in old.stayed for n in row.lines) for row in old.rows)
            yield _Place(old, new, joined, is_aligned, names)


def _stretches(before: _Version, after: _Version, sure: Mapping[SourceLine, SourceLine]) -> Iterator[_Place]:
    """The written lines between two sure lines that follow one another."""
    names = _names(before, after, sure)
    above, start = -1, -1
    for i, j in [*sure.items(), (SourceLine(len(before.lines)), SourceLine(len(after.lines)))]:
        if i - above > 1 and j - start > 1:
            old, new = _between(before, above, i), _between(after, start, j)
            was, now = ({row.run for row in part.rows} for part in (old, new))
            joined = (
                {(run, other) for run in was for other in now} if len(was) == len(now) == 1 else set[tuple[int, int]]()
            )
            edges = {before.of_line[n] for n in (above, i) if 0 <= n < len(before.lines) and cells_of(before.lines[n])}
            yield _Place(old, new, joined, bool(edges & was), names)
        above, start = i, j


def _between(side: _Version, above: int, below: int) -> _Part:
    """What is written between two lines; a row that one of them parts is no row there."""
    rows = [row for run in range(side.of_line[above + 1], side.of_line[below - 1] + 1) for row in side.rows(run)]
    first, last = bisect_right(rows, above, key=_starts), bisect_left(rows, below, key=_starts)
    whole = [row for row in rows[first:last] if row.lines[-1] < below]
    return _part(side, whole, map(SourceLine, range(above + 1, below)))


def _starts(row: _Row) -> int:
    """The first line of a row."""
    return row.lines[0]


def _told(place: _Place, sure: Mapping[SourceLine, SourceLine]) -> _Told:
    """What the lines of one place tell of those that changed: rows by the cells that name them (_by_cells), other lines
    by what they say around their values, when no other line there says it, before or after."""
    if place.old.rows and place.new.rows:
        yield from _by_cells(place, sure)
    said: dict[tuple[FrameText, ValueText], tuple[list[SourceLine], list[SourceLine]]] = {}
    stay: set[LineText] = set()
    for is_new, part in enumerate((place.old, place.new)):
        same: dict[LineText, list[SourceLine]] = {}  # a file may write one line thousands of times
        for n, line in part.texts:
            if n in part.stayed:
                stay.add(line)
            else:
                same.setdefault(line, []).append(n)
        for line, places in same.items():
            if has_value(line):
                said.setdefault((frame_of(line).text, label_of(line)), ([], []))[is_new].extend(places)
    alone = {
        key: _Became(before[0], after[0], is_whole=False)
        for key, (before, after) in said.items()
        if len(before) == len(after) == 1 and says_something(Frame(key[0], ()))
    }
    if alone:  # another line there may say the same
        for line in stay:
            alone.pop((frame_of(line).text, label_of(line)), None)
    yield from alone.values()


_Key = tuple[Frame, ...]


@dataclass(slots=True)
class _Column:
    """What one cell, or a run of cells, of the rows of a table says: the row that says each thing (places), by its place
    among the rows, and the rows of what two of them say that write it differently, as x and $x$ do (unsure). is_parted:
    no two rows write the same there."""

    places: dict[_Key, int] = field(default_factory=dict[_Key, int])
    unsure: dict[_Key, list[int]] = field(default_factory=dict[_Key, list[int]])
    is_parted: bool = True

    def add(self, key: _Key, at: int, rows: Sequence[_Row], cells: range) -> None:
        """What the row at a place says there."""
        first = self.places.setdefault(key, at)
        if first != at:
            was, now = (" ".join(" ".join(rows[n].texts[c] for c in cells).split()) for n in (first, at))
            self.is_parted = self.is_parted and was != now
            self.unsure.setdefault(key, [first]).append(at)


def _columns(rows: Sequence[_Row]) -> Sequence[_Column]:
    """Each column of a table."""
    columns: list[_Column] = []
    for at, row in enumerate(rows):
        for c, cell in enumerate(row.cells):
            if c == len(columns):
                columns.append(_Column())
            columns[c].add((cell,), at, rows, range(c, c + 1))
    return columns


def _joint(rows: Sequence[_Row], cells: range) -> _Column:
    """What these cells say together."""
    column = _Column()
    for at, row in enumerate(rows):
        if len(row.cells) >= cells.stop:
            column.add(row.cells[cells.start : cells.stop], at, rows, cells)
    return column


def _is_count(column: _Column) -> bool:
    """Whether a column counts the rows: 1, 2, 3. It says where a row stands and nothing of which one it is."""
    numbers = [key[0] for key in column.places if is_number(key[0])]
    is_long = len(numbers) > 1 or [number.values for number in numbers] == [("1",)]
    return is_long and all(map(is_next, numbers, numbers[1:]))


@dataclass(frozen=True, slots=True)
class _Said:
    """What some cells say about which row is which: for each row before that they tell of, the row after with the same in
    them, or None for one that is gone (rows); and the rows they cannot tell apart from another (unsure). They are the
    names of the rows (is_name), or too much changed in them to be sure: other rows stand there now, or the words were
    drawn anew. left holds the rows gone when every row that changed has a name it had before: none was given another."""

    rows: Mapping[int, int | None]
    unsure: Set[int]
    is_name: bool
    left: Set[int]


@dataclass(frozen=True, slots=True)
class _Kept:
    """The rows that stayed as they were, by their places among the rows: from where to where, and where they are."""

    rows: Mapping[int, int]
    now: Set[int]


def _kept(old: Sequence[_Row], new: Sequence[_Row], sure: Mapping[SourceLine, SourceLine]) -> _Kept:
    """The rows whose every line stayed. One under the name of another row now is not the same: its line only reads so."""
    places = {row.lines: at for at, row in enumerate(new)}
    kept: dict[int, int] = {}
    for at, row in enumerate(old):
        if all(n in sure for n in row.lines):
            to = places.get(tuple(sure[n] for n in row.lines))
            if to is not None and new[to].cells[0] == row.cells[0]:
                kept[at] = to
    return _Kept(kept, frozenset(kept.values()))


@final
class _Partners:
    """The columns of a table before and after, and which one each became. When a row stayed as it was, a column is where
    it was. Else one may have come or gone: a column went where the most of its words are now (_went), and a word that
    stands in two columns tells nothing."""

    def __init__(self, was: Sequence[_Column], now: Sequence[_Column], kept: _Kept, *, is_aligned: bool) -> None:
        self._was, self._now, self._kept = was, now, kept
        self._is_aligned = is_aligned
        is_read = not is_aligned and max(len(was), len(now)) <= MOVED_COLUMNS
        self._before, self._after = _spots(was if is_read else ()), _spots(now if is_read else ())

    def single(self, c: int) -> _Said | None:
        """What this column tells (_said)."""
        column = self._was[c]
        if self._is_aligned:
            return _said(column, self._now[c], self._kept) if c < len(self._now) else None
        shared = Counter(other for key in column.places for other in self._after.get(key, ()))
        to = self._went(shared, c)
        spread = {
            key for key in column.places if len(self._before.get(key, ())) > 1 or self._after.get(key, {to}) != {to}
        }
        now = self._now[to] if to < len(self._now) else _Column()
        return _said(column, _told_apart(now, bool(shared)), self._kept, spread)

    def joint(self, old: Sequence[_Row], new: Sequence[_Row], cells: range) -> _Said | None:
        """What these cells tell together."""
        column = _joint(old, cells)
        if self._is_aligned or not column.is_parted:
            return _said(column, _joint(new, cells), self._kept)
        starts = range(min(len(self._now), MOVED_COLUMNS) - len(cells) + 1)
        others = {start: _joint(new, range(start, start + len(cells))) for start in starts}
        shared = Counter({start: len(column.places.keys() & other.places.keys()) for start, other in others.items()})
        now = others.get(self._went(+shared, cells.start), _Column())
        return _said(column, _told_apart(now, bool(+shared)), self._kept)

    def _went(self, shared: Counter[int], c: int) -> int:
        """Where column c went, by how much of it each column holds now: it stayed when a table as wide has some of it there."""
        return c if shared[c] and len(self._was) == len(self._now) else _most(shared, c)


def _told_apart(now: _Column, is_known: bool) -> _Column:
    """now, the column that another one became, or an empty one when it does not tell the rows apart and has nothing of that
    other one (is_known): what that one said is in no column any more, and one that came in stands in its place."""
    return now if is_known or now.is_parted else _Column()


def _spots(columns: Sequence[_Column]) -> Mapping[_Key, Set[int]]:
    """The columns that each word stands in."""
    spots: dict[_Key, set[int]] = {}
    for c, column in enumerate(columns):
        for key in column.places:
            if is_worded(key[0]):
                spots.setdefault(key, set()).add(c)
    return spots


def _most(shared: Counter[int], same: int) -> int:
    """The column with the most of the words, the same one as before when others have no more."""
    most = shared.most_common(2)
    is_told = most and most[0][1] > shared[same] and (len(most) < 2 or most[1][1] < most[0][1])
    return most[0][0] if is_told else same


def _by_cells(place: _Place, sure: Mapping[SourceLine, SourceLine]) -> _Told:
    """What cells tell in which no two rows say the same (_said). One that is a name tells a row, when no other denies it.
    Such cells deny a pair when they stand elsewhere now or nowhere, also when they are no names: whichever cells the true
    names are in, they speak against every pair that is not true. Where the first cell does not name the rows, the first
    two are read together, and where these do not either, the first three."""
    old, new = place.old.rows, place.new.rows
    kept = _kept(old, new, sure)
    was, now = _columns(old), _columns(new)
    counts = [{c for c, column in enumerate(columns) if _is_count(column)} for columns in (was, now)]
    counted = counts[0] & counts[1] if place.is_aligned else counts[0]
    partners = _Partners(was, now, kept, is_aligned=place.is_aligned)
    singles = [None if c in counted else partners.single(c) for c in range(len(was))]
    base = next((c for c in range(len(was)) if c not in counted), 0)
    first, joint = singles[base], None
    if first is None or any(row.is_under for row in (*old, *new)):
        for size in (2, 3):
            if joint is None and base + size <= len(was):
                joint = partners.joint(old, new, range(base, base + size))
    heard = [said for said in (*singles, joint) if said is not None]
    if not heard and counts[0] & counts[1]:
        first = _numbered(old, new, _said(was[c := min(counts[0] & counts[1])], now[c], kept))
        heard = [first] if first is not None else []
    says: dict[int, set[int | None]] = {}
    for said in heard:
        for at, to in said.rows.items():
            says.setdefault(at, set()).add(to)
    names = [said for said in heard if said.is_name]
    unsure = {at for said in heard for at in said.unsure}
    named = {at for said in names for at in said.rows}
    left = {at for said in names for at in said.left}
    nameless = {at for said in names for at, to in said.rows.items() if to is None} - left
    starts = {at for said in (first, joint) if said is not None for at in said.rows}
    likeness = _Likeness(old, new, was, now, counted)
    for at in sorted(says.keys() | unsure):
        row, places = old[at], says.get(at, set())
        if at in kept.rows:
            continue
        to = next(iter(places)) if len(places) == 1 and at not in unsure else None
        other = new[to] if to is not None and to not in kept.now else None
        is_whole = other is not None and _is_whole_row(row, other, place.names(row.run, other.run))
        if other is not None and (is_whole or (row.run, other.run) in place.joined):
            if at in named and all(sure.get(n, now) == now for n, now in _lines(row, other)):
                yield from (_Became(n, now, is_whole) for n, now in _lines(row, other))
            elif at in named or at in starts:
                yield _Perhaps(row.lines[0], other.lines[0])
            else:
                yield from (_Doubted(n, is_there=True) for n in row.lines)
        elif places == {None} and at in left and at not in unsure:
            yield from map(_Left, row.lines)
        elif at in nameless:
            alike = likeness.of(at)
            yield from (_Renamed(n, alike) for n in row.lines)
        else:
            yield from (_Doubted(n, is_there=None not in places) for n in row.lines)


def _lines(row: _Row, now: _Row) -> Sequence[tuple[SourceLine, SourceLine]]:
    """Which line of a row is which in the same row now: the one at the same place in it, or, when it is written on
    another number of lines, only the first."""
    if len(row.lines) == len(now.lines):
        return list(zip(row.lines, now.lines, strict=True))
    return [(row.lines[0], now.lines[0])]


def _words(cells: Sequence[Frame]) -> tuple[Frame | None, ...]:
    """The cells that are words, each at its place."""
    return tuple(cell if is_worded(cell) else None for cell in cells)


def _is_whole_row(row: _Row, now: _Row, name: Set[int]) -> bool:
    """Whether every word of a row is in the other, and more than its name: a second word, or a value. name are the cells
    that tell rows apart in its table and in the other's: a number among them is a part of it."""
    words = _words(row.cells)
    if words != _words(now.cells) or any(row.cells[c : c + 1] != now.cells[c : c + 1] for c in name):
        return False
    values = [cell for cell, word in zip(row.cells, words, strict=True) if word is None and cell.values]
    return sum(word is not None for word in words) > 1 or any(cell in now.cells for cell in values)


def _numbered(old: Sequence[_Row], new: Sequence[_Row], said: _Said | None) -> _Said | None:
    """What the count of the rows tells of a table in which nothing else tells them apart: rows are the same where the
    number is, as long as the words beside it are."""
    if said is None or not said.is_name:
        return None
    pairs = [(old[at], new[to]) for at, to in said.rows.items() if to is not None]
    return said if all(_words(row.cells) == _words(other.cells) for row, other in pairs) else None


_NO_KEYS: Set[_Key] = frozenset()


def _said(was: _Column, now: _Column, kept: _Kept, spread: Set[_Key] = _NO_KEYS) -> _Said | None:
    """What a column says about which row is which; None when two rows write the same in it, before or after, or when it
    says nothing. spread are the things in it that tell nothing.

    Words name the rows when half of the rows that changed, or more, still have theirs, or when the save only took rows
    away or only brought some. Words beside a number do when NUMBERED of them are among those: the number may be a value.
    Bare numbers and measurements do only when NUMBERED or more of them still stand in the order they stood in and few
    others came or left: a column drawn anew does not repeat itself so."""
    if not (was.is_parted and now.is_parted):
        return None
    blurred = was.unsure.keys() | now.unsure.keys() | spread
    before = [key for key, at in was.places.items() if at not in kept.rows and key not in blurred]
    after = [key for key, at in now.places.items() if at not in kept.now and key not in blurred]
    both = [key for key in before if key in now.places]
    changed = max(len(before), len(after))
    is_one_way = len(both) in (len(before), len(after))
    is_most = is_one_way or 2 * len(both) >= changed
    if all(all(map(is_worded, key)) for key in both):
        is_name = is_most
    elif all(any(map(is_worded, key)) for key in both):
        is_name = is_most and len(both) >= NUMBERED
    else:
        is_ordered = both == [key for key in after if key in was.places]
        is_name = is_ordered and len(both) >= NUMBERED and (is_one_way or len(both) >= 2 * (changed - len(both)))
    unsure = {
        at
        for key in blurred
        if key in was.places and any(map(is_worded, key))
        for at in was.unsure.get(key, [was.places[key]])
    }
    # What the one row there says may be what every row says.
    if both and is_name and len(was.places.keys() | now.places.keys()) > 1:
        gone = {was.places[key] for key in before if key not in now.places} if len(both) == len(after) else set[int]()
        rows = {at: now.places.get(key) for key, at in was.places.items() if key not in blurred}
        return _Said(rows, unsure, is_name=True, left=gone)
    of_was, of_now = (Counter(map(_words, column.places)) for column in (was, now))
    is_alike = len(of_was | of_now) == 1
    is_worded_apart = max((*of_was.values(), *of_now.values()), default=0) == 1
    is_split = not is_alike and not is_worded_apart and _has_a_numbered_word(was.places.keys() & now.places.keys())
    is_said = any if is_split or (is_most and sum(not all(map(is_worded, key)) for key in both) > 1) else all
    rows = {
        was.places[key]: now.places.get(key)
        for key in was.places
        if key not in blurred and is_said(map(is_worded, key))
    }
    if is_worded_apart and any(map(any, of_was.keys() & of_now.keys())):
        there = {_words(key): at for key, at in now.places.items()}  # the numbers beside them may be values
        named = {at: _words(key) for key, at in was.places.items() if key not in blurred}
        rows = {at: there.get(words) for at, words in named.items() if any(words)} | rows
    if not rows and not unsure:
        return None
    return _Said(rows, unsure, is_name=False, left=frozenset())


def _has_a_numbered_word(keys: Set[_Key]) -> bool:
    """Whether a word with a number beside it is among these. A value drawn anew stays beside its word by chance only, so
    where the words do not tell the rows apart the numbers of those still there are a part of the names."""
    return any(any(words) and not all(words) for words in map(_words, keys))


@final
class _Likeness:
    """What rows whose name is at no row now have in common with those that are there."""

    def __init__(
        self,
        old: Sequence[_Row],
        new: Sequence[_Row],
        was: Sequence[_Column],
        now: Sequence[_Column],
        counted: Set[int],
    ) -> None:
        self._old, self._new = old, new
        self._columns = [
            (c, other)
            for c, (one, other) in enumerate(zip(was, now, strict=False))
            if one.is_parted and other.is_parted
        ]
        self._columns = [(c, other) for c, other in self._columns if c not in counted]
        self._budget = REWORDED_NAMES

    @cached_property
    def _names(self) -> Sequence[Counter[str]]:
        """What the rows before start with, and all that they say, each with how many say it."""
        return [Counter(_folded(row.cells, words) for row in self._old) for words in (1, None)]

    def of(self, at: int) -> Set[SourceLine]:
        """The lines of the rows that alone have something which this row alone had, or a name that reads almost the same.
        A name whose words another row has too is read with the other words of the row, and tells nothing when that row
        has these as well: Case 1 and Case 2."""
        cells = self._old[at].cells
        rows = {other.places.get((cells[c],)) for c, other in self._columns if c < len(cells)} - {None}
        for words, names in zip((1, None), self._names, strict=True):
            name = _folded(cells, words)
            if names[name] == 1:
                rows.update(self._reworded(name, words))
                break
        return frozenset(n for to in rows if to is not None for n in self._new[to].lines)

    def _reworded(self, name: str, words: int | None) -> Iterator[int]:
        """The rows now that say almost this in so many words."""
        for to, row in enumerate(self._new):
            if self._budget <= 0:
                break
            self._budget -= 1
            if SequenceMatcher(None, name, _folded(row.cells, words), autojunk=False).ratio() >= ALIKE:
                yield to


def _folded(cells: Sequence[Frame], words: int | None) -> str:
    """The first so many cells of a row that are words, or all of them; their letters and digits alone."""
    said = "".join(cell.text for cell in islice(filter(is_worded, cells), words))
    return "".join(filter(str.isalnum, said.lower()))[:80]
