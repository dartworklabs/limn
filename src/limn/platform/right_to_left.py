"""Text that is read from right to left, Hebrew and Arabic script: the words of a page in the order they are read.

A PDF places letters, and `pdftotext -bbox` writes those of a word from the left, as they lie on the page: such a word
comes out backwards, and where a font sets each letter by itself, every letter as a word of its own. What a person reads,
and what the source says, is the other way round.
"""

import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from limn.platform.page_nodes import OnPage

# Hebrew, Arabic, Syriac and Thaana with the forms of their letters, and the scripts of the upper planes.
_LETTERS = "\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc\U00010800-\U00010fff\U0001e800-\U0001efff"
_LEFTWARD = re.compile(f"[{_LETTERS}]")
_FORMS = re.compile("[\ufb1d-\ufdff\ufe70-\ufefc]")  # a letter as it is drawn at the start, middle or end of a word
_MARKS = re.compile("[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")  # what turns the direction and prints nothing
_FACING = str.maketrans("()[]{}<>«»‹›", ")(][}{><»«›‹")
TOUCH = 0.12  # of a letter's height, how far apart two pieces of one word are at most
SPACE_MAX = 1.5  # the widest space within one text, in heights of a word: a wider one parts two columns or cells
LEVEL_SHARE = 0.5  # of a word's height, how far its middle may be from that of another of its row
NEXT_ROW = 3.0  # heights of a word from middle to middle, how far the rows are at most that a row stands between
NEXT_SAYS = 12  # letters, about two words: what a row next to another says of its direction at most
LEVELS_ASKED = 8  # levels there may be between two rows of a column, those of the columns beside it

# What a letter or a word is: read to the left, to the right, a number (which is read to the right), or neither.
_Way = Literal["left", "right", "number", "none"]


def has_leftward(text: str) -> bool:
    """Whether text holds a letter that is read from right to left."""
    return _LEFTWARD.search(text) is not None


def _letter_way(letter: str) -> _Way:
    """Which way a letter is read. A digit of any script stands in a number."""
    if letter.isdecimal():
        return "number"
    if has_leftward(letter):
        return "left"
    return "right" if letter.isalnum() else "none"


def _word_way(text: str) -> _Way:
    """Which way most letters of a word are read; "number" for one that has digits alone."""
    ways: list[_Way] = [_letter_way(letter) for letter in text]
    left, right = ways.count("left"), ways.count("right")
    if left or right:
        return "left" if left >= right else "right"
    return "number" if "number" in ways else "none"


def mixes_directions(texts: Iterable[str]) -> bool:
    """Whether some of the words are read to the left and some to the right."""
    ways = {_word_way(text) for text in texts}
    return "left" in ways and "right" in ways


def _runs(ways: Sequence[_Way], leftward: bool, one_number: bool) -> Iterator[tuple[int, int]]:
    """The stretches of a row, first and last number, that are read against its direction, leftward or not. Signs between
    two of its words belong to one. one_number: digits parted by signs are one number, as in "12.5"; two numbers beside
    each other in a text that is read to the left are not."""
    against = ("right", "number") if leftward else ("left",)
    first = last = -1
    for index, way in enumerate((*ways, "end")):
        if way in against:
            both_numbers = first >= 0 and leftward and not one_number and "right" not in ways[first : index + 1]
            if both_numbers:
                yield first, last
                first = -1
            first, last = first if first >= 0 else index, index
        elif first >= 0 and (way == "end" or way == ("left" if leftward else "right")):
            yield first, last
            first = -1


def _read_order(ways: Sequence[_Way], leftward: bool, *, one_number: bool) -> list[int]:
    """The numbers of what lies in a row from the left, in the order they are read."""
    order = list(range(len(ways)))
    for first, last in _runs(ways, leftward, one_number):
        order[first : last + 1] = reversed(order[first : last + 1])
    return order[::-1] if leftward else order


def as_read(text: str) -> str:
    """A word as it is read, from its letters as they lie on the page from the left. A number and a Latin word in it stay
    as they are, and a bracket faces the other way. A word without a letter of these scripts is answered as it is."""
    if not has_leftward(text):
        return text
    ways: list[_Way] = [_letter_way(letter) for letter in text]
    kept = {at for first, last in _runs(ways, True, True) for at in range(first, last + 1)}
    letters = (
        text[at] if at in kept else text[at].translate(_FACING) for at in _read_order(ways, True, one_number=True)
    )
    return plain("".join(letters))


def plain(text: str) -> str:
    """text with the letters a keyboard gives: a PDF may name a letter by the form it is drawn in, and pdftotext marks
    where the direction turns. A text without a letter read from right to left is answered as it is."""
    if not has_leftward(text):
        return text
    text = _MARKS.sub("", text)
    return _FORMS.sub(lambda form: unicodedata.normalize("NFKC", form.group()).replace(" ", ""), text)


@dataclass(frozen=True, slots=True)
class PrintedRow:
    """A row of words of a page, or the part of one up to a wide space: the words' numbers from the left, and whether it
    is read from the right."""

    words: tuple[int, ...]
    leftward: bool


def _levels(words: Sequence[OnPage]) -> Iterator[list[int]]:
    """The numbers of a page's words row by row, each from the left. Fonts of two scripts are not equally high, so the
    middles tell."""
    level: list[int] = []
    middle = height = 0.0
    for index in sorted(range(len(words)), key=lambda at: words[at].top + words[at].bottom):
        word = words[index]
        here, tall = (word.top + word.bottom) / 2, word.bottom - word.top
        if level and here - middle > LEVEL_SHARE * min(height, tall):
            yield sorted(level, key=lambda at: words[at].left)
            level = []
        if not level:
            middle, height = here, tall
        level.append(index)
    if level:
        yield sorted(level, key=lambda at: words[at].left)


def pieces_joined(words: Sequence[OnPage]) -> list[tuple[int, ...]]:
    """The words of a page, each by the numbers of its pieces from the left: LuaTeX sets every letter of such a script by
    itself, and pdftotext takes each for a word. Pieces touch, and one of two that do is of such a script. The words are in
    the order of their first pieces."""
    joined: list[list[int]] = []
    for level in _levels(words):
        before: OnPage | None = None
        for index in level:
            word = words[index]
            if (
                before is not None
                and word.left - before.right <= TOUCH * (word.bottom - word.top)
                and (has_leftward(before.text[-1:]) or has_leftward(word.text[:1]))
            ):
                joined[-1].append(index)
            else:
                joined.append([index])
            before = word
    return sorted((tuple(pieces) for pieces in joined), key=min)


def _parts(words: Sequence[OnPage], level: Sequence[int]) -> list[list[int]]:
    """A level of a page parted at its wide spaces, those between two columns or cells."""
    parts = [list(level[:1])]
    for before, index in zip(level, level[1:], strict=False):
        word = words[index]
        if word.left - words[before].right > SPACE_MAX * (word.bottom - word.top):
            parts.append([])
        parts[-1].append(index)
    return parts


def _next_to(
    words: Sequence[OnPage], levels: Sequence[Sequence[Sequence[int]]], number: int, part: Sequence[int]
) -> Iterator[Sequence[int]]:
    """The rows right above and right below a part of level `number` of a page: of each side the nearest that stands over
    or under it, and no further than the lines of one text are."""
    first = words[part[0]]
    left, right = first.left, max(words[at].right for at in part)
    middle, height = (first.top + first.bottom) / 2, first.bottom - first.top
    for beside in (
        reversed(levels[max(0, number - LEVELS_ASKED) : number]),
        iter(levels[number + 1 : number + 1 + LEVELS_ASKED]),
    ):
        over = (row for level in beside for row in level if words[row[0]].left < right and left < words[row[-1]].right)
        row = next(over, None)
        if row is not None and abs((words[row[0]].top + words[row[0]].bottom) / 2 - middle) <= NEXT_ROW * height:
            yield row


def printed_rows(words: Sequence[OnPage]) -> list[PrintedRow]:
    """The rows of a page's words. One is read from the right that has a word read so and none read to the right. One with
    both, a foreign name in a sentence, is a row of the text it stands in: the rows above and below say which way that is
    read, against the letters of the row itself, and where they do not, most of its letters or most of the page's."""
    ways: list[_Way] = [_word_way(word.text) for word in words]
    sizes = [len(word.text) for word in words]

    def leans(row: Iterable[int]) -> int:
        """How many more letters of a row are in words read to the left than in those read to the right."""
        return sum(sizes[at] * ((ways[at] == "left") - (ways[at] == "right")) for at in row)

    page_leans = leans(range(len(words)))
    levels = [_parts(words, level) for level in _levels(words)]

    def is_leftward(number: int, part: Sequence[int]) -> bool:
        """Whether a part of level `number` is read from the right."""
        if not any(ways[at] == "left" for at in part):
            return False
        own = leans(part)
        if all(ways[at] != "right" for at in part):
            return True
        beside = sum(max(-NEXT_SAYS, min(NEXT_SAYS, leans(row))) for row in _next_to(words, levels, number, part))
        return max(beside, beside + own) > 0 if beside else max(own, page_leans) > 0

    return [PrintedRow(tuple(part), is_leftward(number, part)) for number, level in enumerate(levels) for part in level]


def in_reading_order(words: Sequence[OnPage]) -> list[int]:
    """The numbers of a page's words in the order they are read, row by row as the words name the rows."""
    ways: list[_Way] = [_word_way(word.text) for word in words]
    order: list[tuple[int, list[int]]] = []
    for row in printed_rows(words):
        read = _read_order([ways[at] for at in row.words], row.leftward, one_number=False)
        order.append((min(row.words), [row.words[at] for at in read]))
    return [index for _, row in sorted(order) for index in row]


def turned_stretches(words: Sequence[OnPage], rows: Iterable[PrintedRow]) -> dict[int, tuple[float, float]]:
    """For each word that is read against its row's direction, by its number, the left and the right edge of the stretch
    of such words it stands in: a Latin name in a Hebrew sentence, a Hebrew one in an English sentence."""
    found: dict[int, tuple[float, float]] = {}
    for row in rows:
        ways: list[_Way] = [_word_way(words[at].text) for at in row.words]
        for first, last in _runs(ways, row.leftward, one_number=False):
            stretch = row.words[first : last + 1]
            edges = words[stretch[0]].left, max(words[at].right for at in stretch)
            found.update((at, edges) for at in stretch)
    return found
