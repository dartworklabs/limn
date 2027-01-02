"""Which source lines a box on a page is on, from a line map that says how each line was found (Held.how).

Pure: the marks that the box is on in, the answer out. A map that does not say how, such as the one of a Word document or
of an earlier limn-typst, is not read here (limn.builds.queries.LineMapGeometry.hit)."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Literal, NamedTuple, NewType, TypeAlias

from limn.platform.text import SourceLine

SourceFile = NewType("SourceFile", str)  # a source of the build, relative to its root
Place: TypeAlias = tuple[SourceFile, SourceLine]
Rect: TypeAlias = tuple[float, float, float, float]  # x, y, width, height as fractions of the page

# How the helper found the line of a mark: the line writes the text; it writes it in a string or a text that another
# line prints; its expression prints text that no line was seen to write, such as a number; the text has no place of its
# own, and the line is that of the text beside it.
How: TypeAlias = Literal["written", "handed", "called", "beside"]

ROW_SHARE = 0.35  # how much of the lower of two heights a box must share with a row to be on it
NEAR = 8  # lines this close are one place, whatever stands between them
SCATTERED = 0.25  # the least share of the box's letters that one place must have for an answer
WORD = 3  # letters: fewer may be the number of an item or a heading, which its text gives a place
NO_LETTERS = 0.01  # what an image or a sign counts for against letters

Piece: TypeAlias = tuple[SourceFile, SourceLine, SourceLine]  # the first and the last line of a range
# How many letters the lines between two lines of a file print, in the whole document.
PrintedBetween: TypeAlias = Callable[[SourceFile, SourceLine, SourceLine], float]


class Held(NamedTuple):
    """A mark that a box is on. letters: how many of its letters are in the box (letters_in), of `whole` in all. other:
    the line that prints the text this one writes, or that writes what this one prints."""

    file: SourceFile
    line: SourceLine
    how: How
    letters: float
    whole: float
    other: Place | None

    @property
    def place(self) -> Place:
        """The line the mark's text comes from."""
        return self.file, self.line


class LinesAtBox(NamedTuple):
    """The box is on lines lo..hi of file. share: how much of its letters come from there, 1.0 when no other line is
    known to have written any and 0.0 when only the text beside them does. also: a line of the same file that wrote some
    and is left out."""

    file: SourceFile
    lo: SourceLine
    hi: SourceLine
    share: float
    also: SourceLine | None


def letters_in(rect: Rect, whole: float, box: Rect) -> float | None:
    """How many of a mark's letters a box holds, None when it is not on the mark: a row it only grazes is none. An image
    counts for next to nothing, but for something."""
    x, y, w, h = box
    left, top, width, height = rect
    dx = min(x + w, left + width) - max(x, left)
    dy = min(y + h, top + height) - max(y, top)
    if not ((dx > 0 or w == dx == 0) and (dy > 0 or h == dy == 0) and dy >= min(height, h) * ROW_SHARE):
        return None
    return max(whole * (1.0 if w == 0 else dx / width), NO_LETTERS)


def lines_at_box(marks: Sequence[Held], printed_between: PrintedBetween) -> LinesAtBox | None:
    """The one place that most of the letters of the marks a box is on come from, or None when it is on no line or on too
    many.

    The lines of the held marks fall into pieces (_pieces), and the piece with the most letters is the answer. A mark
    of another line belongs to the piece when its other line stands there: the paragraph that says `#plant` holds the
    plant's name, wherever that is written. Text of a line that belongs to no such place is left out of the answer, and
    share and also say so. A marker or a number that has no place of its own (beside) never
    decides, and the number that a template prints before a heading is not missed."""
    held = _taken(marks)
    if not held:
        return None
    placed = [h for h in held if h.how != "beside"] or held
    weights = _weights(placed)
    file, lo, hi = max(_pieces(weights, printed_between), key=lambda piece: (_weight(weights, piece), -piece[1]))
    left = [h for h in placed if not _within(h, file, lo, hi)]
    while left:
        lo, hi = _reached(file, lo, hi, left)
        glue = {h.other for h in placed if h not in left}
        still = [h for h in left if not _within(h, file, lo, hi) and not (h.how == "called" and h.place in glue)]
        if len(still) == len(left):
            break
        left = still
    missed = [h for h in left if h.letters >= 0.5 and not (h.how == "called" and h.whole < WORD)]
    total = sum(h.letters for h in placed)
    share = 1.0 if not missed else 1 - sum(h.letters for h in missed) / total
    if share < SCATTERED:
        return None
    if all(h.how == "beside" for h in placed) and total >= WORD:
        share = 0.0
    far = [h.line for h in missed if h.file == file]
    also = min(far, key=lambda line: min(abs(line - lo), abs(line - hi)), default=None)
    return LinesAtBox(file, lo, hi, share, also)


def _weights(placed: Sequence[Held]) -> dict[Place, float]:
    """How many letters each line has a claim to. What the box holds is often one thing said by two lines, and only one of
    them is the place: a name printed by a paragraph that is held too is the paragraph's, and a line that only passes on
    a string (`#section.at(1)`) gives way to the string's own, when that is another line. Signs claim nothing beside
    letters. Never empty when a mark is placed."""
    out: dict[Place, float] = defaultdict(float)
    for h in placed:
        out[h.place] += h.letters
    for h in placed:
        if h.how == "called" and h.other in out and h.other != h.place:
            out[h.place] -= h.letters
            out[h.other] += h.letters
    writes = {h.place for h in placed if h.how != "called" and h.letters >= 0.5}
    handed: dict[Place, float] = defaultdict(float)
    for h in placed:
        if h.how == "handed" and h.other is not None and h.other != h.place:
            handed[h.other] += h.letters
    passing = {p for p, letters in handed.items() if p not in writes and letters >= SCATTERED * out.get(p, 0.0)}
    kept = {place: letters for place, letters in out.items() if place not in passing} or out
    heavy = {place: letters for place, letters in kept.items() if letters >= 0.5}
    return heavy or kept


def _taken(marks: Sequence[Held]) -> Sequence[Held]:
    """The marks without those the box takes less than half a letter of, when it holds others."""
    if not any(h.letters >= 1 for h in marks):
        return marks
    return [h for h in marks if h.letters >= 0.5 or h.whole == 0]


def _pieces(weights: Mapping[Place, float], printed_between: PrintedBetween) -> list[Piece]:
    """The held lines of each file as ranges. Two lines far apart are one range unless the lines between them print more
    outside the box than the box holds: then the box is on two places, as one across two columns is."""
    by_file: dict[SourceFile, list[SourceLine]] = defaultdict(list)
    for name, line in weights:
        by_file[name].append(line)
    total = sum(weights.values())
    out: list[Piece] = []
    for name, lines in by_file.items():
        lines.sort()
        first = last = lines[0]
        for line in lines[1:]:
            if line - last > NEAR and printed_between(name, last, line) > total:
                out.append((name, first, last))
                first = line
            last = line
        out.append((name, first, last))
    return out


def _weight(weights: Mapping[Place, float], piece: Piece) -> float:
    """How many of the box's letters come from a piece."""
    name, lo, hi = piece
    return sum(w for (file, line), w in weights.items() if file == name and lo <= line <= hi)


def _within(held: Held, file: SourceFile, lo: SourceLine, hi: SourceLine) -> bool:
    """Whether a mark has to do with a line of lo..hi: its text comes from there, or is printed from there."""
    return any(place is not None and place[0] == file and lo <= place[1] <= hi for place in (held.place, held.other))


def _reached(file: SourceFile, lo: SourceLine, hi: SourceLine, left: Iterable[Held]) -> tuple[SourceLine, SourceLine]:
    """lo..hi with the near lines that print a mark written elsewhere: a paragraph's last line may be `#plant` alone."""
    for name, line in sorted({h.other for h in left if h.other is not None and h.place != h.other}):
        if name == file and lo - NEAR <= line <= hi + NEAR and not lo <= line <= hi:
            lo, hi = min(lo, line), max(hi, line)
    return lo, hi
