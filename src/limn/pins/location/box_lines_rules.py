"""Which lines a box on a page is on, from where each word of the page came from (limn.platform.printed_lines).

A box is answered with one range of one file. The range holds every line that a word of the box may have come from, or
the answer names a line it leaves out (`also`): that of another place of the text, where the box reaches over both columns
of the page, or another line of a word that stands on several; or it says that a line of another file is left out
(`is_part`). A number and a sign that no line writes are asked for one of their lines.
docs/adr/0107-lines-by-reading-order.md, theorem 3.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NewType, TypeAlias

from limn.platform.page_nodes import OnPage, WordLines
from limn.platform.tex_order import ReadingOrder
from limn.platform.text import SourceLine

_NUMBER = re.compile(r"[\W\d_]+")
_ROMAN = re.compile(r"\W*(?=\w)c{0,3}(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})\W*")  # as pages are numbered: no "civil"
# A line that prints nothing of its own: a blank one, a comment, or one that begins or ends a display or an environment.
_BARE = re.compile(r"\s*(?:(?:\\(?:begin|end)\s*\{[^{}]*\}|\\[\[\]]|\$\$)\s*)?(?:%.*)?")

# The number SyncTeX gave an input as TeX opened it (PageRecord.names).
InputNumber = NewType("InputNumber", int)
# Where a word is: in the box, level with it on one side, or above or below it.
Side: TypeAlias = Literal["held", "level", "beyond"]


@dataclass(frozen=True, slots=True)
class TracedWord:
    """A word of the page: how many letters it has, whether they are a number's (is_number), where it came from (None: not
    known), and where it is."""

    letters: float
    number: bool
    came: WordLines | None
    side: Side

    @property
    def at(self) -> tuple[tuple[InputNumber, SourceLine], ...]:
        """The input and the line of each place of the manuscript the word may have come from."""
        if self.came is None or self.came.how == "read":
            return ()
        return tuple((InputNumber(tag), SourceLine(line)) for tag, line in self.came.at)

    @property
    def is_sure(self) -> bool:
        """Whether the box is on the word's line for this word alone. A number or a sign that no line writes is not: a
        note's mark is printed beside the note, and may be of the command that printed all notes."""
        return len(self.at) == 1 and not self.is_counted

    @property
    def is_counted(self) -> bool:
        """Whether the word is a number or a sign that no line writes: TeX or a command prints it."""
        return self.number and not (self.came is not None and self.came.how in ("written", "called"))

    @property
    def is_read(self) -> bool:
        """Whether the word's own text tells its place, or that of a macro it is the text of."""
        return self.came is not None and self.came.how in ("written", "called") and len(self.came.at) == 1


@dataclass(frozen=True, slots=True)
class Share:
    """The part of the box's letters whose words may have come from any of `lines`, of the input the box is on."""

    lines: tuple[SourceLine, ...]
    part: float


@dataclass(frozen=True, slots=True)
class OnLines:
    """The box is on lines lo..hi of an input: each word it holds came from there. also: a line of the input that they
    leave out and it may hold words of, None when there is none. shares: the lines of its words, one by one. is_part:
    whether it may hold words of a line of another input that no line of this one reads."""

    input: InputNumber
    lo: SourceLine
    hi: SourceLine
    also: SourceLine | None
    shares: tuple[Share, ...]
    is_part: bool


@dataclass(frozen=True, slots=True)
class AmongLines:
    """What the box holds was read from lines lo..hi of an input, and its text does not tell from which: a formula's
    signs, a number TeX counted, an image's words. is_part: as OnLines has it."""

    input: InputNumber
    lo: SourceLine
    hi: SourceLine
    shares: tuple[Share, ...]
    is_part: bool


@dataclass(frozen=True, slots=True)
class CalledOn:
    """The box holds the text of macros alone, which lines lo..hi of an input call. also, is_part: as OnLines has
    them."""

    input: InputNumber
    lo: SourceLine
    hi: SourceLine
    also: SourceLine | None
    shares: tuple[Share, ...]
    is_part: bool


@dataclass(frozen=True, slots=True)
class OfAnotherFile:
    """Most of what the box holds is printed by a file that is not the manuscript's own. lines: the first line of that
    input that each of its paragraphs was read at."""

    input: InputNumber
    lines: tuple[SourceLine, ...]


@dataclass(frozen=True, slots=True)
class OfNoLine:
    """The box holds a page's number, which no line of the manuscript writes, and nothing else."""


@dataclass(frozen=True, slots=True)
class NotTold:
    """The page does not say: the box holds no word, or most of them are an image's."""


BoxLines: TypeAlias = OnLines | AmongLines | CalledOn | OfAnotherFile | OfNoLine | NotTold


@dataclass(slots=True)
class _Piece:
    """Lines lo..hi that the box holds words of one after another, and how many letters those have."""

    lo: SourceLine
    hi: SourceLine
    letters: float

    def off(self, line: SourceLine) -> float:
        """How many lines a line is away from the piece: 0 on it."""
        return max(self.lo - line, line - self.hi, 0)


def box_lines(words: Sequence[TracedWord], order: ReadingOrder) -> BoxLines:
    """The lines of the words the box holds. words: all of the page's."""
    held = _of_a_list([word for word in words if word.side == "held"])
    told = _one_sentence([word for word in held if word.at], order)
    if (read := _of_another_file(held)) is not None:
        return read
    if not told:
        return OfNoLine() if held and all(word.came is not None and word.number for word in held) else NotTold()
    letters: dict[InputNumber, float] = {}
    for word in told:
        for number in {number for number, _ in word.at}:
            letters[number] = letters.get(number, 0.0) + word.letters
    here = max(letters, key=lambda number: letters[number])
    if letters[here] < sum(word.letters for word in held if word.came is None):
        return NotTold()
    mine = [(word, lines) for word in told if (lines := [line for number, line in word.at if number == here])]
    whole = sum(word.letters for word in told)
    shares = tuple(Share(tuple(lines), word.letters / whole) for word, lines in mine)
    asked = [(word, _lines_in(here, word, order)) for word in told]
    is_part = any(_is_apart(here, word, order) for word in told)
    if not any(word.is_read for word, _ in mine):
        every = [line for _, lines in asked for line in lines]
        if all(word.came is not None and word.came.how == "called" for word, _ in mine):
            return CalledOn(here, min(every), max(every), None, shares, is_part)
        return AmongLines(here, min(every), max(every), shares, is_part)
    source = order.source.files.get(here, ())
    beyond = [word for word in words if word.side == "beyond" and word.is_read and word.at[0][0] == here]
    pieces = _pieces([word for word, _ in mine if word.is_sure], beyond)
    for word, lines in asked:
        _reach(word, lines, pieces, source)
    best, *others = sorted(pieces, key=lambda piece: -piece.letters)
    also = others[0].lo if others else _left(asked, best)
    called = all(word.came is not None and word.came.how != "written" for word, _ in mine)
    return (CalledOn if called else OnLines)(here, best.lo, best.hi, also, shares, is_part)


def _lines_in(here: InputNumber, word: TracedWord, order: ReadingOrder) -> list[SourceLine]:
    """The lines of an input that a word may have come from: its own, and those that read another input it may be of."""
    lines = [line if number == here else order.reader(here, number) for number, line in word.at]
    return [SourceLine(line) for line in dict.fromkeys(lines) if line is not None]


def _is_apart(here: InputNumber, word: TracedWord, order: ReadingOrder) -> bool:
    """Whether a word may have come from a line of another input that no line of this one reads. A number or a sign that no
    line writes is not asked, as long as it may be of this one."""
    away = [number for number, _ in word.at if number != here and order.reader(here, number) is None]
    return len(away) == len(word.at) if word.is_counted else bool(away)


def _reach(word: TracedWord, lines: Sequence[SourceLine], pieces: Sequence[_Piece], source: Sequence[str]) -> None:
    """Widen the pieces to the lines next to them that the word may have come from: to each of them, as each may be the
    one, but for a number or a sign that no line writes to the nearest."""
    far = sorted(lines, key=lambda line: min(piece.off(line) for piece in pieces))
    for line in far[:1] if word.is_counted else far:
        piece = min(pieces, key=lambda piece: piece.off(line))
        if _is_next(line, piece.lo, source) or _is_next(piece.hi, line, source):
            piece.lo, piece.hi = min(piece.lo, line), max(piece.hi, line)


def _left(asked: Sequence[tuple[TracedWord, Sequence[SourceLine]]], best: _Piece) -> SourceLine | None:
    """The line nearest to the answer that it leaves out and a word of the box may have come from; None when there is none.
    A number or a sign that no line writes is asked for no more than one of its lines, and for none beside words of its
    text: a note's mark, an item's number."""
    named = {word.came.text for word, _ in asked if word.came is not None and not word.number}
    out: list[SourceLine] = []
    for word, lines in asked:
        beyond = [line for line in lines if best.off(line)]
        if not word.is_counted or (len(beyond) == len(lines) and word.came is not None and word.came.text not in named):
            out += beyond
    return min(out, key=best.off, default=None)


def _is_next(above: SourceLine, below: SourceLine, source: Sequence[str]) -> bool:
    """Whether two lines of source are one, or no line between them prints anything (_BARE)."""
    return above <= below and sets_nothing(source, above + 1, below - 1)


def sets_nothing(source: Sequence[str], lo: int, hi: int) -> bool:
    """Whether lines lo..hi (1-based, inclusive) of source set nothing themselves: each is blank, a comment, or one end of an
    environment or of a display. TeX names such a line for all it had read whole by then, each row of an align."""
    return all(_BARE.fullmatch(line) for line in source[lo - 1 : hi])


def _of_another_file(held: Sequence[TracedWord]) -> OfAnotherFile | None:
    """The file that is not the manuscript's own which most of the letters of the words were read from; None when there is
    none. A number, such as the next entry's, adds no paragraph to those of other words."""
    read = [(word, word.came.at[0]) for word in held if word.came is not None and word.came.how == "read"]
    letters: dict[int, float] = {}
    for word, (tag, _) in read:
        letters[tag] = letters.get(tag, 0.0) + word.letters
    most = max(letters, key=lambda number: letters[number], default=None)
    if most is None or 2 * letters[most] <= sum(word.letters for word in held):
        return None
    mine = [(word, line) for word, (tag, line) in read if tag == most]
    lines = dict.fromkeys(line for word, line in mine if not word.number) or dict.fromkeys(line for _, line in mine)
    return OfAnotherFile(InputNumber(most), tuple(map(SourceLine, lines)))


def _of_a_list(held: Sequence[TracedWord]) -> list[TracedWord]:
    """The words, those of a table of contents or another list told for good: by the heading of their entry where the box
    holds words of that entry alone, else by the lines whose command prints the list, where those are known."""
    entries = {word.came.text for word in held if word.came is not None and word.came.at}
    told: list[TracedWord] = []
    for word in held:
        came = word.came
        if came is not None and came.how == "listed":
            at = came.at if len(entries) == 1 else came.by or came.at
            came = replace(came, at=at, how="written" if len(at) == 1 else "between", by=())
        told.append(replace(word, came=came))
    return told


def _one_sentence(told: Sequence[TracedWord], order: ReadingOrder) -> list[TracedWord]:
    """The words, those of a file that is read in the middle of a sentence told by the line that reads it, where the box
    holds words of both: one file cannot be named for the two otherwise."""
    outer: dict[tuple[float, InputNumber], WordLines] = {}
    inputs: dict[float, set[InputNumber]] = {}
    for word in told:
        if word.came is not None and word.is_read:
            inputs.setdefault(word.came.text, set()).add(word.at[0][0])
    for text, numbers in inputs.items():
        for inner in numbers:
            lines = [
                (number, line) for number in numbers - {inner} if (line := order.reader(number, inner)) is not None
            ]
            if lines:
                outer[text, inner] = WordLines((lines[0],), "written", text=int(text))
    return [
        replace(word, came=replace(lines, seat=word.came.seat))
        if word.came is not None and (lines := outer.get((word.came.text, word.at[0][0])))
        else word
        for word in told
    ]


def _pieces(held: Sequence[TracedWord], beyond: Sequence[TracedWord]) -> list[_Piece]:
    """The lines of the held words, in order, cut where the text leaves the box between two of them and comes back with
    more in between than the box holds. What stands between them in the source and is printed elsewhere, a float's text,
    cuts nothing."""
    by_line: dict[SourceLine, list[TracedWord]] = {}
    for word in held:
        by_line.setdefault(word.at[0][1], []).append(word)
    whole = sum(word.letters for word in held)
    pieces: list[_Piece] = []
    for line in sorted(by_line):
        letters = sum(word.letters for word in by_line[line])
        if pieces and _left_out(by_line[pieces[-1].hi], by_line[line], beyond) <= whole:
            pieces[-1].hi = line
            pieces[-1].letters += letters
        else:
            pieces.append(_Piece(line, line, letters))
    return pieces


def _left_out(above: Sequence[TracedWord], below: Sequence[TracedWord], beyond: Sequence[TracedWord]) -> float:
    """How many letters above the box or below it are printed after the words of one line, `above`, and before those of
    the next, `below`, and came from a line between the two."""
    first, last = above[0].at[0][1], below[0].at[0][1]
    since, until = max(map(_seat, above)), min(map(_seat, below))
    return sum(word.letters for word in beyond if first < word.at[0][1] < last and since < _seat(word) < until)


def _seat(word: TracedWord) -> tuple[float, float]:
    """The word's place in the order the page was put out in."""
    return (0, 0.0) if word.came is None else word.came.seat


def is_number(word: OnPage) -> bool:
    """Whether a word's text is a number as pages are counted by: digits, a Roman number, or signs alone."""
    small = word.text.lower()
    is_roman = word.text in (small, small.upper()) and _ROMAN.fullmatch(small) is not None
    return is_roman or _NUMBER.fullmatch(word.text) is not None


def sides(words: Sequence[OnPage], x0: float, y0: float, x1: float, y1: float) -> Iterator[Side]:
    """Where each word of a page is to a box: held at its middle height, so that a box holds the lines it is drawn around
    and not the next one, whose edge it cuts. Of a box that holds no word so, a point or a stroke, the words it touches
    are held."""
    across = [word.left < x1 and x0 < word.right for word in words]
    middle = [y0 <= (word.top + word.bottom) / 2 <= y1 for word in words]
    if not any(one and other for one, other in zip(across, middle, strict=True)):
        across = [one or word.left <= x0 <= word.right for one, word in zip(across, words, strict=True)]
        middle = [word.top <= y1 and y0 <= word.bottom for word in words]
    for one, other in zip(across, middle, strict=True):
        yield "held" if one and other else "level" if other else "beyond"
