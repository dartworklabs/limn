"""Which lines a box on a page is on, from where each word of the page came from (limn.platform.printed_lines).

A box is answered with one range of one file. The range holds every line a word of the box surely came from, and at
least one line of each word that may have come from several. Where the box is on two places of the text - it reaches over
both columns of the page - the range is that of the place more of its words are on, and the other place is named.
docs/adr/0107-lines-by-reading-order.md.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NewType, TypeAlias

from limn.platform.page_nodes import OnPage, WordLines
from limn.platform.tex_order import ReadingOrder
from limn.platform.text import SourceLine

_NUMBER = re.compile(r"[\W\d_]+|\W*(?:[ivxlc]+|[IVXLC]+)\W*")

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
        return len(self.at) == 1 and (self.is_read or not self.number)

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
    """The box is on lines lo..hi of an input: each word it holds came from there. also: the first line of another place
    of the input that it holds words of, None when there is none. shares: the lines of its words, one by one."""

    input: InputNumber
    lo: SourceLine
    hi: SourceLine
    also: SourceLine | None
    shares: tuple[Share, ...]


@dataclass(frozen=True, slots=True)
class AmongLines:
    """What the box holds was read from lines lo..hi of an input, and its text does not tell from which: a formula's
    signs, a number TeX counted, an image's words."""

    input: InputNumber
    lo: SourceLine
    hi: SourceLine
    shares: tuple[Share, ...]


@dataclass(frozen=True, slots=True)
class CalledOn:
    """The box holds the text of macros alone, which lines lo..hi of an input call."""

    input: InputNumber
    lo: SourceLine
    hi: SourceLine
    shares: tuple[Share, ...]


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
    if not any(word.is_read for word, _ in mine):
        every = [line for _, lines in mine for line in lines]
        called = all(word.came is not None and word.came.how == "called" for word, _ in mine)
        return (CalledOn if called else AmongLines)(here, min(every), max(every), shares)
    text = _Text(here, order)
    beyond = [word for word in words if word.side == "beyond" and word.is_read and word.at[0][0] == here]
    pieces = _pieces([word for word, _ in mine if word.is_sure], beyond)
    for word, lines in mine:
        piece, line = min(((piece, line) for piece in pieces for line in lines), key=lambda pair: pair[0].off(pair[1]))
        near = text.adjoins if word.is_read or not word.number else text.is_next
        if near(line, piece.lo) or near(piece.hi, line):
            piece.lo, piece.hi = min(piece.lo, line), max(piece.hi, line)
    best, *others = sorted(pieces, key=lambda piece: -piece.letters)
    if all(word.came is not None and word.came.how != "written" for word, _ in mine):
        return CalledOn(here, best.lo, best.hi, shares)
    return OnLines(here, best.lo, best.hi, others[0].lo if others else None, shares)


@dataclass(frozen=True, slots=True)
class _Text:
    """The lines of one input in the order they are read."""

    input: InputNumber
    order: ReadingOrder

    def adjoins(self, above: SourceLine, below: SourceLine) -> bool:
        """Whether nothing that prints is read between two lines."""
        last, first = self.order.last(self.input, above), self.order.first(self.input, below)
        return last is not None and first is not None and not any(self.order.prints[last + 1 : first])

    def is_next(self, above: SourceLine, below: SourceLine) -> bool:
        """Whether two lines are one, or nothing but blank lines and comments stands between them."""
        lines = self.order.source.files.get(self.input, ())[above : below - 1]
        return above <= below and all(not line.strip() or line.lstrip().startswith("%") for line in lines)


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
    return _NUMBER.fullmatch(word.text) is not None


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
