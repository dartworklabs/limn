"""The paragraphs of a HWP 5 (.hwp) document, read with the standard library.

The body is a list of sections, each a deflated stream of records with a tag, a level and bytes. A paragraph header
opens a paragraph, a control header under it opens a table, a drawing or a note, and a list header opens one place of
that control for further paragraphs. The order of the records is the order of the paragraph numbers.
"""

import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field

from limn.platform.ole import Ole
from limn.platform.paragraph_parts import (
    Box,
    Caption,
    Cell,
    Elsewhere,
    Inside,
    Margin,
    Meter,
    Note,
    Paragraph,
    Part,
    Place,
    Unreadable,
    flat,
)

PARA_HEADER, PARA_TEXT, CONTROL, LIST, SHAPE, TABLE = 66, 67, 71, 72, 76, 77
COMPRESSED, PASSWORD, DISTRIBUTION = 1, 2, 4  # bits of the file header's flags
SECTION_RE = re.compile(r"BodyText/Section(\d{1,5})")
RECORD_LIMIT = 8_000_000


def read_hwp(raw: bytes) -> list[Paragraph]:
    """The paragraphs of a .hwp file's bytes, in file order. Raises Unreadable."""
    ole = Ole(raw)
    header = ole.read("FileHeader")
    if header[:17] != b"HWP Document File" or len(header) < 40:
        raise Unreadable("not a HWP 5 document")
    (flags,) = struct.unpack_from("<I", header, 36)
    if flags & PASSWORD:
        raise Unreadable("the document has a password: save a copy without one")
    if flags & DISTRIBUTION:
        raise Unreadable("the document is a distribution copy, which cannot be edited: use the original")
    numbers = sorted(int(found[1]) for name in ole.streams if (found := SECTION_RE.fullmatch(name)))
    if not numbers:
        raise Unreadable("the document has no body")
    meter = Meter()
    out: list[Paragraph] = []
    for section, number in enumerate(numbers):
        body = ole.read("BodyText/Section%d" % number)
        if flags & COMPRESSED:
            body = _inflate(body, meter)
        else:
            meter.add_inflated(len(body))
        out += _Section(section, meter).read(body)
    return out


def _inflate(raw: bytes, meter: Meter) -> bytes:
    """The raw-deflated bytes unpacked, within what the document may still give."""
    unpack = zlib.decompressobj(-15)
    try:
        body = unpack.decompress(raw, meter.room() + 1)
    except zlib.error as error:
        raise Unreadable("the file is damaged: its body does not unpack") from error
    meter.add_inflated(len(body))
    if not unpack.eof:
        raise Unreadable("the file is damaged: its body is cut short")
    return body


def records(body: bytes) -> Iterator[tuple[int, int, bytes]]:
    """The records of one section: tag, level, bytes. Raises Unreadable when one runs past the end."""
    at = count = 0
    while at < len(body):
        count += 1
        try:
            (head,) = struct.unpack_from("<I", body, at)
            at += 4
            size = head >> 20
            if size == 0xFFF:
                (size,) = struct.unpack_from("<I", body, at)
                at += 4
        except struct.error as error:
            raise Unreadable("the file is damaged: a record is cut short") from error
        if at + size > len(body) or count > RECORD_LIMIT:
            raise Unreadable("the file is damaged: a record runs past the end")
        yield head & 0x3FF, head >> 10 & 0x3FF, body[at : at + size]
        at += size


def record_text(raw: bytes) -> str:
    """The characters of a text record on one line. A control takes eight units and prints nothing here; a tab, a line
    break and the fixed spaces read as one space, a hyphenation point as nothing."""
    units: tuple[int, ...] = struct.unpack("<%dH" % (len(raw) // 2), raw[: len(raw) // 2 * 2])
    out: list[int] = []
    at = 0
    while at < len(units):
        unit = units[at]
        if unit >= 32:
            out.append(unit)
        elif unit in (9, 10, 30, 31):
            out.append(32)
        at += 1 if unit >= 32 or unit in (0, 10, 13) or 24 <= unit <= 31 else 8
    return flat(struct.pack("<%dH" % len(out), *out).decode("utf-16-le", "replace"))


@dataclass
class _Scope:
    """A row of paragraphs on one level: what stands before each one's number, and the number of the next."""

    outer: Place | None
    control: int = 0
    part: Part = field(default_factory=Elsewhere)
    following: int = 0

    def take(self, section: int) -> Place:
        """The place of the next paragraph of this row."""
        number = self.following
        self.following += 1
        if self.outer is None:
            return Place(section, number)
        step = Inside(self.control, self.part, number)
        return Place(self.outer.section, self.outer.para, (*self.outer.inside, step))


@dataclass
class _Control:
    """The last control opened under one paragraph: its number, its four-letter name, whether its own record came
    (what a list header before it opens is the caption) and how many boxes it opened."""

    owner: Place
    number: int = -1
    name: bytes = b""
    described: bool = False
    boxes: int = 0

    def open(self, name: bytes) -> None:
        """Begin the paragraph's next control."""
        self.number += 1
        self.name, self.described, self.boxes = name, False, 0

    def part(self, listing: bytes) -> Part:
        """What the list header `listing` of this control opens."""
        if self.name in (b"fn  ", b"en  "):
            return Note()
        if self.name in (b"head", b"foot"):
            return Margin()
        if self.name in (b"tbl ", b"gso ") and not self.described:
            return Caption()
        if self.name == b"tbl " and len(listing) >= 12:
            col, row = struct.unpack_from("<HH", listing, 8)
            return Cell(row, col)
        if self.name == b"gso ":
            self.boxes += 1
            return Box(self.boxes - 1)
        return Elsewhere()


class _Section:
    """Reads one section's records into paragraphs."""

    def __init__(self, section: int, meter: Meter) -> None:
        """Begin section number `section` of a document measured by meter."""
        self._section: int = section
        self._meter: Meter = meter
        self._rows: dict[int, _Scope] = {0: _Scope(None)}
        self._controls: dict[int, _Control] = {}  # by the level of the paragraph that holds them
        self._places: list[Place] = []
        self._texts: list[str] = []
        self._current: dict[int, int] = {}  # by level, the paragraph the next text record belongs to

    def read(self, body: bytes) -> list[Paragraph]:
        """The section's paragraphs."""
        for tag, level, raw in records(body):
            if tag == PARA_HEADER:
                self._paragraph(level)
            elif tag == PARA_TEXT:
                self._text(level - 1, record_text(raw))
            elif tag == CONTROL and level - 1 in self._controls:
                self._controls[level - 1].open(raw[3::-1])
            elif tag == LIST:
                self._listing(level, raw)
            elif tag in (SHAPE, TABLE) and (held := self._holder(level)) is not None:
                held.described = True
        return [Paragraph(text, place) for text, place in zip(self._texts, self._places, strict=True)]

    def _holder(self, level: int) -> _Control | None:
        """The open control a record on `level` belongs to: that of the nearest paragraph above."""
        above = [at for at, control in self._controls.items() if at < level and control.number >= 0]
        return self._controls[max(above)] if above else None

    def _paragraph(self, level: int) -> None:
        """Open a paragraph on `level`, which closes every deeper row."""
        for levels in (self._rows, self._controls, self._current):
            for deeper in [at for at in levels if at > level]:
                del levels[deeper]
        row = self._rows.get(level)
        if row is None:
            # Paragraphs no list header announced: keep them, in a row of their own.
            outer = self._places[-1] if self._places else Place(self._section, 0)
            row = self._rows[level] = _Scope(Place(outer.section, outer.para), -1)
        place = row.take(self._section)
        self._meter.add_paragraph(len(place.inside))
        self._controls[level] = _Control(place)
        self._current[level] = len(self._places)
        self._places.append(place)
        self._texts.append("")

    def _text(self, level: int, text: str) -> None:
        """Give the paragraph open on `level` its text."""
        at = self._current.get(level)
        if at is None:
            raise Unreadable("the file is damaged: text without a paragraph")
        self._meter.add_text(text)
        self._texts[at] += text

    def _listing(self, level: int, raw: bytes) -> None:
        """Open the row of paragraphs a list header announces on its own level."""
        held = self._holder(level)
        if held is not None:
            self._rows[level] = _Scope(held.owner, held.number, held.part(raw))
