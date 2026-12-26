"""Which line a line became in a save that drew the values of a table anew (docs/adr/0127-a-row-is-told-by-its-name.md).

Of a results table that is computed again every number is another one. A row then shares no more than its name with what
it was, too little for a rule that asks how much of a line was kept - and all that is needed when nothing else in that
table has the name. So lines are compared here by what a new computation leaves alone: a row by its first cells, any
other line by all it says but its values (Frame).

Only lines of one place are compared: the lines of one table or paragraph, told by a line in it that is certainly the same
in both versions, or else the lines between two such lines. What names two lines there names none.

Pure: lines in, line numbers out.
"""

import re
from collections.abc import Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from typing import NewType

from limn.pins.location.words_rules import LineText
from limn.platform.text import SourceLine

FrameText = NewType("FrameText", str)  # a text with a hole for each value in it
ValueText = NewType("ValueText", str)  # one value as the text writes it

# The most characters both versions may have to be read here. A table of 20,000 rows that are all new takes most of a
# second, an ordinary save of a file as long a tenth of that.
READ_LIMIT = 2_000_000
# Rows named by a number, the first column of a table of measurements, are told by it only when at least so many of them
# kept theirs (_said).
NUMBERED = 3

_HOLE = "\0"
# A number that stands by itself. One that is part of a name (ResNet-50, fig1, 3rd), of a label, a date or a path is none.
_VALUE_RE = re.compile(
    r"(?<![\w.,:/\\-])[-+\u2212]?\d+(?:[.,]\d+)*(?![\w:/-]|[.,]\w)|(?<![^\s&|])(?:--+|[\u2013\u2014])(?![^\s&|\\])"
)
_INNER = r"((?:[^{}\\\w]|\\(?:pm|times|cdot|,|;|%|!| ))*)"
# What marks one value of a column, the best one: bold, a line under it, a colour. It moves with the values.
_COLOR_RE = re.compile(r"\\(?:cell|text)color(?:\[[^\[\]{}]*\])?\{[^{}]*\}")
_WRAPPED_RE = re.compile(rf"\\[A-Za-z@]+\{{{_INNER}\}}|\{{(?:\\[a-z]+ )?{_INNER}\}}")
_STARRED_RE = re.compile(rf"(\*{{1,3}})(\s*{_HOLE}[^\w*]*)\1")
_SPACE_RE = re.compile(r"\s+")
_LOOSE_RE = re.compile(r" ?([^\w ]) ?")
_LETTER_RE = re.compile(r"[^\W\d_]")
# How a name starts, and a measurement (5 kW, 25M) does not; and what a name that starts with a digit has (3D-ResNet).
_WORDED_RE = re.compile(rf"(?:\\[A-Za-z]+(?![A-Za-z])|[^\w\\{_HOLE}])*[^\W\d_]")
_SPELLED_RE = re.compile(r"[^\W\d_]{3}")
_ROW_END_RE = re.compile(r"\\\\.*$|\\tabularnewline.*$")
_CELL_RE = re.compile(r"(?<!\\)&")
_BAR_RE = re.compile(r"(?<!\\)\|")
_BRACKET_RE = re.compile(r"\]\s*,\s*\[")


@dataclass(frozen=True, slots=True)
class Frame:
    """A text without its values: what it says around them (text), and the values in order. The mark of a column's best
    value belongs to neither, nor does how wide a table is spaced."""

    text: FrameText
    values: tuple[ValueText, ...]


def frame_of(text: LineText) -> Frame:
    """The frame of a line or of one cell of it."""
    values = tuple(ValueText(m.group()) for m in _VALUE_RE.finditer(text))
    held = _VALUE_RE.sub(_HOLE, text) if values else text
    if "\\" in held or "{" in held:
        held = _COLOR_RE.sub("", held)
        for _ in range(3):  # bold in a colour in a group
            bare = _WRAPPED_RE.sub(_unwrapped, held)
            if bare == held:
                break
            held = bare
    held = held.replace("$", "")
    if "*" in held:
        held = _STARRED_RE.sub(r"\2", held)
    return Frame(FrameText(_LOOSE_RE.sub(r"\1", _SPACE_RE.sub(" ", held).strip())), values)


def _unwrapped(m: re.Match[str]) -> str:
    """What a command or a group holds, when that is a value; the match as it stands when it is none."""
    inner = m.group(1) or m.group(2) or ""
    return inner if _HOLE in inner else m.group()


def cells_of(line: LineText) -> tuple[LineText, ...]:
    """The cells of a line that is a row of a table: in LaTeX between `&`, in Markdown between `|`, in Typst in brackets.
    No cells for any other line."""
    text = line.strip()
    if text.startswith("|"):
        cells = _BAR_RE.split(text.strip("|"))
    elif text.startswith("["):
        cells = _BRACKET_RE.split(text.rstrip(", ").removeprefix("[").removesuffix("]"))
    else:
        cells = _CELL_RE.split(_ROW_END_RE.sub("", text))
    return tuple(LineText(cell) for cell in cells) if len(cells) > 1 else ()


@dataclass(frozen=True, slots=True)
class SameRows:
    """What names tell of the lines that changed: the line now that each became (lines); the rows that left their table
    in a save that brought no row it cannot name (gone); and where the words a row starts with are now when
    too few rows kept theirs to be sure those are names (perhaps), which is enough to doubt another answer."""

    lines: Mapping[SourceLine, SourceLine]
    gone: Set[SourceLine]
    perhaps: Mapping[SourceLine, SourceLine]


def same_rows(old: Sequence[LineText], new: Sequence[LineText], sure: Mapping[SourceLine, SourceLine]) -> SameRows:
    """For lines of old that changed, the line of new each became, as far as a name tells: by the lines of the same table
    or paragraph, or else by those between the same two sure lines. sure holds the pairs of lines that are certainly the
    same in both versions, in order; none of them is in the answer. It says nothing when there is too much to read."""
    kept = _Kept(sure, frozenset(sure.values()))
    if len(sure) == len(old) or len(kept.now) == len(new) or sum(map(len, old)) + sum(map(len, new)) > READ_LIMIT:
        return SameRows({}, frozenset(), {})
    found: dict[SourceLine, SourceLine] = {}
    gone: set[SourceLine] = set()
    perhaps: dict[SourceLine, SourceLine] = {}
    taken: set[SourceLine] = set()
    heard: set[SourceLine] = set()
    for places in (_blocks(old, new, sure), _stretches(old, new, sure)):
        settled = frozenset(heard)  # half a name can look like a whole one between two lines, not in all of a table
        for mine, theirs in places:
            for told in _told([(n, old[n]) for n in mine], [(n, new[n]) for n in theirs], kept):
                if told.line in settled and not _is_moved(told, old, new):
                    continue
                heard.add(told.line)
                match told:
                    case _Doubted():
                        pass
                    case _Left(line):
                        gone.add(line)
                    case _Perhaps(line, now):
                        perhaps.setdefault(line, now)
                    case _Became(line, now):
                        if line not in found and now not in taken:
                            found[line] = now
                            taken.add(now)
    return SameRows(found, gone - found.keys(), perhaps)


@dataclass(frozen=True, slots=True)
class _Kept:
    """The lines certainly the same in both versions: from where they were to where they are, and where they are."""

    lines: Mapping[SourceLine, SourceLine]
    now: Set[SourceLine]


@dataclass(frozen=True, slots=True)
class _Became:
    """A line that changed is this line now."""

    line: SourceLine
    now: SourceLine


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
class _Doubted:
    """The cells of a row that changed speak of it and give no answer: they disagree, or say it is gone and may be no
    names."""

    line: SourceLine


def _is_moved(told: _Became | _Perhaps | _Left | _Doubted, old: Sequence[LineText], new: Sequence[LineText]) -> bool:
    """Whether the row of which something is told has every word of its cells at the line it is said to be now: then it
    is itself, and stands in another table than before."""
    match told:
        case _Became(line, now):
            before, after = ([frame_of(cell) for cell in cells_of(text)] for text in (old[line], new[now]))
            words, others = ([cell if _is_worded((cell,)) else None for cell in cells] for cells in (before, after))
            return words == others
        case _Perhaps() | _Left() | _Doubted():
            return False


_Lines = Sequence[tuple[SourceLine, LineText]]
_Told = Iterator[_Became | _Perhaps | _Left | _Doubted]


def _runs(lines: Sequence[LineText]) -> tuple[list[int], list[list[SourceLine]]]:
    """The runs of lines without a blank one between them: the run of each line, a blank one in the run above it, and the
    written lines of each run."""
    of_line: list[int] = []
    runs: list[list[SourceLine]] = [[]]
    was_blank = False
    for n, line in enumerate(lines):
        is_blank = not line or line.isspace()
        if not is_blank:
            if was_blank:
                runs.append([])
            runs[-1].append(SourceLine(n))
        of_line.append(len(runs) - 1)
        was_blank = is_blank
    return of_line, runs


def _blocks(
    old: Sequence[LineText], new: Sequence[LineText], sure: Mapping[SourceLine, SourceLine]
) -> Iterator[tuple[Sequence[SourceLine], Sequence[SourceLine]]]:
    """The tables and paragraphs that hold a sure line, each as its written lines before and after. One that was parted
    or joined is one with its parts."""
    (before, was), (after, now) = _runs(old), _runs(new)
    leader = list(range(len(was) + len(now)))  # the runs before, and behind them those after

    def lead(run: int) -> int:
        """The run that stands for all that are one with this one."""
        while leader[run] != run:
            leader[run] = run = leader[leader[run]]
        return run

    joined = {(before[i], after[j]) for i, j in sure.items()}
    for run, other in joined:
        leader[lead(run)] = lead(len(was) + other)
    blocks: dict[int, tuple[list[SourceLine], list[SourceLine]]] = {}
    for run in sorted({run for run, _ in joined}):
        blocks.setdefault(lead(run), ([], []))[0].extend(was[run])
    for run in sorted({run for _, run in joined}):
        blocks.setdefault(lead(len(was) + run), ([], []))[1].extend(now[run])
    yield from blocks.values()


def _stretches(
    old: Sequence[LineText], new: Sequence[LineText], sure: Mapping[SourceLine, SourceLine]
) -> Iterator[tuple[Sequence[SourceLine], Sequence[SourceLine]]]:
    """The written lines between two sure lines that follow one another, before and after."""
    above, start = -1, -1
    for i, j in [*sure.items(), (SourceLine(len(old)), SourceLine(len(new)))]:
        if i - above > 1 and j - start > 1:
            yield (
                [SourceLine(n) for n in range(above + 1, i) if old[n].strip()],
                [SourceLine(n) for n in range(start + 1, j) if new[n].strip()],
            )
        above, start = i, j


def _told(old: _Lines, new: _Lines, kept: _Kept) -> _Told:
    """What the lines of one place tell of those that changed: rows by the cells that name them (_by_cells), other lines
    by what they say around their values, when no other line there says it, before or after. Lines that did not change are
    read only where some did, before and after."""
    changed: tuple[dict[LineText, list[SourceLine]], dict[LineText, list[SourceLine]]] = ({}, {})
    for places, lines, stayed in ((changed[0], old, kept.lines), (changed[1], new, kept.now)):
        for n, line in lines:
            if n not in stayed:
                places.setdefault(line, []).append(n)
    if not all(changed):
        return
    if all(any(map(cells_of, places)) for places in changed):
        yield from _by_cells(_rows(old), _rows(new), kept)
    said: dict[FrameText, tuple[list[SourceLine], list[SourceLine]]] = {}
    for is_new, places in enumerate(changed):
        for line, at in places.items():
            if _VALUE_RE.search(line) and not cells_of(line):
                said.setdefault(frame_of(line).text, ([], []))[is_new].extend(at)
    alone = {
        text: _Became(before[0], after[0])
        for text, (before, after) in said.items()
        if len(before) == len(after) == 1 and _LETTER_RE.search(text)
    }
    if alone:  # another line there may say the same
        for line in [text for n, text in old if n in kept.lines] + [text for n, text in new if n in kept.now]:
            alone.pop(frame_of(line).text, None)
    yield from alone.values()


_EMPTY = Frame(FrameText(""), ())


@dataclass(frozen=True, slots=True)
class _Row:
    """One row of a table: its line, and the frames of its cells, the first one that of the row above when it is empty."""

    line: SourceLine
    cells: tuple[Frame, ...]


def _rows(lines: _Lines) -> list[_Row]:
    """The rows among these lines. A name that is written once for several rows is the name of each."""
    rows: list[_Row] = []
    frames: dict[LineText, Frame] = {}
    above = _EMPTY
    for n, line in lines:
        if cells := cells_of(line):
            framed = [frames.get(cell) or frames.setdefault(cell, frame_of(cell)) for cell in cells]
            above = framed[0] = framed[0] if framed[0].text else above
            rows.append(_Row(n, tuple(framed)))
    return rows


@dataclass(frozen=True, slots=True)
class _Names:
    """Cells that name the rows of a table: for each row before the row after with the same in them, or None for one
    that is gone. left holds those gone when every row that changed has a name it had before: none was given another."""

    lines: Mapping[SourceLine, SourceLine | None]
    left: Set[SourceLine]


@dataclass(frozen=True, slots=True)
class _Words:
    """Cells in which no two rows say the same, of which too much changed to be sure of a name: other rows stand there
    now, or the words were drawn anew. The same as in _Names, for the rows that have words there."""

    lines: Mapping[SourceLine, SourceLine | None]


def _by_cells(old: Sequence[_Row], new: Sequence[_Row], kept: _Kept) -> _Told:
    """What cells tell in which no two rows say the same (_said). One that is a name (_Names) tells a row, when no other
    denies it. Such cells deny a pair when they stand elsewhere now or nowhere, also when they are no names (_Words):
    whichever cells the true names are in, they speak against every pair that is not true. Names of two or three cells
    are read where no cell of theirs is one."""
    width = max(len(row.cells) for row in (*old, *new))
    read = [_said(old, new, range(c, c + 1), kept) for c in range(width)]
    if not any(read[:2]):
        read.append(pair := _said(old, new, range(2), kept))
        if pair is None and not any(read[2:3]):
            read.append(_said(old, new, range(3), kept))
    heard = [said for said in read if said is not None]
    named: set[SourceLine] = set()
    left: set[SourceLine] = set()
    for said in heard:
        match said:
            case _Names(lines, gone):
                named.update(lines)
                left.update(gone)
            case _Words():
                pass
    first = {line for said in (read[0], *read[width:]) if said is not None for line in said.lines}
    for row in old:
        places = {said.lines[row.line] for said in heard if row.line in said.lines}
        if row.line in kept.lines or not places:
            continue
        line = places.pop()
        if places or line in kept.now or (line is None and row.line not in left):
            yield _Doubted(row.line)
        elif line is None:
            yield _Left(row.line)
        elif row.line in named:
            yield _Became(row.line, line)
        else:
            yield _Perhaps(row.line, line) if row.line in first else _Doubted(row.line)


def _said(old: Sequence[_Row], new: Sequence[_Row], cells: range, kept: _Kept) -> _Names | _Words | None:
    """What these cells say about which row is which; None when two rows have the same in them, before or after.

    Words name the rows when half of the rows that changed, or more, still have theirs, or when the save only took rows
    away or only brought some. Anything else - a bare number, a measurement - does only when NUMBERED or more of them
    still stand in the order they stood in and few others came or left: a column drawn anew does not repeat itself so."""
    was, now = ({_key(row, cells): row.line for row in rows if len(row.cells) >= cells.stop} for rows in (old, new))
    count = sum(len(row.cells) >= cells.stop for row in old), sum(len(row.cells) >= cells.stop for row in new)
    if (len(was), len(now)) != count:
        return None
    before = [key for key, line in was.items() if line not in kept.lines]
    after = [key for key, line in now.items() if line not in kept.now]
    both = [key for key in before if key in now]
    changed = max(len(before), len(after))
    is_one_way = len(both) in (len(before), len(after))
    if all(_is_worded(key) for key in both):
        is_name = is_one_way or 2 * len(both) >= changed
    else:
        is_ordered = both == [key for key in after if key in was]
        is_name = is_ordered and len(both) >= NUMBERED and (is_one_way or len(both) >= 2 * (changed - len(both)))
    # What the one row there says may be what every row says.
    if both and is_name and len(was.keys() | now.keys()) > 1:
        gone = {was[key] for key in before if key not in now} if len(both) == len(after) else frozenset[SourceLine]()
        return _Names({line: now.get(key) for key, line in was.items()}, gone)
    return _Words({line: now.get(key) for key, line in was.items() if _is_worded(key)})


def _is_worded(key: tuple[Frame, ...]) -> bool:
    """Whether every cell of a key is written as a name is."""
    return all(_WORDED_RE.match(cell.text) or (not cell.values and _SPELLED_RE.search(cell.text)) for cell in key)


def _key(row: _Row, cells: range) -> tuple[Frame, ...]:
    """What these cells of a row say, values and all."""
    return tuple(row.cells[c] for c in cells)
