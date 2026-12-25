"""One paragraph changed in the records of a .hwp section; the bytes of every other paragraph stay as they are.

A paragraph is a header record, then on the next level its text, the runs of character shapes, the lines as last laid
out and marked ranges, then the records of its controls. The laid-out lines of the changed paragraph and of those it
stands in are dropped: they no longer fit, and the word processor lays out a paragraph without them itself.
"""

import struct
from collections.abc import Sequence
from dataclasses import dataclass

from limn.paragraph_edit.edit_values import CannotChange, Reason, Splice, Wording
from limn.paragraph_edit.hangul_looks_parse import Looks
from limn.platform.hwp_text import (
    CONTROL,
    INLINE,
    LIST,
    PARA_HEADER,
    PARA_TEXT,
    HwpSection,
    Record,
    records,
    units_of,
    width,
)
from limn.platform.open_fields import OpenFields

SHAPES, LINES, RANGES = 68, 69, 70  # the records of a paragraph besides its text
OWN = (PARA_TEXT, SHAPES, LINES, RANGES)
LAST_OF_ROW = 0x80000000  # the bit of the header's length that marks the last paragraph of a row
END_MARK = 13
STYLE_AT = 10  # the byte of the header that says the paragraph's style
HIGHLIGHT = 2  # the kind of a marked range that only colours the text; a tracked change can be another
FIELD_BEGINS, FIELD_ENDS = 3, 4
ANCHORS = (1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23)  # the characters that have a control record each
# Form fields, links, bookmarks and memos: their text is the author's own
LINK = b"%hlk"
AUTHORS_FIELDS = (b"%clk", LINK, b"%bmk", b"%%me")
INSIDE = "it lies in a field or a tracked change, which would take the change with it"
CONTROL_BETWEEN = "a table, a picture, a note or a field lies within the changed words"


@dataclass
class _Paragraph:
    """The records of one paragraph: the header at `first`, its own records up to `own`, everything in it to `after`."""

    first: int
    own: int
    after: int


class HwpBody:
    """The records of one section, to be changed in one place."""

    def __init__(self, section: HwpSection) -> None:
        """Begin with the section as it is."""
        self._records: list[Record] = list(records(section.body))
        by_start = {record.at: index for index, record in enumerate(self._records)}
        self._headers: list[int] = [by_start[at] for at in section.headers]
        self._body: bytes = section.body
        self._changed: dict[int, bytes] = {}  # by the index of a record, what stands there instead
        self._before: dict[int, bytes] = {}  # by the index of a record, what is put in front of it

    def set(self, index: int, splice: Splice) -> CannotChange | None:
        """Change the characters of the section's paragraph `index` (from 0)."""
        found = self._paragraph(index)
        units = self._units(found.first)
        cut = _cut(units, splice, self._fields_before(found.first))
        if isinstance(cut, CannotChange):
            return cut
        start, end = cut
        if any(low < max(end, start + 1) and high > start for low, high in self._marked(found)):
            return CannotChange(Reason(INSIDE))
        fresh = list(units_of(splice.text.encode("utf-16-le")))
        units = [*units[:start], *fresh, *units[end:]] if units else [*fresh, END_MARK]
        if units == [END_MARK]:
            units = []  # a paragraph without a character has no text record
        self._write_text(found, units)
        self._move(found, start, end, len(fresh))
        self._drop_lines(found.first)
        return None

    def insert(self, index: int, text: str, looks: Looks) -> CannotChange | None:
        """Put a paragraph that reads text behind paragraph `index` and everything in it. looks are the document's."""
        found = self._paragraph(index)
        fields = self._fields_before(found.first)
        self._pass_text(found.first, fields)
        if fields.computed:
            return CannotChange(Reason(INSIDE))
        header = self._records[found.first]
        units = [*units_of(text.encode("utf-16-le")), END_MARK] if text else []
        (length,) = struct.unpack_from("<I", header.data)
        # no control, no page break before it, one character shape, no lines, no number of its own
        new = struct.pack("<II", max(1, len(units)) | length & LAST_OF_ROW, 0) + header.data[8:11] + b"\0"
        new += struct.pack("<HHHI", 1, 0, 0, 0)
        new = new.ljust(len(header.data), b"\0")
        level = header.level
        out = packed(PARA_HEADER, level, new)
        if units:
            out += packed(PARA_TEXT, level + 1, struct.pack("<%dH" % len(units), *units))
        out += packed(SHAPES, level + 1, struct.pack("<II", 0, self._look(found, looks)))
        self._before[found.after] = out
        self._patch(found.first, 0, "<I", length & ~LAST_OF_ROW)
        self._count(found.first, 1)
        self._drop_lines(found.first)
        return None

    def _look(self, found: _Paragraph, looks: Looks) -> int:
        """The character shape that a paragraph behind this one takes over: that of its last character which stands in no
        link or computed field and is neither raised nor lowered. When every character is such a mark, that of its style,
        and without a character its only one."""
        shapes = [pair for r in self._own(found) if r.tag == SHAPES for pair in struct.iter_unpack("<II", _pairs(r))]
        units = self._units(found.first)
        fields = self._fields_before(found.first)
        links: OpenFields[bytes] = OpenFields()
        chosen: int | None = None
        letters = False
        at = 0
        while at < len(units):
            _pass(units, at, fields)
            if units[at] == FIELD_BEGINS:
                links.begin(_name(units, at)[1:], _name(units, at) == LINK)
            elif units[at] == FIELD_ENDS:
                links.end(_name(units, at)[1:])
            elif units[at] >= 32:
                letters = True
                shape = next((shape for place, shape in reversed(shapes) if place <= at), None)
                if not fields.computed and not links.computed and shape not in looks.raised:
                    chosen = shape
            at += width(units[at])
        if chosen is not None:
            return chosen
        style = self._records[found.first].data[STYLE_AT]
        last = shapes[-1][1] if shapes else 0
        return looks.of_style.get(style, last) if letters else last

    def delete(self, index: int, before: int | None) -> CannotChange | None:
        """Take paragraph `index` out. before is the paragraph in front of it in the same row, None for the first."""
        found = self._paragraph(index)
        inside = self._records[found.first : found.after]
        text = [unit for r in inside if r.tag == PARA_TEXT for unit in _starts(units_of(r.data))]
        if any(u < 32 and u not in (*INLINE, END_MARK) for u in text):
            return CannotChange(Reason("a table, a picture, a note or a page setting is anchored in the paragraph"))
        if self._fields_before(found.first).computed or self._marked(found):
            return CannotChange(Reason(INSIDE))
        (length,) = struct.unpack_from("<I", inside[0].data)
        if length & LAST_OF_ROW and before is not None:
            above = self._headers[before]
            (count,) = struct.unpack_from("<I", self._records[above].data)
            self._patch(above, 0, "<I", count | LAST_OF_ROW)
        self._count(found.first, -1)
        self._drop_lines(found.first)
        self._changed |= dict.fromkeys(range(found.first, found.after), b"")
        return None

    def written(self) -> bytes:
        """The section with the change."""
        out: list[bytes] = []
        for index, record in enumerate(self._records):
            out += (self._before.get(index, b""), self._changed.get(index, self._body[record.at : record.end]))
        out.append(self._before.get(len(self._records), b""))
        return b"".join(out)

    def _paragraph(self, index: int) -> _Paragraph:
        """Where the records of paragraph `index` are."""
        first = self._headers[index]
        level = self._records[first].level
        own = first + 1
        while own < len(self._records) and self._records[own].tag in OWN and self._records[own].level == level + 1:
            own += 1
        after = own
        while after < len(self._records) and self._records[after].level > level:
            after += 1
        return _Paragraph(first, own, after)

    def _own(self, found: _Paragraph) -> Sequence[Record]:
        """The paragraph's text, shapes, lines and ranges."""
        return self._records[found.first + 1 : found.own]

    def _fields_before(self, first: int) -> OpenFields[bytes]:
        """The fields open where the paragraph with the header record `first` begins: those of the paragraphs before it
        in its row, and those around the control that holds the row."""
        level = self._records[first].level
        row = first
        while row and (
            self._records[row - 1].level > level
            or self._records[row - 1].level == level
            and self._records[row - 1].tag == PARA_HEADER
        ):
            row -= 1
        holder = row - 1
        while holder >= 0 and not (self._records[holder].tag == PARA_HEADER and self._records[holder].level < level):
            holder -= 1
        fields: OpenFields[bytes] = OpenFields()
        if holder >= 0:
            fields = self._fields_before(holder)
            inner = self._records[holder].level + 1
            controls = sum(r.tag == CONTROL and r.level == inner for r in self._records[holder:row])
            self._pass_text(holder, fields, controls)
        for index in range(row, first):
            if self._records[index].tag == PARA_HEADER and self._records[index].level == level:
                self._pass_text(index, fields)
        return fields

    def _pass_text(self, header: int, fields: OpenFields[bytes], control: int = 0) -> None:
        """Take the text of the paragraph with this header record into account, up to its control number `control` when
        one is given."""
        units = self._units(header)
        at = anchors = 0
        while at < len(units):
            anchors += units[at] in ANCHORS
            if control and anchors == control:
                return
            _pass(units, at, fields)
            at += width(units[at])

    def _units(self, header: int) -> list[int]:
        """The units of the text of the paragraph with this header record."""
        out: list[int] = []
        level = self._records[header].level + 1
        at = header + 1
        while at < len(self._records) and self._records[at].tag in OWN and self._records[at].level == level:
            if self._records[at].tag == PARA_TEXT:
                out += units_of(self._records[at].data)
            at += 1
        return out

    def _marked(self, found: _Paragraph) -> list[tuple[int, int]]:
        """The units of the paragraph that a marked range other than a highlight covers."""
        ranges = [r.data[: len(r.data) // 12 * 12] for r in self._own(found) if r.tag == RANGES]
        marks = [mark for data in ranges for mark in struct.iter_unpack("<3I", data)]
        return [(low, high) for low, high, tag in marks if tag >> 24 != HIGHLIGHT]

    def _patch(self, index: int, at: int, form: str, value: int) -> None:
        """Write one number into a record."""
        record = self._records[index]
        data = bytearray(record.data)
        struct.pack_into(form, data, at, value)
        self._replace(index, bytes(data))

    def _replace(self, index: int, data: bytes) -> None:
        """Give a record other bytes."""
        record = self._records[index]
        self._records[index] = record._replace(data=data)
        self._changed[index] = packed(record.tag, record.level, data)

    def _write_text(self, found: _Paragraph, units: Sequence[int]) -> None:
        """Give the paragraph these units, in one text record or none."""
        raw = packed(PARA_TEXT, self._records[found.first].level + 1, struct.pack("<%dH" % len(units), *units))
        self._before[found.first + 1] = raw if units else b""
        for index in range(found.first + 1, found.own):
            if self._records[index].tag == PARA_TEXT:
                self._changed[index] = b""
        (length,) = struct.unpack_from("<I", self._records[found.first].data)
        self._patch(found.first, 0, "<I", max(1, len(units)) | length & LAST_OF_ROW)

    def _move(self, found: _Paragraph, start: int, end: int, fresh: int) -> None:
        """Move what is said about units behind the change to where they are now; the new ones look as the first one
        replaced, or as the one before them."""
        for index in range(found.first + 1, found.own):
            record = self._records[index]
            if record.tag == SHAPES:
                pairs = list(struct.iter_unpack("<II", _pairs(record)))
                moved = _moved_shapes(pairs, start, end, fresh)
                self._replace(index, b"".join(struct.pack("<II", *pair) for pair in moved))
                self._patch(found.first, 12, "<H", len(moved))
            elif record.tag == RANGES:
                whole = record.data[: len(record.data) // 12 * 12]
                marked = [
                    (_moved(low, start, end, fresh, start), _moved(high, start, end, fresh, start + fresh), tag)
                    for low, high, tag in struct.iter_unpack("<3I", whole)
                ]
                self._replace(index, b"".join(struct.pack("<3I", *mark) for mark in marked))

    def _drop_lines(self, header: int) -> None:
        """Drop the laid-out lines of a paragraph and of every paragraph it stands in."""
        level = self._records[header].level + 1
        for index in range(header, -1, -1):
            record = self._records[index]
            if record.tag != PARA_HEADER or record.level >= level:
                continue
            level = record.level
            self._patch(index, 16, "<H", 0)
            at = index + 1
            while at < len(self._records) and self._records[at].tag in OWN and self._records[at].level == level + 1:
                if self._records[at].tag == LINES:
                    self._changed[at] = b""
                at += 1
            if level == 0:
                return

    def _count(self, header: int, by: int) -> None:
        """Change the number of paragraphs that the list of a cell, a box or a note says it has."""
        level = self._records[header].level
        for index in range(header - 1, -1, -1):
            record = self._records[index]
            if record.level < level or level == 0:
                return
            if record.tag == LIST and record.level == level:
                (count,) = struct.unpack_from("<I", record.data)
                self._patch(index, 0, "<I", count + by)
                return


def packed(tag: int, level: int, data: bytes) -> bytes:
    """The bytes of a record."""
    if len(data) < 0xFFF:
        return struct.pack("<I", tag | level << 10 | len(data) << 20) + data
    return struct.pack("<II", tag | level << 10 | 0xFFF << 20, len(data)) + data


def _pairs(record: Record) -> bytes:
    """The whole pairs of a shapes record."""
    return record.data[: len(record.data) // 8 * 8]


def _starts(units: Sequence[int]) -> list[int]:
    """The unit each character or control begins with."""
    out: list[int] = []
    at = 0
    while at < len(units):
        out.append(units[at])
        at += width(units[at])
    return out


def _name(units: Sequence[int], at: int) -> bytes:
    """The four letters of the field that begins or ends at `at`; the end repeats only the last three."""
    return struct.pack("<%dH" % len(units[at + 1 : at + 3]), *units[at + 1 : at + 3])[::-1]


def _pass(units: Sequence[int], at: int, fields: OpenFields[bytes]) -> None:
    """Take the character or control at `at` into account for the fields open behind it."""
    if units[at] in (FIELD_BEGINS, FIELD_ENDS):
        name = _name(units, at)
        if units[at] == FIELD_BEGINS:
            fields.begin(name[1:], name not in AUTHORS_FIELDS)
        else:
            fields.end(name[1:])


def _cut(units: Sequence[int], splice: Splice, fields: OpenFields[bytes]) -> tuple[int, int] | CannotChange:
    """The units that the splice's characters are, or why they cannot be replaced. fields are those open in front of
    the paragraph."""
    places: list[tuple[int, int, bool]] = []  # for each character of the text: its units, and whether it is a letter
    guarded: dict[int, bool] = {}  # for each unit a character or control begins with, whether a field holds it
    at = 0
    while at < len(units):
        guarded[at] = fields.computed
        _pass(units, at, fields)
        step = width(units[at])
        if units[at] >= 32:
            pair = 0xD800 <= units[at] < 0xDC00 and at + 1 < len(units) and 0xDC00 <= units[at + 1] < 0xE000
            step = 2 if pair else 1
        if units[at] >= 32 or units[at] in INLINE and units[at] != 24:
            places.append((at, at + step, units[at] >= 32))
        at += step
    if splice.end > len(places):
        return CannotChange(Reason("the paragraph's characters cannot be told apart"))
    chosen = places[splice.start : splice.end]
    if any(not letter for _, _, letter in chosen):
        return CannotChange(Reason("a tab, a line break or a fixed space lies within the changed words"))
    if any(left[1] != right[0] for left, right in zip(chosen, chosen[1:], strict=False)):
        return CannotChange(Reason(CONTROL_BETWEEN))
    if any(guarded[place[0]] for place in chosen):
        return CannotChange(Reason(INSIDE))
    if chosen:
        return chosen[0][0], chosen[-1][1]
    if splice.start:
        last, place, _ = places[splice.start - 1]
        joins = splice.goes_on(Wording(chr(units[last])))
        while place in guarded and units[place] == FIELD_ENDS:  # new words behind a field or a link stay out of it
            if not guarded[place] and (joins or _name(units, place)[1:] != LINK[1:]):
                break
            place += width(FIELD_ENDS)
    elif places:
        place = places[0][0]
        joins = splice.goes_on(Wording(chr(units[place])))
        while place - 8 in guarded and units[place - 8] == FIELD_BEGINS:
            if not guarded[place] and (joins or _name(units, place - 8) != LINK):
                break
            place -= width(FIELD_BEGINS)
    else:
        place = max(0, len(units) - 1)  # behind the controls, before the mark that ends the paragraph
    return CannotChange(Reason(INSIDE)) if guarded.get(place, fields.computed) else (place, place)


def _moved(place: int, start: int, end: int, fresh: int, within: int) -> int:
    """Where a place in the units is after start to end gave way to `fresh` units; within is for one that is gone."""
    if place <= start:
        return place
    return place + start + fresh - end if place >= end else within


def _moved_shapes(pairs: Sequence[tuple[int, int]], start: int, end: int, fresh: int) -> list[tuple[int, int]]:
    """The character shapes as (first unit, shape) after the change."""
    if not pairs:
        return []
    # new characters between two old ones look as the one before them, so a run that begins right here moves on
    front = [pair for pair in pairs if pair[0] < start or pair[0] == start and (end > start or not start)]
    behind = [pair for pair in pairs if pair[0] <= end][-1:]
    out = [*front, *((start + fresh, shape) for _, shape in behind)]
    out += [(place + start + fresh - end, shape) for place, shape in pairs if place > end]
    kept: list[tuple[int, int]] = []
    for place, shape in out:
        if kept and kept[-1][0] == place:
            kept.pop()
        if not kept or kept[-1][1] != shape:
            kept.append((place, shape))
    return kept
