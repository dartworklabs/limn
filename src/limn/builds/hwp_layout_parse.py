"""What rhwp says about a printed HWP document, turned into the line map of its paragraphs.

rhwp gives the layout: each printed line with the place of its paragraph. A line is kept only when its text is found in
the paragraph it names (limn.builds.office_parse), so a disagreement of the two programs becomes a line without a
paragraph and never a pin on the wrong one.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, TypeVar

from limn.builds.office_parse import (
    Key,
    MapResult,
    Printed,
    Rect,
    belongs,
    box_on_page,
    is_whole,
    key_of,
    label_in,
    load_json,
    reach,
)
from limn.builds.typst_parse import Mark
from limn.platform.json_parse import is_list, is_object
from limn.platform.paragraph_parts import Box, Caption, Cell, Inside, Note, Paragraph, Place
from limn.platform.values import is_finite_num, is_int

TREE_DEPTH = 256
FROM_THE_END = 1 << 63  # rhwp writes a paragraph that the body does not count as a number down from 2^64
NOTES_END = (1 << 64) - 2001
T = TypeVar("T")


class _Node(NamedTuple):
    """A node of the layout on the way down: where the paragraphs in it are, None when the layout does not say. bare is
    the cell it stands in when the table of that cell is not in the layout, ring the text box or the notes around it."""

    node: Mapping[str, object]
    holder: Place | None
    loose: bool
    depth: int
    bare: Cell | None = None
    ring: "_Ring | None" = None


@dataclass
class _Row:
    """Paragraphs by their places, all counted from the same holder: the body, or one text box. nth numbers the text
    boxes of the document that have text, from 0 in file order, and is -1 for any other row. size is how many characters
    a box has, without spaces."""

    exact: dict[Place, list[int]] = field(default_factory=dict)
    near: dict[Place, list[int]] = field(default_factory=dict)
    under: dict[Place, list[int]] = field(default_factory=dict)
    nth: int = -1
    size: int = 0

    def add(self, place: Place, index: int) -> None:
        """Add the paragraph with this index."""
        self.exact.setdefault(place, []).append(index)
        self.near.setdefault(_any_control(place), []).append(index)
        self.under.setdefault(_any_paragraph(place), []).append(index)


class Letters:
    """Paragraphs by the letters that stand side by side in them. A document made from a PDF has a text box for every word,
    so a line is compared only with the paragraphs that have the letters it ends with."""

    def __init__(self) -> None:
        """Begin without a paragraph."""
        self._all: list[int] = []
        self._with: dict[tuple[int, str], list[int]] = {}

    def add(self, index: int, key: Key) -> None:
        """Add the paragraph with this index, behind those before it in the file."""
        self._all.append(index)
        for nth, (letters, _) in enumerate(key):
            parts = {letters[at : at + 2] for at in range(len(letters) - 1)}.union(letters)
            if len(letters) < 2:
                parts.add(" " + letters)
            for part in parts:
                self._with.setdefault((nth, part), []).append(index)

    def holders(self, printed: Key) -> Sequence[int]:
        """The paragraphs in file order that can hold the line, placed or not: all for which label_in finds it, and
        others. It asks for the two last letters of the line, or for a paragraph of one letter or none behind a
        label."""
        found: set[int] = set()
        for nth, form in enumerate(printed):
            if not form.letters:
                return self._all
            parts = [form.letters[-2:], " " + form.letters[-1]]
            if not form.solid.isalpha():
                parts.append(" ")
            for part in parts:
                found.update(self._with.get((nth, part), ()))
        return sorted(found)


class Held(NamedTuple):
    """A text box that holds a printed one: its number among those of the document, and the number of the paragraph of
    each printed line."""

    nth: int
    numbers: list[int]


class Holders(NamedTuple):
    """The text boxes that print the lines of a printed one and nothing else, by their numbers, and the likeliest of
    them."""

    whole: Mapping[int, Held]
    likely: list[Held]


class Around(NamedTuple):
    """What the page says about a line that names no place in the body: the kind of holder it is printed in, the number
    of its paragraph in there, and the first and the last paragraph of the body on the page. None is not known."""

    part: type[Box] | type[Note] | None = None
    para: int | None = None
    body: tuple[int, int] | None = None


@dataclass
class HwpPlaces:
    """The paragraphs of a HWP document, found by the place a printed line names."""

    paragraphs: Sequence[Paragraph]
    _keys: dict[int, Key] = field(default_factory=dict)
    _all: _Row = field(default_factory=_Row)
    _rows: list[_Row] = field(default_factory=list)
    _around: dict[int, list[_Row]] = field(default_factory=dict)  # the text boxes a paragraph stands in
    _letters: dict[int, Letters] = field(default_factory=dict)  # of the paragraphs in _loose, by section
    _asked: dict[tuple[int, tuple[tuple[Place, Key], ...]], Holders] = field(default_factory=dict)
    _loose: dict[int, list[int]] = field(default_factory=dict)
    _endnotes: dict[int, list[int]] = field(default_factory=dict)
    _counts: Counter[int] = field(default_factory=Counter)

    def __post_init__(self) -> None:
        """Index the paragraphs."""
        boxes: dict[Place, _Row] = {}
        for index, paragraph in enumerate(self.paragraphs):
            place = paragraph.place
            self._all.add(place, index)
            if not place.inside:
                self._counts[place.section] += 1
            if any(type(step.part) in (Box, Note, Caption) for step in place.inside):
                self._loose.setdefault(place.section, []).append(index)
            if len(place.inside) == 1 and place.inside[0].part == Note(at_end=True):
                self._endnotes.setdefault(place.section, []).append(index)
            for depth, step in enumerate(place.inside):
                if type(step.part) is Box:
                    box = Place(place.section, place.para, (*place.inside[:depth], Inside(step.control, step.part, 0)))
                    row = boxes.setdefault(box, _Row())
                    row.add(Place(0, step.para, place.inside[depth + 1 :]), index)
                    row.size += len("".join(paragraph.text.split()))
                    self._around.setdefault(index, []).append(row)
        for row in boxes.values():
            if row.size:
                row.nth = len(self._rows)
                self._rows.append(row)

    @property
    def box_count(self) -> int:
        """How many text boxes with text the document has."""
        return len(self._rows)

    def _key(self, index: int) -> Key:
        """The paragraph's text as belongs compares it."""
        if index not in self._keys:
            self._keys[index] = key_of(self.paragraphs[index].text)
        return self._keys[index]

    def count(self, section: int) -> int:
        """How many paragraphs the body of the section has."""
        return self._counts[section]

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
        return self._at(self._all, place, printed)

    def _at(self, row: _Row, place: Place, printed: Key) -> int | None:
        """What at says, for a place that is counted as those of the row are."""
        for index in row.exact.get(place, ()):
            if self._fits(index, printed):
                return index + 1
        for among in (row.near.get(_any_control(place), ()), row.under.get(_any_paragraph(place), ())):
            if (number := self._only(among, printed)) is not None:
                return number
        return None

    def _fits(self, index: int, printed: Key) -> bool:
        """Whether a line that names this paragraph holds its text."""
        return any(label_in(*form, placed=True) is not None for form in zip(printed, self._key(index), strict=True))

    def endnote(self, section: int, nth: int, printed: Key) -> int | None:
        """The number of the nth paragraph, from 0, in the endnotes of the section if it holds the text."""
        notes = self._endnotes.get(section, ())
        return notes[nth] + 1 if nth < len(notes) and self._fits(notes[nth], printed) else None

    def _holders(self, section: int, printed: Key) -> Sequence[int]:
        """The paragraphs in the boxes, notes and captions of the section that can hold the line (see Letters)."""
        if section not in self._letters:
            self._letters[section] = letters = Letters()
            for index in self._loose.get(section, ()):
                letters.add(index, self._key(index))
        return self._letters[section].holders(printed)

    def boxes(self, section: int, lines: Sequence[tuple[Place, Key]]) -> Holders:
        """The text boxes that print the lines of one printed box where each line says it stands, the places counted
        from the box: those of the section, or of the next one when the section has none that holds them. Of these the
        likeliest are written as the lines are, and then say no more."""
        asked = section, tuple(lines)
        if asked not in self._asked:
            held = self._boxes(section, lines) or self._boxes(section + 1, lines)
            size = sum(len(printed.written.solid) for _, printed in lines)
            # a box is on one page, all of it
            whole = {box.nth: box for box in held if size >= self._rows[box.nth].size}
            likely = [box for box in _some(held, lambda box: self._written(box, lines)) if box.nth in whole]
            likely = _some(likely, lambda box: self._rows[box.nth].size == size)
            self._asked[asked] = Holders(whole, likely)
        return self._asked[asked]

    def _boxes(self, section: int, lines: Sequence[tuple[Place, Key]]) -> list[Held]:
        """The text boxes of the section that hold every one of the lines."""
        among = min((self._holders(section, printed) for _, printed in lines), key=len)
        rows = {row.nth: row for index in among for row in self._around.get(index, ()) if row.nth >= 0}
        held: list[Held] = []
        for nth in sorted(rows):
            numbers: list[int] = []
            for place, printed in lines:
                number = self._at(rows[nth], place, printed)
                if number is None:
                    break
                numbers.append(number)
            else:
                held.append(Held(nth, numbers))
        return held

    def best(self, likely: list[Held], body: tuple[int, int] | None) -> Held | None:
        """The one of the likeliest boxes, or of those that hang on a paragraph of the page when there are several. None
        when that does not leave one."""
        if len(likely) > 1:
            likely = _some(likely, lambda box: _on_page(self.paragraphs[box.numbers[0] - 1].place, body))
        return likely[0] if len(likely) == 1 else None

    def _written(self, box: Held, lines: Sequence[tuple[Place, Key]]) -> bool:
        """Whether the box holds the lines as they are written."""
        forms = zip(box.numbers, lines, strict=True)
        return all(key.written.solid in self._key(number - 1).written.solid for number, (_, key) in forms)

    def loose(self, section: int, printed: Key, done: int | None, around: Around) -> int | None:
        """The number of the one paragraph in a box, a note or a caption of the section that holds the text, or of the
        one that reads so when several hold it. done is a paragraph that is printed to its end already."""
        among = [index for index in self._holders(section, printed) if index + 1 != done]
        if around.part is not None:
            among = [
                i for i in among if any(type(step.part) is around.part for step in self.paragraphs[i].place.inside)
            ]
        return self._only(among, printed, around)

    def continues(self, number: int, printed: Key) -> bool:
        """Whether the text can also be part of the paragraph the line before it belongs to."""
        return belongs(printed, self._key(number - 1))

    def _only(self, among: Sequence[int], printed: Key, around: Around | None = None) -> int | None:
        """The number of the one of these paragraphs that holds the text, or None when none or several do; with
        around, of the one that reads so when several hold it, or of the one that stands as around says. The plain form
        is asked only when no paragraph holds the text as it is written: beside one that reads ① another can read 1, and
        in the plain form both read 1."""
        for nth in range(len(printed)):
            forms = {index: self._key(index)[nth] for index in among}
            labels = {index: label_in(printed[nth], form) for index, form in forms.items()}
            least = min((label for label in labels.values() if label is not None), default=None)
            held = [index for index, label in labels.items() if label is not None and label == least]
            if around is not None and len(held) > 1:
                whole = {index for index in held if is_whole(printed[nth], forms[index])}
                held = _some(held, whole.__contains__)
                held = _some(held, lambda index: self.paragraphs[index].place.inside[-1].para == around.para)
                held = _some(held, lambda index: _on_page(self.paragraphs[index].place, around.body))
            if held:
                return held[0] + 1 if len(held) == 1 else None
        return None


def _some(held: list[T], fits: Callable[[T], bool]) -> list[T]:
    """Those that fit, or all when none does."""
    return [one for one in held if fits(one)] or held


def _on_page(place: Place, body: tuple[int, int] | None) -> bool:
    """Whether the paragraph of the body that the place hangs on is on the page."""
    return body is not None and body[0] <= place.para <= body[1]


def _any_control(place: Place) -> Place:
    """The place without the numbers of its controls."""
    return Place(place.section, place.para, tuple(Inside(0, step.part, step.para) for step in place.inside))


def _any_paragraph(place: Place) -> Place:
    """The place without the numbers of its controls and without the paragraph of a cell that the last one hangs on. The
    layout counts the lines of a caption and not its paragraphs, so these go as well."""
    if not place.inside:
        return place
    *outer, last = _any_control(place).inside
    if type(last.part) is Caption:
        last = Inside(0 if outer else place.inside[-1].control, last.part, 0)
    if outer:
        outer[-1] = Inside(0, outer[-1].part, 0)
    return Place(place.section, place.para, (*outer, last))


def page_sections(raw: bytes) -> list[int]:
    """The section each page begins in, from `rhwp dump-pages --json`. Raises ValueError."""
    data = load_json(raw)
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
    pages: list[_Page] = []
    for number, (section, raw) in enumerate(zip(sections, trees, strict=True), 1):
        lines, body = _hwp_page(number, _load_page(raw))
        # a page that another section can end or begin on says nothing about the paragraphs of either
        whole = all(near == section for near in sections[number : number + 1])
        of_body = [para for para in body if para < places.count(section)] if whole else []
        keys = [key_of(line.printed.text) for line in lines]
        pages.append(_Page(section, lines, keys, (min(of_body), max(of_body)) if of_body else None))
    boxed = _boxed(places, pages)
    marks: list[Mark] = []
    missed = 0
    for nth, page in enumerate(pages):
        for line, number in zip(page.lines, _numbers(places, page, boxed.get(nth, {})), strict=True):
            if number is None:
                missed += 1
            else:
                marks.append(Mark(name, number, line.printed.page, line.printed.rect))
    return MapResult(marks, len(marks), missed)


class _Ring(NamedTuple):
    """A text box or the notes of a page: its number among those of the page, and which of the two it is."""

    nth: int
    part: type[Box] | type[Note]


class _Line(NamedTuple):
    """A printed line of a HWP page: the place it names, with section 0, or None when the layout names none. The place
    is counted from the ring when the line is printed in one, else from the body."""

    printed: Printed
    place: Place | None
    ring: _Ring | None


class _Page(NamedTuple):
    """The printed lines of a page with the keys of their texts, the section it begins in, and the first and the last
    paragraph of the body on it, None when that is not known."""

    section: int
    lines: Sequence[_Line]
    keys: Sequence[Key]
    body: tuple[int, int] | None


class _Shown(NamedTuple):
    """A printed text box: the index of its page, the indexes of its lines there, and the boxes that hold them."""

    page: int
    lines: list[int]
    held: Holders


def _numbers(places: HwpPlaces, page: _Page, boxed: Mapping[int, int]) -> list[int | None]:
    """The number of the paragraph each printed line of a page belongs to, None for a line without one. boxed has the
    numbers that are known already, by the index of the line."""
    out: list[int | None] = []
    # the paragraph of the line above and how far it is printed, when neither line names its place
    before: tuple[int, int] | None = None
    for nth, (line, printed) in enumerate(zip(page.lines, page.keys, strict=True)):
        placed = line.ring is None and line.place is not None
        follows = None if placed else before
        number = boxed.get(nth)
        reached = None
        if number is None:
            if follows is not None and (reached := places.reached(follows[0], printed, follows[1])) is not None:
                number = follows[0]
            # a line of dots has no letters to say how far the paragraph is printed
            done = follows is not None and bool(printed.plain.letters) and places.printed_out(*follows)
            if number is None:
                number = _number(places, page, line, printed, follows[0] if follows is not None and done else None)
            if number is None and follows is not None and not done and places.continues(follows[0], printed):
                number, reached = follows
        if number is None or placed:
            before = None
        else:
            before = number, places.reached(number, printed) or 0 if reached is None else reached
        out.append(number)
    return out


def _boxed(places: HwpPlaces, pages: Sequence[_Page]) -> dict[int, dict[int, int]]:
    """The numbers of the lines in text boxes that are found by all lines of the box together: by the index of the page
    and that of the line."""
    shown: list[_Shown] = []
    for nth, page in enumerate(pages):
        boxes: dict[_Ring, list[int]] = {}
        for index, line in enumerate(page.lines):
            if line.ring is not None and line.ring.part is Box and line.place is not None:
                boxes.setdefault(line.ring, []).append(index)
        for lines in boxes.values():
            said = [(place, page.keys[index]) for index in lines if (place := page.lines[index].place) is not None]
            shown.append(_Shown(nth, lines, places.boxes(page.section, said)))
    found = [places.best(one.held.likely, pages[one.page].body) for one in shown]
    out: dict[int, dict[int, int]] = {}
    for one, box in zip(shown, _in_order(shown, found, places.box_count), strict=True):
        if box is not None:
            out.setdefault(one.page, {}).update(zip(one.lines, box.numbers, strict=True))
    return out


def _in_order(shown: Sequence[_Shown], found: Sequence[Held | None], count: int) -> list[Held | None]:
    """The boxes that are found, and those between two of them that are printed as the file has them: as many, in the
    same order, each with the text of its own. A document made from a PDF has a box for every word, so many read the
    same."""
    out = list(found)
    known = [(-1, -1), *((at, box.nth) for at, box in enumerate(found) if box is not None), (len(shown), count)]
    for (start, first), (end, last) in zip(known, known[1:], strict=False):
        if end - start == last - first:
            between = [shown[at].held.whole.get(first + at - start) for at in range(start + 1, end)]
            if all(box is not None for box in between):
                out[start + 1 : end] = between
    return out


def _number(places: HwpPlaces, page: _Page, line: _Line, printed: Key, done: int | None) -> int | None:
    """The number of the paragraph a printed line belongs to. A section can end in the middle of a page, so the next
    one is asked too. done: see HwpPlaces.loose."""
    para = None if line.place is None or line.place.inside else line.place.para
    for near in (page.section, page.section + 1):
        if line.ring is None and line.place is not None:
            number = places.at(Place(near, line.place.para, line.place.inside), printed)
            if number is None and para is not None and para >= places.count(near):
                # rhwp counts the paragraphs of the endnotes on behind those of the body
                number = places.endnote(near, para - places.count(near), printed)
        else:
            around = Around(None if line.ring is None else line.ring.part, para, page.body)
            number = places.loose(near, printed, done, around)
        if number is not None:
            return number
    return None


def _load_page(raw: bytes) -> Mapping[str, object]:
    """The layout of a page. Raises ValueError."""
    tree = load_json(raw)
    if not is_object(tree):
        raise ValueError("rhwp gave no layout")
    return tree


def _hwp_page(page: int, tree: Mapping[str, object]) -> tuple[list[_Line], list[int]]:
    """The printed lines of one page that hold text, without its header, its footer and its master page, and the numbers
    of the paragraphs of the body on it."""
    _, _, width, height = _bbox(tree)
    if width <= 0 or height <= 0:
        raise ValueError("rhwp gave a page without a size")
    lines: list[_Line] = []
    body: list[int] = []
    rings = 0
    waiting = [_Node(tree, None, False, 0)]
    while waiting:
        node, holder, loose, depth, bare, ring = waiting.pop()
        kind = node.get("type")
        if kind in ("Header", "Footer"):
            continue
        if depth > TREE_DEPTH:
            raise ValueError("rhwp gave a layout that nests too deep")
        para = node.get("pi")
        if ring is None and holder is None and not loose and bare is None and is_int(para):
            if para >= FROM_THE_END and kind == "TextLine":
                continue  # the text of a master page
            body.append(para)
        if kind == "TextLine":
            line = _hwp_line(page, node, holder, loose or bare is not None, ring, width, height)
            if line is not None:
                lines.append(line)
        if kind in ("TextBox", "FootnoteArea"):
            rings += 1
            holder, loose, bare, ring = None, False, None, _Ring(rings, Box if kind == "TextBox" else Note)
        elif kind == "Table":
            control = node.get("ci")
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
                _Node(child, holder, loose, depth + 1, bare, ring) for child in reversed(children) if is_object(child)
            ]
    return lines, body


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
    page: int,
    node: Mapping[str, object],
    holder: Place | None,
    loose: bool,
    ring: _Ring | None,
    width: float,
    height: float,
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
    rect = box_on_page(left, top, right - left, tall, width, height)
    if rect is None:
        return None
    printed = Printed(page, rect, "".join(_said(run) for run in pieces))
    para, owner = node.get("pi"), node.get("captionOwner")
    if is_object(owner):
        anchor, control = owner.get("paraIdx"), owner.get("controlIdx")
        if ring is None and is_int(anchor) and is_int(control) and is_int(para):
            caption = Inside(control, Caption(), para)
            if holder is not None:  # in a cell the numbers of the owner are those of the cell's own table
                return _Line(printed, Place(0, holder.para, (*holder.inside, caption)), None)
            return _Line(printed, Place(0, anchor, (caption,)), None)
        return _Line(printed, None, ring)
    if loose or not is_int(para):
        return _Line(printed, None, ring)
    if ring is not None and ring.part is Note and para >= FROM_THE_END:
        para = NOTES_END - para  # rhwp counts the paragraphs of a note down from there
        if para < 0:
            return _Line(printed, None, ring)
    return _Line(printed, Place(0, para) if holder is None else _at(holder, para), ring)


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
