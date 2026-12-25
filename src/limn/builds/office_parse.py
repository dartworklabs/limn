"""What LibreOffice says about a printed Word document, turned into the line map of its paragraphs, and what a map of
any office document needs: how a printed line is compared with a paragraph. limn.builds.hwp_layout_parse reads what rhwp
says about a HWP document.

A Word document is printed twice, once with every paragraph in a colour of its own, and pdftohtml reads the colours
back; a line that the two copies do not print at the same height is not trusted. A line is kept only when its text is
found in the paragraph it names, so a disagreement of two programs becomes a line without a paragraph and never a pin
on the wrong one. Where a field or a bound content control writes some of a Word paragraph's text the colour decides alone:
LibreOffice works a date or a page number out again, and prints the document's title as it is now. So it does for the
other lines of a paragraph once one of them reads as the paragraph does.
"""

import html
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import NamedTuple, TypeAlias

from limn.builds.typst_parse import Mark
from limn.platform.docx_colours import number_of
from limn.platform.paragraph_parts import Paragraph

LABEL_MAX = 12  # the characters of a number or bullet the program printed before the paragraph's own text
MISSES_FREE = 5  # lines without a paragraph that no document is refused for
MISSES_SHARE = 0.05
BANDS = 400  # in the height of a page: two of them are less than a line of small print, also on Word's largest page

LETTERS_ABOVE = 0.78  # the share of a line's height that lies above the line its letters stand on, in most fonts

Rect: TypeAlias = tuple[float, float, float, float]
load_json: Callable[[bytes], object] = json.loads
# An underscore is a sign here: a line to fill in is often a tab that prints as a row of them.
_NOT_WORD = re.compile(r"[\W_]+")
_SIGNS = re.compile(r"(?:[^\w\s]|_)+")
# Python before 3.14 sorts a row of combining signs in a time that grows with the square of its length. A joiner that
# prints nothing, put behind every thirty, ends the row (the Stream-Safe Text Format of Unicode's UAX #15). The two
# letters are Japanese sound marks, which become such signs when they are taken apart.
_ROW = re.compile("(?:[^\\w\\s]|[\uff9e\uff9f]){30}")
_JOINER = "\u034f"
_BLANK = re.compile(r"[\s\u034f]+")
# What a number or a bullet has: a digit, or nothing but one letter or a Roman number.
_NUMBERED = re.compile(r"\d|^(?:\w|[ivxlcdmIVXLCDM]+)$")
_LAM_ALEF = re.compile("[\u0622\u0623\u0625\u0627\u0644]{2,}")  # Arabic letters that are printed as one sign


class Printed(NamedTuple):
    """One printed line or piece of one: its page, from 1, its box in page fractions, and its text."""

    page: int
    rect: Rect
    text: str


@dataclass(frozen=True)
class MapResult:
    """The marks of a document, and how many of its printed lines have a paragraph's text and how many do not."""

    marks: list[Mark]
    found: int
    missed: int

    @property
    def fits(self) -> bool:
        """Whether the two programs agree on the document well enough to publish the map."""
        if self.missed <= MISSES_FREE:
            return self.found > 0 or self.missed == 0
        return self.missed <= (self.found + self.missed) * MISSES_SHARE


class Form(NamedTuple):
    """One form of a text: its letters and digits, and all of it but the spaces."""

    letters: str
    solid: str


class Key(NamedTuple):
    """A text as it is compared: the way it is written, and the way two programs can be expected to agree on it."""

    written: Form
    plain: Form


def key_of(text: str) -> Key:
    """The key of a text. In its plain form capitals, joined letters (the one character for f and i) and letters written in parts are a
    matter of the style, the font or the keyboard, so they count as the plain letters. So does the order of the two
    letters in an Arabic ligature, which a PDF does not keep, also where a vowel sign stands between them."""
    written = Form(_NOT_WORD.sub("", text), _BLANK.sub("", text))
    text = unicodedata.normalize("NFKC", _ROW.sub(r"\g<0>" + _JOINER, text)).casefold()
    words = _LAM_ALEF.sub(lambda found: "".join(sorted(found[0])), _SIGNS.sub("", text))
    return Key(written, Form(_BLANK.sub("", words), _BLANK.sub("", text)))


def belongs(printed: Key, paragraph: Key) -> bool:
    """Whether a printed line is part of a paragraph, in either form: a letter at the end of a line can read otherwise
    beside the one that follows it in the paragraph."""
    return any(label_in(*forms) is not None for forms in zip(printed, paragraph, strict=True))


def label_in(printed: Form, paragraph: Form, placed: bool = False) -> int | None:
    """How many letters a program printed in front of the paragraph's own text on this line, or None when the line is no
    part of the paragraph in this form. Letters and digits decide where there are any; a full stop that was printed as a
    piece of its own is looked for as it is.

    Only the line a paragraph begins with has a number or a bullet in front, so behind one the text is that of the
    beginning, two letters of it or more, and what stands in front looks like one. When the layout names the paragraph
    (placed), other text in front is passed over too, such as the reading of a word, and a paragraph with one letter or
    none can stand behind a number."""
    said, whole = printed.letters, paragraph.letters
    if not said:
        return 0 if printed.solid in paragraph.solid else None
    if said in whole:
        return 0
    if placed and len(whole) < 2:
        if not whole and printed.solid.isalpha():
            return None  # a letter alone is a text of its own rather than the number of an empty paragraph
        label = said[: len(said) - len(whole)]
        fits = printed.solid.endswith(paragraph.solid) and said.endswith(whole) and len(label) <= LABEL_MAX
        return len(label) if fits and _NUMBERED.search(label) else None
    cuts = range(1, min(LABEL_MAX, len(said) - 2) + 1)
    if placed:
        return next((cut for cut in cuts if said[cut:] in whole), None)
    return next((cut for cut in cuts if whole.startswith(said[cut:]) and _NUMBERED.search(said[:cut])), None)


def reach(printed: Key, paragraph: Key, start: int | None = None) -> int | None:
    """How many letters of the paragraph's plain form are printed up to the end of this line, or None when it is not in
    them. With start, the line has to go on right behind that many."""
    said, whole = printed.plain.letters, paragraph.plain.letters
    if start is not None:
        return start + len(said) if said and whole.startswith(said, start) else None
    label = label_in(printed.plain, paragraph.plain)
    if label is None:
        return None
    return (0 if label else whole.find(said)) + len(said) - label


def is_whole(printed: Form, paragraph: Form) -> bool:
    """Whether the line prints all of the paragraph, with or without a label in front."""
    label = label_in(printed, paragraph)
    return bool(paragraph.letters) and label is not None and len(printed.letters) - label == len(paragraph.letters)


def box_on_page(x: float, y: float, w: float, h: float, width: float, height: float) -> Rect | None:
    """The part of a box that lies on its page, in fractions of the page, or None when nothing does."""
    left, top = round(max(0.0, x / width), 6), round(max(0.0, y / height), 6)
    right, bottom = round(min(1.0, (x + w) / width), 6), round(min(1.0, (y + h) / height), 6)
    if right <= left or bottom <= top:
        return None
    return left, top, round(right - left, 6), round(bottom - top, 6)


# ---------------------------------------------------------------- Word


class ColouredPiece(NamedTuple):
    """A printed piece of the marked copy and the paragraph its colour names, 0 for none."""

    printed: Printed
    number: int


_NUMBER = r"-?\d{1,7}(?:\.\d{1,9})?"
_XML = re.compile(
    r'<page number="(?P<page>\d{1,6})"[^>]*? height="(?P<tall>%s)" width="(?P<wide>%s)"'
    r'|<fontspec id="(?P<font>\d{1,9})"[^>]*? color="#(?P<colour>[0-9a-fA-F]{6})"'
    r'|<text top="(?P<top>%s)" left="(?P<left>%s)" width="(?P<width>%s)" height="(?P<height>%s)"'
    r' font="(?P<use>\d{1,9})">(?P<text>.*?)</text>' % ((_NUMBER,) * 6),
    re.DOTALL,
)
_TAG = re.compile(r"<[^>]*>")


class _Piece(NamedTuple):
    """A piece as pdftohtml writes it: its box in the units of its page, its text, and the paragraph its colour names."""

    page: int
    left: float
    top: float
    width: float
    height: float
    text: str
    number: int


def coloured_pieces(raw: bytes) -> tuple[int, list[ColouredPiece]]:
    """The number of pages and the pieces with text in what `pdftohtml -xml` wrote. It can hold characters XML does not
    allow, so it is read line by line and not as XML. Raises ValueError for output of another form."""
    colours: dict[str, int] = {}
    sizes: dict[int, tuple[float, float]] = {}
    found: list[_Piece] = []
    page = 0
    for item in _XML.finditer(raw.decode("utf-8", "replace")):
        if item["page"] is not None:
            page = int(item["page"])
            sizes[page] = float(item["wide"]), float(item["tall"])
            if min(sizes[page]) <= 0:
                raise ValueError("pdftohtml gave a page without a size")
        elif item["font"] is not None:
            colours[item["font"]] = number_of(int(item["colour"], 16)) or 0
        elif page and item["use"] in colours:
            left, top, width, height = (float(item[name]) for name in ("left", "top", "width", "height"))
            text = _as_read(html.unescape(_TAG.sub("", item["text"])))
            found.append(_Piece(page, left, top, width, height, text, colours[item["use"]]))
    if not page:
        raise ValueError("pdftohtml gave no pages")
    pieces: list[ColouredPiece] = []
    for flat, group in groupby(found, lambda one: one.width != 0):
        for one in group if flat else (one for line in _turned_lines(group) for one in _upright(line)):
            rect = box_on_page(one.left, one.top, one.width, one.height, *sizes[one.page])
            if one.text.strip() and rect is not None:
                pieces.append(ColouredPiece(Printed(one.page, rect, one.text), one.number))
    return page, pieces


def _turned_lines(pieces: Iterable[_Piece]) -> list[list[_Piece]]:
    """Pieces without a width by the line of turned text they make: they share their place from the left, and each
    begins where the one before it ends, further down the page or further up."""
    lines: list[list[_Piece]] = []
    for one in pieces:
        if lines:
            line = lines[-1]
            last, step = line[-1], one.top - line[-1].top
            on = len(line) == 1 or step * (last.top - line[-2].top) > 0
            if (one.page, one.left) == (last.page, last.left) and on and 0 < abs(step) <= last.height * len(last.text):
                line.append(one)
                continue
        lines.append([one])
    return lines


def _upright(line: Sequence[_Piece]) -> list[_Piece]:
    """The pieces of one line of text that is turned by 90 degrees, with the boxes they are printed in, those of one
    colour in a row as one. pdftohtml gives such a piece no width: left is where the letters stand on their line, and
    top is where the piece begins less the height of its letters above that line, measured down the page although the
    letters lie on their side. Which way the text goes, down or up, only a second piece says."""
    if len(line) == 1 and not any(letter.isalnum() for letter in line[0].text):
        return []  # a sign without a width, which is not turned
    steps = [after.top - one.top for one, after in zip(line, line[1:], strict=False)]
    way = 0 if not steps else 1 if steps[0] > 0 else -1
    # a piece that goes down is as much longer than one letter is high as its letters but the last one take
    sizes = [
        one.height - max(0, step) * (1 - 1 / max(1, len(one.text))) for one, step in zip(line, steps, strict=False)
    ]
    size = max(1.0, min([*sizes, line[-1].height]))
    above = LETTERS_ABOVE * size
    left = line[0].left - {1: size - above, 0: size / 2, -1: above}[way]
    out: list[_Piece] = []
    start = 0
    for number, group in groupby(line, lambda one: one.number):
        part = list(group)
        start += len(part)
        begin = part[0].top + above - (0 if way else size / 2)
        end = line[start].top + above if start < len(line) else part[-1].top + above + (way or 1) * size / 2
        text = "".join(one.text for one in part)
        out.append(_Piece(part[0].page, left, min(begin, end), size, abs(end - begin), text, number))
    return out


def _as_read(text: str) -> str:
    """The text of a piece in the order it is read. pdftohtml writes the letters from the left as they lie on the page
    and begins a new piece where the direction turns, so a piece of Hebrew or Arabic is written backwards."""
    return text[::-1] if any(unicodedata.bidirectional(letter) in ("R", "AL") for letter in text) else text


def _height(printed: Printed) -> tuple[int, int]:
    """The page of a piece and the band of it that the middle of the piece lies in."""
    return printed.page, int((printed.rect[1] + printed.rect[3] / 2) * BANDS)


def _moved(pieces: Iterable[Printed], shown: Iterable[Printed]) -> set[tuple[int, int]]:
    """The heights at which one of these pieces has a letter more than what is shown there. Letters are counted by the
    line and not by the piece, because a line is cut into other pieces where its colours are others. A neighbouring
    band counts as well: bold letters in a piece move its middle a little. What is shown counts in every band between
    the quarters of its height: pdftohtml makes one piece of a list's number and of the cell beside it that stands a
    little lower, when they have one colour."""
    letters: list[Counter[str]] = []
    there: dict[tuple[int, int], list[int]] = {}
    for printed in shown:
        top, tall = printed.rect[1], printed.rect[3]
        for band in range(int((top + tall / 4) * BANDS), int((top + tall * 3 / 4) * BANDS) + 1):
            there.setdefault((printed.page, band), []).append(len(letters))
        letters.append(Counter(key_of(printed.text).plain.solid))
    moved: set[tuple[int, int]] = set()
    for printed in pieces:
        page, band = _height(printed)
        near = {index for at in (band - 1, band, band + 1) for index in there.get((page, at), ())}
        said = Counter(key_of(printed.text).plain.solid)
        if any(count > sum(letters[index][letter] for index in near) for letter, count in said.items()):
            moved.add((page, band))
    return moved


def map_word(
    name: str, paragraphs: Sequence[Paragraph], pieces: Iterable[ColouredPiece], shown: Iterable[Printed]
) -> MapResult:
    """The line map of the Word file `name` from the pieces of its marked copy and those of the pages people see. A
    piece without a paragraph belongs to a header, a footer, a chart or a list's number and counts as nothing. A line
    that people see at another place than the marked copy has it counts as one without a paragraph.

    A piece whose text is not the paragraph's belongs to it all the same when another in that colour reads as the
    paragraph does: a PDF gives the letters of an Arabic or Hebrew line in no order to rely on, with others for the
    strokes that lengthen a word, and the number of a note or the sound beside a sign is not in the text. A colour that
    the author chose and that is a paragraph's by chance has no such piece, nor does all that is printed in it read as a
    paragraph with hidden words (_threads)."""
    numbered = [(printed, number) for printed, number in pieces if 1 <= number <= len(paragraphs)]
    # what a field prints can differ between the copies, such as the time or the name of the file
    moved = _moved((printed for printed, number in numbered if not paragraphs[number - 1].worked_out), shown)
    keys: dict[int, Key] = {}
    trusted = {number for _, number in numbered if paragraphs[number - 1].worked_out}
    for printed, number in numbered:
        if number not in trusted:
            if number not in keys:
                keys[number] = key_of(paragraphs[number - 1].text)
            if belongs(key_of(printed.text), keys[number]) or _is_leader(printed.text, paragraphs[number - 1].text):
                trusted.add(number)
    said: dict[int, list[str]] = {}
    for printed, number in numbered:
        if number not in trusted:
            said.setdefault(number, []).append(printed.text)
    trusted |= {number for number, texts in said.items() if _threads(key_of("".join(texts)), keys[number])}
    marks: list[Mark] = []
    found = missed = 0
    for printed, number in numbered:
        if number not in trusted or _height(printed) in moved:
            missed += 1
            continue
        found += 1
        joined = _joined(marks[-1], number, printed) if marks else None
        if joined is None:
            marks.append(Mark(name, number, printed.page, printed.rect))
        else:
            marks[-1] = joined
    return MapResult(marks, found, missed)


def _is_leader(printed: str, paragraph: str) -> bool:
    """Whether the line is a row of one sign and the paragraph has only blanks, one of which can be a tab that prints as
    such a row."""
    return bool(paragraph) and not paragraph.strip() and len(printed.strip()) > 1 and len(set(printed.strip())) == 1


def _threads(printed: Key, paragraph: Key) -> bool:
    """Whether all that is printed is the paragraph with some letters left out or more put between: hidden words are in
    the file and not on the page, and the form of a sign that only a newer Word knows is the other way round. Either the
    shorter is the beginning and the end of the longer, or it has at least half of the longer's letters in their order."""
    short, long = sorted((printed.plain.letters, paragraph.plain.letters), key=len)
    if len(short) < 4:
        return False
    if _alike(short, long) + _alike(short[::-1], long[::-1]) >= len(short):
        return True
    rest = iter(long)
    return 2 * len(short) >= len(long) and all(letter in rest for letter in short)


def _alike(short: str, long: str) -> int:
    """How many letters the two begin with alike."""
    return next((n for n, (one, other) in enumerate(zip(short, long, strict=False)) if one != other), len(short))


def _joined(last: Mark, number: int, printed: Printed) -> Mark | None:
    """The last mark grown by the next piece when both are of one line of one paragraph, else None: a line is cut into
    pieces where its font changes."""
    if (last.line, last.page) != (number, printed.page):
        return None
    x, y, w, h = last.rect
    left, top, width, height = printed.rect
    shared = min(y + h, top + height) - max(y, top)
    if shared < 0.5 * min(h, height) or left < x + w - 0.01 or left > x + w + 0.05:
        return None
    # a mark that is thinner than what may overlap can hold a piece behind it that begins and ends before it
    x0, y0, x1, y1 = min(x, left), min(y, top), max(x + w, left + width), max(y + h, top + height)
    return Mark(last.file, number, last.page, (x0, y0, round(x1 - x0, 6), round(y1 - y0, 6)))


def encode_map(result: MapResult, pages: int) -> str:
    """The map in the form typst_parse.parse reads."""
    marks = [[m.file, m.line, m.page, *m.rect] for m in result.marks]
    return json.dumps({"version": 1, "pages": pages, "marks": marks}, ensure_ascii=False, separators=(",", ":"))
