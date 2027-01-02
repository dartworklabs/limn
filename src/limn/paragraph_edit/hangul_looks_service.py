"""What the tables of a HWP or HWPX document say about its character shapes, as far as a new paragraph needs it.

The look of a character is the number of a shape in a table at the front of the document. A table that is damaged or
missing gives NO_LOOKS and never keeps a paragraph from being added: it only helps to choose between two looks.
"""

import struct
import zlib
from collections.abc import Mapping

from limn.paragraph_edit.edit_values import NO_LOOKS, Looks, ShapeNumber, StyleNumber
from limn.platform.hwp_text import records
from limn.platform.ole import Ole
from limn.platform.paragraph_parts import INFLATED_LIMIT, Meter, Unreadable
from limn.platform.zip_parts import Package, walk

CHAR_SHAPE, STYLE = 21, 26  # the records of the two tables in the stream DocInfo
SHAPE_FLAGS = 46  # where the flags of a character shape begin
RAISED = 1 << 15 | 1 << 16  # those of a superscript and of a subscript


def hwp_looks(ole: Ole, packed: bool) -> Looks:
    """The looks of a .hwp file. packed says that its streams are deflated."""
    raised: set[ShapeNumber] = set()
    of_style: dict[StyleNumber, ShapeNumber] = {}
    shapes = styles = 0
    try:
        body = ole.read("DocInfo")
        if packed:
            body = zlib.decompressobj(-15).decompress(body, INFLATED_LIMIT)
        for record in records(body):
            if record.tag == CHAR_SHAPE:
                (flags,) = struct.unpack_from("<I", record.data, SHAPE_FLAGS)
                if flags & RAISED:
                    raised.add(ShapeNumber(shapes))
                shapes += 1
            elif record.tag == STYLE:
                of_style[StyleNumber(styles)] = _style_shape(record.data)
                styles += 1
    except (Unreadable, struct.error, zlib.error):
        return NO_LOOKS
    return Looks(frozenset(raised), of_style)


def _style_shape(data: bytes) -> ShapeNumber:
    """The character shape of a style record: it stands behind two names, two bytes and two other numbers."""
    at = 0
    for _ in range(2):
        (letters,) = struct.unpack_from("<H", data, at)
        at += 2 + 2 * letters
    (shape,) = struct.unpack_from("<H", data, at + 6)
    return ShapeNumber(shape)


def hwpx_looks(raw: bytes) -> Looks:
    """The looks of a .hwpx file's bytes."""
    tables = _Tables()
    try:
        walk(Package(raw, Meter()).read("Contents/header.xml"), tables)
    except Unreadable:
        return NO_LOOKS
    return Looks(frozenset(tables.raised), tables.of_style)


class _Tables:
    """Gathers the looks from a walk through the header part."""

    def __init__(self) -> None:
        """Begin the walk."""
        self.raised: set[ShapeNumber] = set()
        self.of_style: dict[StyleNumber, ShapeNumber] = {}
        self._shape: ShapeNumber | None = None  # the character shape the walk is in

    def opened(self, _space: str, name: str, _prefix: str, values: Mapping[str, str], _at: int) -> None:
        """Note a shape, that it is raised or lowered, or a style."""
        number = _number(values.get("id"))
        if name == "charPr":
            self._shape = None if number is None else ShapeNumber(number)
        elif name in ("supscript", "subscript") and self._shape is not None:
            self.raised.add(self._shape)
        elif name == "style" and number is not None and (shape := _number(values.get("charPrIDRef"))) is not None:
            self.of_style[StyleNumber(number)] = ShapeNumber(shape)

    def closed(self, _space: str, name: str, _at: int) -> None:
        """Leave a shape."""
        if name == "charPr":
            self._shape = None

    def characters(self, _text: str, _at: int) -> None:
        """The tables hold no text."""


def _number(value: str | None) -> int | None:
    """A number of the tables, None for anything else."""
    return int(value) if value is not None and value.isascii() and value.isdigit() and len(value) < 10 else None
