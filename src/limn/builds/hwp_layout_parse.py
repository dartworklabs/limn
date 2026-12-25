"""What rhwp says about a printed HWP document, turned into the line map of its paragraphs.

rhwp gives the layout: each printed line with the place of its paragraph. A line is kept only when its text is found in
the paragraph it names (limn.builds.office_parse), so a disagreement of the two programs becomes a line without a
paragraph and never a pin on the wrong one.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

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
from limn.builds.source_parse import is_list, is_object
from limn.builds.typst_parse import Mark
from limn.platform.paragraph_parts import Box, Caption, Cell, Inside, Note, Paragraph, Place
from limn.platform.values import is_finite_num, is_int

TREE_DEPTH = 256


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
            if any(label_in(*form, placed=True) is not None for form in forms):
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
            labels = {index: label_in(printed[form], self._key(index)[form]) for index in among}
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
    marks: list[Mark] = []
    missed = 0
    for page, (section, raw) in enumerate(zip(sections, trees, strict=True), 1):
        # the paragraph of the line above and how far it is printed, when neither line names its place
        before: tuple[int, int] | None = None
        for line in _hwp_lines(page, load_json(raw)):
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
    rect = box_on_page(left, top, right - left, tall, width, height)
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
