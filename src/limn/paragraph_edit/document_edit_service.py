"""A document file's bytes and one change -> the bytes of the changed file, or why it cannot be changed.

The result is read again before it is given out: only the paragraph asked for may read otherwise, and every other one
stands where it did. So a mistake here, or a file no editor wrote, ends in a refusal and never in a damaged document.
"""

import zlib
from dataclasses import replace
from pathlib import PurePath

from limn.paragraph_edit.edit_values import (
    CannotChange,
    Count,
    DeleteParagraph,
    Edit,
    InsertParagraph,
    NoSuchParagraph,
    ParagraphNumber,
    ReadsOtherwise,
    Reason,
    Refusal,
    SetWording,
    Wording,
)
from limn.paragraph_edit.hangul_looks_service import hwp_looks, hwpx_looks
from limn.paragraph_edit.hwp_edit_parse import HwpBody
from limn.paragraph_edit.wording_rules import differing_middle
from limn.paragraph_edit.xml_edit_parse import (
    WORD,
    HwpxForm,
    WordForm,
    delete_paragraph,
    insert_paragraph,
    set_wording,
)
from limn.platform import docx_text, hwp_text, hwpx_text
from limn.platform.ole import MAGIC, Ole
from limn.platform.paragraph_parts import Inside, Meter, Paragraph, Place, Unreadable
from limn.platform.paragraphs import read_paragraphs
from limn.platform.xml_paragraphs import XmlParagraph
from limn.platform.zip_parts import Package


def edited(name: str, raw: bytes, edit: Edit) -> tuple[bytes, ParagraphNumber] | Refusal:
    """The bytes of the document `name` with the change made, and the number of the paragraph changed, added or taken
    out. Raises Unreadable for a document that cannot be read."""
    before = read_paragraphs(name, raw)
    if (refused := _refused(before, edit)) is not None:
        return refused
    wanted, at = _expected(before, edit)
    match _hwp(raw, before, edit) if raw[:8] == MAGIC else _zipped(name, raw, edit):
        case CannotChange() as unfit:
            return unfit
        case bytes() as out:
            pass
    try:
        after = read_paragraphs(name, out)
    except Unreadable as error:
        return CannotChange(Reason("the changed document could not be read again: %s" % error))
    if after != wanted:
        return CannotChange(Reason("the change would have touched other paragraphs too"))
    return out, ParagraphNumber(at + 1)


def _index(edit: Edit) -> int:
    """The index of the paragraph the change starts from."""
    match edit:
        case InsertParagraph(after=number) | SetWording(number=number) | DeleteParagraph(number=number):
            return number - 1


def _refused(before: list[Paragraph], edit: Edit) -> Refusal | None:
    """Why the document's paragraphs do not allow the change, or None."""
    index = _index(edit)
    if not 0 <= index < len(before):
        return NoSuchParagraph(Count(len(before)))
    now = before[index].text
    match edit:
        case SetWording(was=was) | DeleteParagraph(was=was) if was != now:
            return ReadsOtherwise(Wording(now))
        case SetWording(text=text) if text == now:
            return CannotChange(Reason("the paragraph already reads so"))
        case DeleteParagraph() if _neighbour(before, index, -1) is None and _neighbour(before, index, 1) is None:
            return CannotChange(Reason("it is the only paragraph of its page, cell or note: set its text to ''"))
        case SetWording() | InsertParagraph() | DeleteParagraph():
            return None


def _expected(before: list[Paragraph], edit: Edit) -> tuple[list[Paragraph], int]:
    """The paragraphs the changed document must have, and the index of the one the change is about."""
    index = _index(edit)
    at = before[index].place
    match edit:
        case SetWording(text=text):
            return [*before[:index], replace(before[index], text=text), *before[index + 1 :]], index
        case DeleteParagraph():
            return [replace(p, place=_shifted(p.place, at, -1)) for n, p in enumerate(before) if n != index], index
        case InsertParagraph(text=text):
            index += 1
            while index < len(before) and _stands_in(before[index].place, at):
                index += 1
            moved = [replace(p, place=_shifted(p.place, at, 1)) for p in before]
            return [*moved[:index], Paragraph(text, _numbered(at, _last(at) + 1)), *moved[index:]], index


def _steps(place: Place) -> tuple[tuple[object, ...], ...]:
    """The place as one step for each level, the paragraph's number last in each."""
    return (("", place.section, place.para), *((s.control, s.part, s.para) for s in place.inside))


def _last(place: Place) -> int:
    """The paragraph's number in its own row."""
    return place.inside[-1].para if place.inside else place.para


def _numbered(place: Place, number: int) -> Place:
    """The place in the same row with another number."""
    if not place.inside:
        return Place(place.section, number)
    last = place.inside[-1]
    return Place(place.section, place.para, (*place.inside[:-1], Inside(last.control, last.part, number)))


def _stands_in(place: Place, holder: Place) -> bool:
    """Whether the paragraph at place lies in a control of the one at holder."""
    depth = len(holder.inside)
    return len(place.inside) > depth and _cut_to(place, depth) == holder


def _cut_to(place: Place, depth: int) -> Place:
    """The paragraph `depth` levels inside the body that place lies in."""
    return Place(place.section, place.para, place.inside[:depth])


def _shifted(place: Place, changed: Place, by: int) -> Place:
    """Where a paragraph stands after one was put behind `changed`, or `changed` was taken out."""
    depth = len(changed.inside)
    if len(place.inside) < depth:
        return place
    level = _cut_to(place, depth)
    if _steps(level)[:-1] != _steps(changed)[:-1] or _row(level) != _row(changed) or _last(level) <= _last(changed):
        return place
    moved = _numbered(level, _last(level) + by)
    return Place(moved.section, moved.para, (*moved.inside, *place.inside[depth:]))


def _row(place: Place) -> tuple[object, ...]:
    """What the paragraphs of one row share on their own level."""
    return _steps(place)[-1][:-1]


def _neighbour(paragraphs: list[Paragraph], index: int, step: int) -> int | None:
    """The index of the next paragraph of the same row in the direction of step, or None."""
    wanted = _numbered(paragraphs[index].place, _last(paragraphs[index].place) + step)
    at = index + step
    while 0 <= at < len(paragraphs):
        if paragraphs[at].place == wanted:
            return at
        at += step
    return None


def _hwp(raw: bytes, before: list[Paragraph], edit: Edit) -> bytes | CannotChange:
    """A .hwp file with the change."""
    ole = Ole(raw)
    index = _index(edit)
    first = 0
    for section in hwp_text.read_sections(ole):
        if index < first + len(section.paragraphs):
            break
        first += len(section.paragraphs)
    else:
        raise Unreadable("the document changed while it was read")
    body = HwpBody(section)
    refused: CannotChange | None = None
    match edit:
        case SetWording(was=was, text=text):
            refused = body.set(index - first, differing_middle(was, text))
        case InsertParagraph(text=text):
            refused = body.insert(index - first, text, hwp_looks(ole, section.packed))
        case DeleteParagraph():
            above = _neighbour(before, index, -1)
            refused = body.delete(index - first, None if above is None else above - first)
    if refused is not None:
        return refused
    data = body.written()
    if section.packed:
        pack = zlib.compressobj(wbits=-15)
        data = pack.compress(data) + pack.flush()
    return ole.rewritten({section.stream: data})


def _zipped(name: str, raw: bytes, edit: Edit) -> bytes | CannotChange:
    """A .hwpx or .docx file with the change."""
    word = PurePath(name).suffix.lower() == ".docx"
    form: HwpxForm | WordForm = WORD if word else HwpxForm(hwpx_looks(raw))
    index = _index(edit)
    for part, paragraphs in docx_text.read_parts(raw) if word else hwpx_text.read_sections(raw):
        if index < len(paragraphs):
            match _in_part(form, part, paragraphs, index, edit):
                case CannotChange() as unfit:
                    return unfit
                case bytes() as changed:
                    return Package(raw, Meter()).rewritten({paragraphs[index].source: changed})
        index -= len(paragraphs)
    raise Unreadable("the document changed while it was read")


def _in_part(
    form: HwpxForm | WordForm, part: bytes, paragraphs: list[XmlParagraph], index: int, edit: Edit
) -> bytes | CannotChange:
    """The part with the change to its paragraph `index`."""
    paragraph = paragraphs[index]
    match edit:
        case SetWording(was=was, text=text):
            return set_wording(form, part, paragraph, differing_middle(was, text))
        case InsertParagraph(text=text):
            return insert_paragraph(form, part, paragraph, text)
        case DeleteParagraph():
            row = [other for other in paragraphs if other.row is paragraph.row]
            at = paragraph.number
            return delete_paragraph(form, part, paragraph, row[at - 1] if at else None, at == len(row) - 1)
