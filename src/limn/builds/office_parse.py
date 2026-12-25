"""What rhwp and LibreOffice say about a printed document, turned into the line map of its paragraphs.

rhwp gives the layout of a HWP document: each printed line with the place of its paragraph. A Word document is printed
twice, once with every paragraph in a colour of its own, and pdftohtml reads the colours back; a line that the two
copies do not print at the same height is not trusted. Either way a line is kept only when its text is found in the
paragraph it names, so a disagreement of two programs becomes a line without a paragraph and never a pin on the wrong
one. Where a field or a bound content control writes some of a Word paragraph's text the colour decides alone:
LibreOffice works a date or a page number out again, and prints the document's title as it is now. So it does for the
other lines of a paragraph once one of them reads as the paragraph does.
"""

import html
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, TypeAlias

from limn.builds.source_parse import is_list, is_object
from limn.builds.typst_parse import Mark
from limn.platform.docx_colours import number_of
from limn.platform.paragraph_parts import Box, Caption, Cell, Inside, Note, Paragraph, Place
from limn.platform.values import is_finite_num, is_int

LABEL_MAX = 12  # the characters of a number or bullet the program printed before the paragraph's own text
MISSES_FREE = 5  # lines without a paragraph that no document is refused for
MISSES_SHARE = 0.05
BANDS = 400  # in the height of a page: two of them are less than a line of small print, also on Word's largest page
TREE_DEPTH = 256

Rect: TypeAlias = tuple[float, float, float, float]
_load: Callable[[bytes], object] = json.loads
_NOT_WORD = re.compile(r"\W+")
_SIGNS = re.compile(r"[^\w\s]+")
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
    return any(_label(*forms) is not None for forms in zip(printed, paragraph, strict=True))


def _label(printed: Form, paragraph: Form, placed: bool = False) -> int | None:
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
    label = _label(printed.plain, paragraph.plain)
    if label is None:
        return None
    return (0 if label else whole.find(said)) + len(said) - label


def is_whole(printed: Form, paragraph: Form) -> bool:
    """Whether the line prints all of the paragraph, with or without a label in front."""
    label = _label(printed, paragraph)
    return bool(paragraph.letters) and label is not None and len(printed.letters) - label == len(paragraph.letters)


def _box(x: float, y: float, w: float, h: float, width: float, height: float) -> Rect | None:
    """The part of a box that lies on its page, in fractions of the page, or None when nothing does."""
    left, top = round(max(0.0, x / width), 6), round(max(0.0, y / height), 6)
    right, bottom = round(min(1.0, (x + w) / width), 6), round(min(1.0, (y + h) / height), 6)
    if right <= left or bottom <= top:
        return None
    return left, top, round(right - left, 6), round(bottom - top, 6)


# ---------------------------------------------------------------- HWP


class _Node(NamedTuple):
    """A node of the layout on the way down: where the paragraphs in it are, None when the layout does not say. bare is
    the cell it stands in when the table of that cell is not in the layout."""

    node: Mapping[str, object]
    holder: Place | None
    loose: bool
    depth: int
    bare: Cell | None = None


@dataclass
class HwpPlaces:
    """The paragraphs of a HWP document, found by the place a printed line names."""

    paragraphs: Sequence[Paragraph]
    _keys: dict[int, Key] = field(default_factory=dict)
    _exact: dict[Place, list[int]] = field(default_factory=dict)
    _near: dict[Place, list[int]] = field(default_factory=dict)
    _under: dict[Place, list[int]] = field(default_factory=dict)
    _loose: dict[int, list[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Index the paragraphs."""
        for index, paragraph in enumerate(self.paragraphs):
            place = paragraph.place
            self._exact.setdefault(place, []).append(index)
            self._near.setdefault(_any_control(place), []).append(index)
            self._under.setdefault(_any_paragraph(place), []).append(index)
            if any(type(step.part) in (Box, Note, Caption) for step in place.inside):
                self._loose.setdefault(place.section, []).append(index)

    def _key(self, index: int) -> Key:
        """The paragraph's text as belongs compares it."""
        if index not in self._keys:
            self._keys[index] = key_of(self.paragraphs[index].text)
        return self._keys[index]

    def reached(self, number: int, printed: Key, start: int | None = None) -> int | None:
        """How far into the paragraph the line reaches (see reach)."""
        return reach(printed, self._key(number - 1), start)

    def printed_out(self, number: int, reached: int) -> bool:
        """Whether nothing of the paragraph is left to print after `reached` letters."""
        return reached >= len(self._key(number - 1).plain.letters)

    def at(self, place: Place, printed: Key) -> int | None:
        """The number of the paragraph at place that holds the printed text. A control counted differently by the two
        programs still leaves the cell, so the one paragraph that fits without the control's number will do. So will the
        one in a table or a caption that stands in the same cell, wherever in it."""
        for index in self._exact.get(place, ()):
            forms = zip(printed, self._key(index), strict=True)
            if any(_label(*form, placed=True) is not None for form in forms):
                return index + 1
        for among in (self._near.get(_any_control(place), ()), self._under.get(_any_paragraph(place), ())):
            if (number := self._only(among, printed)) is not None:
                return number
        return None

    def loose(self, section: int, printed: Key, done: int | None) -> int | None:
        """The number of the one paragraph in a box, a note or a caption of the section that holds the text, or of the
        one that reads so when several hold it. done is a paragraph that is printed to its end already."""
        among = [index for index in self._loose.get(section, ()) if index + 1 != done]
        return self._only(among, printed, or_whole=True)

    def continues(self, number: int, printed: Key) -> bool:
        """Whether the text can also be part of the paragraph the line before it belongs to."""
        return belongs(printed, self._key(number - 1))

    def _only(self, among: Sequence[int], printed: Key, or_whole: bool = False) -> int | None:
        """The number of the one of these paragraphs that holds the text, or None when none or several do; with
        or_whole, of the one that reads so when several hold it. The plain form is asked only when no paragraph holds
        the text as it is written: beside one that reads ① another can read 1, and in the plain form both read 1."""
        for form in range(len(printed)):
            labels = {index: _label(printed[form], self._key(index)[form]) for index in among}
            least = min((label for label in labels.values() if label is not None), default=None)
            held = [index for index, label in labels.items() if label is not None and label == least]
            if or_whole and len(held) > 1:
                whole = [index for index in held if is_whole(printed[form], self._key(index)[form])]
                return whole[0] + 1 if len(whole) == 1 else None
            if held:
                return held[0] + 1 if len(held) == 1 else None
        return None


def _any_control(place: Place) -> Place:
    """The place without the numbers of its controls."""
    return Place(place.section, place.para, tuple(Inside(0, step.part, step.para) for step in place.inside))


def _any_paragraph(place: Place) -> Place:
    """The place without the numbers of its controls and without the paragraph of a cell that the last one hangs on. The
    layout counts the lines of a caption and not its paragraphs, so these go as well."""
    *outer, last = _any_control(place).inside or [None]
    if last is None:
        return place
    if type(last.part) is Caption:
        last = Inside(place.inside[-1].control if not outer else 0, last.part, 0)
    if outer:
        outer[-1] = Inside(0, outer[-1].part, 0)
    return Place(place.section, place.para, (*outer, last))


def page_sections(raw: bytes) -> list[int]:
    """The section each page begins in, from `rhwp dump-pages --json`. Raises ValueError."""
    data = _load(raw)
    pages = data.get("pages") if is_object(data) else None
    if not is_list(pages) or not pages:
        raise ValueError("rhwp gave no pages")
    out: list[int] = []
    for page in pages:
        section = page.get("section") if is_object(page) else None
        if not is_int(section) or section < 0:
            raise ValueError("rhwp gave a page without a section")
        out.append(section)
    return out


def map_hwp(name: str, paragraphs: Sequence[Paragraph], sections: Sequence[int], trees: Iterable[bytes]) -> MapResult:
    """The line map of the HWP file `name`: trees are the pages of `rhwp export-render-tree` in order. Raises
    ValueError for output of another form."""
    places = HwpPlaces(paragraphs)
    marks: list[Mark] = []
    missed = 0
    for page, (section, raw) in enumerate(zip(sections, trees, strict=True), 1):
        # the paragraph of the line above and how far it is printed, when neither line names its place
        before: tuple[int, int] | None = None
        for line in _hwp_lines(page, _load(raw)):
            printed = key_of(line.printed.text)
            follows = before if line.place is None else None
            number = reached = None
            if follows is not None and (reached := places.reached(follows[0], printed, follows[1])) is not None:
                number = follows[0]
            # a line of dots has no letters to say how far the paragraph is printed
            out = follows is not None and bool(printed.plain.letters) and places.printed_out(*follows)
            if number is None:
                number = _number(places, section, line, printed, follows[0] if follows is not None and out else None)
            if number is None and follows is not None and not out and places.continues(follows[0], printed):
                number, reached = follows
            if number is None or line.place is not None:
                before = None
            else:
                before = number, places.reached(number, printed) or 0 if reached is None else reached
            if number is None:
                missed += 1
            else:
                marks.append(Mark(name, number, page, line.printed.rect))
    return MapResult(marks, len(marks), missed)


class _Line(NamedTuple):
    """A printed line of a HWP page: the place it names, with section 0, or None when the layout names none."""

    printed: Printed
    place: Place | None


def _number(places: HwpPlaces, section: int, line: _Line, printed: Key, done: int | None) -> int | None:
    """The number of the paragraph a printed line belongs to. A section can end in the middle of a page, so the next
    one is asked too. done: see HwpPlaces.loose."""
    for near in (section, section + 1):
        if line.place is not None:
            number = places.at(Place(near, line.place.para, line.place.inside), printed)
        else:
            number = places.loose(near, printed, done)
        if number is not None:
            return number
    return None


def _hwp_lines(page: int, tree: object) -> Iterator[_Line]:
    """The printed lines of one page that hold text, without its header and footer."""
    if not is_object(tree):
        raise ValueError("rhwp gave no layout")
    _, _, width, height = _bbox(tree)
    if width <= 0 or height <= 0:
        raise ValueError("rhwp gave a page without a size")
    waiting = [_Node(tree, None, False, 0)]
    while waiting:
        node, holder, loose, depth, bare = waiting.pop()
        kind = node.get("type")
        if kind in ("Header", "Footer"):
            continue
        if depth > TREE_DEPTH:
            raise ValueError("rhwp gave a layout that nests too deep")
        if kind == "TextLine":
            line = _hwp_line(page, node, holder, loose or bare is not None, width, height)
            if line is not None:
                yield line
        if kind in ("TextBox", "FootnoteArea"):
            holder, loose, bare = None, True, None
        elif kind == "Table":
            para, control = node.get("pi"), node.get("ci")
            if is_int(para) and is_int(control):
                # the cells below fill in which part of the control they are
                holder = _inside(holder, para, control, bare)
            else:
                holder, loose = None, True
            bare = None
        elif kind == "Cell":
            row, col = node.get("row"), node.get("col")
            if is_int(row) and is_int(col):
                if holder is not None and holder.inside:
                    last = Inside(holder.inside[-1].control, Cell(row, col), 0)
                    holder = Place(0, holder.para, (*holder.inside[:-1], last))
                elif not loose:
                    bare = Cell(row, col)
        children = node.get("children")
        if is_list(children):
            waiting += [
                _Node(child, holder, loose, depth + 1, bare) for child in reversed(children) if is_object(child)
            ]


def _inside(holder: Place | None, para: int, control: int, bare: Cell | None) -> Place:
    """The first cell of the table that is `control` of paragraph `para` of holder, None for the body itself. rhwp
    leaves out a table of one cell that only holds another table, and gives the inner one its numbers: then bare is
    that cell, and which paragraph of it the inner table hangs on is not known."""
    place = Place(0, para) if holder is None else _at(holder, para)
    first = Inside(control, Cell(0, 0), 0)
    steps = (first,) if bare is None else (Inside(control, bare, 0), Inside(0, Cell(0, 0), 0))
    return Place(0, place.para, (*place.inside, *steps))


def _at(holder: Place, para: int) -> Place:
    """Paragraph number `para` of the row of paragraphs that holder stands in."""
    last = holder.inside[-1]
    return Place(0, holder.para, (*holder.inside[:-1], Inside(last.control, last.part, para)))


def _hwp_line(
    page: int, node: Mapping[str, object], holder: Place | None, loose: bool, width: float, height: float
) -> _Line | None:
    """A line node as a printed line, or None for one that prints no text."""
    runs = node.get("children")
    pieces = [
        run
        for run in (runs if is_list(runs) else [])
        if is_object(run) and run.get("type") == "TextRun" and _said(run).strip()
    ]
    if not pieces:
        return None
    _, top, _, tall = _bbox(node)
    boxes = [_bbox(run) for run in pieces]
    left, right = min(x for x, _, _, _ in boxes), max(x + w for x, _, w, _ in boxes)
    rect = _box(left, top, right - left, tall, width, height)
    if rect is None:
        return None
    printed = Printed(page, rect, "".join(_said(run) for run in pieces))
    para, owner = node.get("pi"), node.get("captionOwner")
    if is_object(owner):
        anchor, control = owner.get("paraIdx"), owner.get("controlIdx")
        if is_int(anchor) and is_int(control) and is_int(para):
            caption = Inside(control, Caption(), para)
            if holder is not None:  # in a cell the numbers of the owner are those of the cell's own table
                return _Line(printed, Place(0, holder.para, (*holder.inside, caption)))
            return _Line(printed, Place(0, anchor, (caption,)))
        return _Line(printed, None)
    if loose or not is_int(para):
        return _Line(printed, None)
    return _Line(printed, Place(0, para) if holder is None else _at(holder, para))


def _said(run: Mapping[str, object]) -> str:
    """The text of a run."""
    text = run.get("text")
    return text if isinstance(text, str) else ""


def _bbox(node: Mapping[str, object]) -> Rect:
    """A node's box in pixels. Raises ValueError without one."""
    box = node.get("bbox")
    if not is_object(box):
        raise ValueError("rhwp gave a node without a box")
    x, y, w, h = box.get("x"), box.get("y"), box.get("w"), box.get("h")
    if not (is_finite_num(x) and is_finite_num(y) and is_finite_num(w) and is_finite_num(h)):
        raise ValueError("rhwp gave a box that is no box")
    return float(x), float(y), float(w), float(h)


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


def coloured_pieces(raw: bytes) -> tuple[int, list[ColouredPiece]]:
    """The number of pages and the pieces with text in what `pdftohtml -xml` wrote. It can hold characters XML does not
    allow, so it is read line by line and not as XML. Raises ValueError for output of another form."""
    colours: dict[str, int] = {}
    pieces: list[ColouredPiece] = []
    page, width, height = 0, 0.0, 0.0
    for found in _XML.finditer(raw.decode("utf-8", "replace")):
        if found["page"] is not None:
            page, width, height = int(found["page"]), float(found["wide"]), float(found["tall"])
            if width <= 0 or height <= 0:
                raise ValueError("pdftohtml gave a page without a size")
        elif found["font"] is not None:
            colours[found["font"]] = number_of(int(found["colour"], 16)) or 0
        elif page:
            text = _as_read(html.unescape(_TAG.sub("", found["text"])))
            box = (float(found["left"]), float(found["top"]), float(found["width"]), float(found["height"]))
            rect = _box(*box, width, height)
            if text.strip() and rect is not None and found["use"] in colours:
                pieces.append(ColouredPiece(Printed(page, rect, text), colours[found["use"]]))
    if not page:
        raise ValueError("pdftohtml gave no pages")
    return page, pieces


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
    the author chose and that is a paragraph's by chance has no such piece."""
    numbered = [(printed, number) for printed, number in pieces if 1 <= number <= len(paragraphs)]
    # what a field prints can differ between the copies, such as the time or the name of the file
    moved = _moved((printed for printed, number in numbered if not paragraphs[number - 1].worked_out), shown)
    keys: dict[int, Key] = {}
    trusted = {number for _, number in numbered if paragraphs[number - 1].worked_out}
    for printed, number in numbered:
        if number not in trusted:
            if number not in keys:
                keys[number] = key_of(paragraphs[number - 1].text)
            if belongs(key_of(printed.text), keys[number]):
                trusted.add(number)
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
