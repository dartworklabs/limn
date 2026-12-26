"""What each page of a PDF shows, as one digest per page: two pages of the same digest are drawn alike.

A manuscript edited in one place makes a PDF whose other pages are the ones it had. Told apart from the changed ones,
their images need no drawing again (limn.builds.page_drawing_service). A digest covers all that can reach the image: the
page's content, resources and paper, those it inherits, the pictures and embedded fonts these lead to, the frames of its
links, and what the document says of layers and colours. Where an object lies in the file and which number it has does
not count, since every edit moves them; nor does where a link leads.

A digest is only given where this module read everything the page leads to and knows all of it. A PDF renderer mends what
is written wrong, each in its own way. This module mends nothing: whatever it does not read exactly as a renderer does
leaves the page without a digest, and one that has none is drawn. Neither has any page of an encrypted or damaged file.
Pure functions over the PDF's bytes.
"""

from __future__ import annotations

import hashlib
import re
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import NamedTuple, TypeAlias

# What the look at one file may take, in steps of about a millionth of a second: the first number, and one more for each
# byte of the file up to the second. A PDF of TeX, Typst or an office takes up to half a step for a byte.
STEPS_AT_LEAST = 200_000
STEPS_MAX = 4_000_000
UNPACKED_A_STEP = 16  # bytes that are unpacked, and kept, for one step
PASSED_A_STEP = 64  # bytes that are only passed over or summed up for one step
NESTED_MAX = 60  # how deep one object may lie in others

_BLANK = re.compile(rb"[\0\t\n\f\r ]*")
_BLANKS = re.compile(rb"[\0\t\n\f\r ]+")
_COMMENT = re.compile(rb"%[^\r\n]*")
_REFERENCE = re.compile(rb"(\d{1,10})[\0\t\n\f\r ]+0[\0\t\n\f\r ]+R(?![^\0\t\n\f\r ()<>\[\]{}/%])")
_WORD = re.compile(rb"/?[^\0\t\n\f\r ()<>\[\]{}/%]*")
_NUMBER = re.compile(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_ESCAPE = re.compile(rb"#(?!00)([0-9A-Fa-f]{2})")
_HEX = re.compile(rb"<[0-9A-Fa-f\0\t\n\f\r ]*>")
_IN_TEXT = re.compile(rb"[^()\\]*")
_HEADER = re.compile(rb"[\0\t\n\f\r ]*(\d{1,10})[\0\t\n\f\r ]+0[\0\t\n\f\r ]+obj(?![^\0\t\n\f\r ()<>\[\]{}/%])")
_STREAM = re.compile(rb"stream(?:\r\n|\n)")
_STREAM_END = re.compile(rb"[\0\t\n\f\r ]*endstream[\0\t\n\f\r ]")
_OBJECT_END = re.compile(rb"endobj(?![^\0\t\n\f\r ()<>\[\]{}/%])")
_START = re.compile(rb"startxref[\0\t\n\f\r ]+(\d{1,12})[\0\t\n\f\r ]")
_SECTION = re.compile(rb"[\0\t\n\f\r ]*(\d{1,10}) (\d{1,10})[ \r]*\n?")
_ENTRY = re.compile(rb"(\d{10}) (\d{5}) ([nf])[\r\n ]{1,2}")
_TRAILER = re.compile(rb"[\0\t\n\f\r ]*trailer")


class Unsure(Exception):
    """This part of the PDF is not one the module can vouch for."""


class Astray(Exception):
    """A place of the file does not hold what the file says is there. A renderer that comes to it looks for the objects by
    itself and may find others from then on, for the pages beside it too: no page of such a file is told."""


class _Work:
    """What the look at one file may still take. A small file can say the same thing ten thousand times, or unpack to
    a thousand times its size, while the document's build waits."""

    def __init__(self, size: int) -> None:
        """The allowance of a file of `size` bytes."""
        self.left: int = STEPS_AT_LEAST + min(size, STEPS_MAX)

    def spend(self, steps: int) -> None:
        """Take steps from it. Unsure once there are none left, and from then on."""
        self.left -= steps
        if self.left < 0:
            raise Unsure("more to look at than the file is worth")


@dataclass(frozen=True)
class Reference:
    """The number of the object a value stands in."""

    number: int


@dataclass(frozen=True)
class Stream:
    """A stream: its dictionary and its bytes as stored."""

    about: dict[bytes, PdfValue]
    data: bytes | memoryview


# A number, a name with its slash, a text with its brackets, true, false or null is the bytes that say it.
PdfValue: TypeAlias = "bytes | Reference | Stream | list[PdfValue] | dict[bytes, PdfValue]"

# The words a value may be besides a number and a name.
_WORDS = frozenset({b"true", b"false", b"null"})
# What of a page reaches its image. The first four a page may have from the folder of pages above it.
_INHERITED = (b"/Resources", b"/MediaBox", b"/CropBox", b"/Rotate")
_OF_PAGE = (*_INHERITED, b"/Contents", b"/UserUnit", b"/Group")
# What a link says of where it leads and of its place in the document's structure, none of which is drawn.
_NOT_DRAWN = frozenset({b"/A", b"/Contents", b"/Dest", b"/H", b"/M", b"/NM", b"/P", b"/PA", b"/StructParent"})
# The fonts whose letters come from a program that the PDF holds or the machine must find.
_NEEDS_PROGRAM = frozenset({b"/Type1", b"/MMType1", b"/TrueType", b"/CIDFontType0", b"/CIDFontType2"})
# Where a font's description has its program, and of which kinds the last of them may be.
_PROGRAMS = (b"/FontFile", b"/FontFile2", b"/FontFile3")
_PROGRAM_KINDS = frozenset({b"/Type1C", b"/CIDFontType0C", b"/OpenType"})
# The six letters before the name of a font held in part. They are not drawn, and XeTeX may take others at each run.
_TAG = re.compile(rb"/([A-Z]{6}\+)")


def _skip(data: bytes, at: int, work: _Work) -> int:
    """The place of the next thing at or after `at`: past blanks and comments."""
    while True:
        found = _BLANK.match(data, at)
        at = found.end() if found else at
        comment = _COMMENT.match(data, at)
        if comment is None:
            return at
        work.spend(1)
        at = comment.end()


def _text_end(data: bytes, at: int, work: _Work) -> int:
    """Where the text in round brackets that opens at `at` ends."""
    depth = 0
    while True:
        found = _IN_TEXT.match(data, at)
        at = found.end() if found else at
        mark = data[at : at + 1]
        if not mark:
            raise Unsure("a text without its end")
        at += 2 if mark == b"\\" else 1
        work.spend(1)
        depth += (mark == b"(") - (mark == b")")
        if depth == 0:
            return at


def _name(said: bytes) -> bytes:
    """The name written as `said`, where a sign may be given by two hexadecimal digits: /Type#31 is /Type1."""
    if b"#" not in said:
        return said
    if len(_ESCAPE.findall(said)) != said.count(b"#"):
        raise Unsure("a name with half an escape")
    return _ESCAPE.sub(lambda digits: bytes([int(digits[1], 16)]), said)


def _read(data: bytes, at: int, work: _Work, depth: int = 0) -> tuple[PdfValue, int]:
    """The value at `at` and the place behind it."""
    work.spend(1)
    if depth > NESTED_MAX:
        raise Unsure("too deep")
    at = _skip(data, at, work)
    mark = data[at : at + 1]
    if data[at : at + 2] == b"<<":
        held: dict[bytes, PdfValue] = {}
        at = _skip(data, at + 2, work)
        while data[at : at + 2] != b">>":
            name = _WORD.match(data, at)
            if name is None or not name[0].startswith(b"/") or (said := _name(name[0])) in held:
                raise Unsure("no name of its own")
            held[said], at = _read(data, name.end(), work, depth + 1)
            at = _skip(data, at, work)
        return held, at + 2
    if mark == b"[":
        row: list[PdfValue] = []
        at = _skip(data, at + 1, work)
        while data[at : at + 1] != b"]":
            value, at = _read(data, at, work, depth + 1)
            row.append(value)
            at = _skip(data, at, work)
        return row, at + 1
    if mark == b"(":
        end = _text_end(data, at, work)
        return data[at:end], end
    if mark == b"<":
        packed = _HEX.match(data, at)
        if packed is None:
            raise Unsure("a text without its end")
        return packed[0], packed.end()
    reference = _REFERENCE.match(data, at)
    if reference is not None:
        return Reference(int(reference[1])), reference.end()
    word = _WORD.match(data, at)
    if word is None or not word[0]:
        raise Unsure("nothing to read")
    said = word[0]
    if said.startswith(b"/"):
        return _name(said), word.end()
    if said not in _WORDS and _NUMBER.fullmatch(said) is None:
        raise Unsure("a word that is no value")
    return said, word.end()


def _whole(value: PdfValue | None) -> int:
    """value as a whole number that is not negative."""
    if not isinstance(value, bytes) or not value.isdigit() or len(value) > 12:
        raise Unsure("no whole number")
    return int(value)


def _unpacked(stream: Stream, work: _Work) -> bytes:
    """The bytes of a stream of objects or of places, stored plain or deflated, with PNG's Up prediction or none."""
    how = stream.about.get(b"/Filter")
    if isinstance(how, list) and len(how) == 1:
        how = how[0]
    if how is None:
        work.spend(len(stream.data) // UNPACKED_A_STEP)
        return bytes(stream.data)
    if how != b"/FlateDecode":
        raise Unsure("a filter not known here")
    unpacker = zlib.decompressobj()
    try:
        data = unpacker.decompress(stream.data, work.left * UNPACKED_A_STEP + 1)
    except zlib.error as error:
        raise Unsure("damaged") from error
    work.spend(1 + len(data) // UNPACKED_A_STEP)
    if unpacker.unconsumed_tail or not unpacker.eof:
        raise Unsure("too large or cut off")
    parms = stream.about.get(b"/DecodeParms")
    if parms is None and b"/DP" not in stream.about:
        return data
    if not isinstance(parms, dict):
        raise Unsure("parameters not known here")
    guess = _whole(parms.get(b"/Predictor", b"1"))
    if guess == 1:
        return data
    if guess < 10 or not set(parms) <= {b"/Predictor", b"/Columns"}:
        raise Unsure("a prediction not known here")
    width = _whole(parms.get(b"/Columns", b"1"))
    if width > len(data):
        raise Unsure("a prediction not known here")
    work.spend(len(data) // UNPACKED_A_STEP + len(data) // (width + 1))
    above, rows = bytes(width), bytearray()
    for start in range(0, len(data), width + 1):
        row = data[start + 1 : start + 1 + width]
        if data[start] not in (0, 2) or len(row) != width:
            raise Unsure("a prediction not known here")
        above = row if data[start] == 0 else bytes([(a + b) & 255 for a, b in zip(row, above, strict=True)])
        rows += above
    return bytes(rows)


@dataclass(frozen=True)
class _At:
    """An object that begins at this byte of the file."""

    place: int


@dataclass(frozen=True)
class _Within:
    """An object that is the index-th of a stream of objects."""

    stream: int
    index: int


class _Group(NamedTuple):
    """A stream of objects: its bytes, the numbers of its objects, and where each begins, with the end of the last."""

    data: bytes
    numbers: list[int]
    begins: list[int]


class _File:
    """The objects of one PDF by number, read when asked for."""

    def __init__(self, data: bytes) -> None:
        """Read where every object lies, newest version first."""
        self.data: bytes = data
        self.work: _Work = _Work(len(data))
        self.places: dict[int, _At | _Within | None] = {}
        self.trailer: dict[bytes, PdfValue] = {}
        self._values: dict[int, PdfValue] = {}
        self._groups: dict[int, _Group] = {}
        first = _skip(data, 0, self.work)
        header = _HEADER.match(data, first)
        told = _read(data, header.end(), self.work)[0] if header is not None else None
        if not data.startswith(b"%PDF-") or not isinstance(told, dict | list | bytes) or b"/Linearized" in told:
            raise Unsure("no PDF, or one whose pages are found by the hints of its first part")
        tail = data[-1024:]  # as far as a renderer looks for it
        start = _START.match(tail, max(0, tail.rfind(b"startxref")))
        at: int | None = int(start[1]) if start is not None else len(data)
        seen: set[int] = set()
        while at is not None:
            if at in seen or at >= len(data):
                raise Unsure("places that lead nowhere")
            seen.add(at)
            about = self._table(at) if data.startswith(b"xref", at) else self._table_stream(at)
            self.trailer = self.trailer or about
            if b"/Encrypt" in about or b"/XRefStm" in about:
                raise Unsure("encrypted, or places given twice")
            at = _whole(about[b"/Prev"]) if b"/Prev" in about else None

    def _table(self, at: int) -> dict[bytes, PdfValue]:
        """Take in the table of places at `at`, and answer the trailer behind it."""
        at += 4
        while (section := _SECTION.match(self.data, at)) is not None:
            first, count = int(section[1]), int(section[2])
            at = section.end()
            for number in range(first, first + count):
                self.work.spend(1)
                entry = _ENTRY.match(self.data, at)
                if entry is None:
                    raise Unsure("a table of places cut off")
                used = entry[3] == b"n" and int(entry[2]) == 0
                if number == 1 == first and not used and int(entry[1]) == 0:
                    raise Unsure("a table that may be meant to begin at 0")
                self.places.setdefault(number, _At(int(entry[1])) if used else None)
                at = entry.end()
        trailer = _TRAILER.match(self.data, at)
        if trailer is None:
            raise Unsure("no trailer")
        about, _ = _read(self.data, trailer.end(), self.work)
        if not isinstance(about, dict):
            raise Unsure("no trailer")
        return about

    def _table_stream(self, at: int) -> dict[bytes, PdfValue]:
        """Take in the stream of places at `at`, and answer its dictionary, which is the trailer too."""
        stream = self._object_at(at, None)
        if not isinstance(stream, Stream) or stream.about.get(b"/Type") != b"/XRef" or self._values:
            raise Unsure("no places")
        widths, data = stream.about.get(b"/W"), _unpacked(stream, self.work)
        if not isinstance(widths, list) or len(widths) != 3:
            raise Unsure("no widths")
        kind, place, rest = (_whole(width) for width in widths)
        size = kind + place + rest
        index = stream.about.get(b"/Index", [b"0", stream.about.get(b"/Size", b"0")])
        if not isinstance(index, list) or len(index) % 2 or not place or kind > 4 or place > 8 or rest > 4:
            raise Unsure("no index")
        numbers = [_whole(value) for value in index]
        row = 0
        for first, count in zip(numbers[::2], numbers[1::2], strict=True):
            if len(data) < (row + count) * size:
                raise Unsure("places cut off")
            self.work.spend(count)
            for number in range(first, first + count):
                start, row = row * size, row + 1
                said = int.from_bytes(data[start : start + kind], "big") if kind else 1
                where = int.from_bytes(data[start + kind : start + kind + place], "big")
                last = int.from_bytes(data[start + kind + place : start + size], "big")
                if said > 2:
                    raise Unsure("a place of no known kind")
                used = _At(where) if said == 1 and last == 0 else _Within(where, last) if said == 2 else None
                self.places.setdefault(number, used)
        return stream.about

    def _object_at(self, at: int, number: int | None) -> PdfValue:
        """The object that begins at `at`, whose number is `number` when one is given."""
        header = _HEADER.match(self.data, at)
        if header is None or (number is not None and int(header[1]) != number):
            raise Astray
        value, end = _read(self.data, header.end(), self.work)
        end = _skip(self.data, end, self.work)
        self.work.spend((end - at) // PASSED_A_STEP)
        if _OBJECT_END.match(self.data, end) is not None:
            return value
        opens = _STREAM.match(self.data, end)
        if opens is None or not isinstance(value, dict):
            raise Unsure("an object that goes on, or a stream begun in another way")
        length = value.get(b"/Length")
        if isinstance(length, Reference) and number is None:
            raise Unsure("places that need the places")
        size = _whole(self.follow(length))
        if b"/F" in value or _STREAM_END.match(self.data, opens.end() + size) is None:
            raise Unsure("a stream elsewhere, or of another length")
        return Stream(
            {name: held for name, held in value.items() if name != b"/Length"},
            memoryview(self.data)[opens.end() : opens.end() + size],
        )

    def _group(self, number: int) -> _Group:
        """The unpacked stream of objects `number`, and what it lists."""
        if number not in self._groups:
            if not isinstance(self.places.get(number), _At):
                raise Astray
            stream = self.value(number)
            if not isinstance(stream, Stream):
                raise Astray
            data, first = _unpacked(stream, self.work), _whole(stream.about.get(b"/First"))
            self.work.spend(min(first, len(data)))
            head = [_whole(said) for said in _BLANKS.split(data[:first]) if said]
            begins = [*(first + place for place in head[1::2]), len(data)]
            if len(head) != 2 * _whole(stream.about.get(b"/N")) or begins != sorted(begins):
                raise Unsure("no list of objects one after the other")
            self._groups[number] = _Group(data, head[::2], begins)
        return self._groups[number]

    def value(self, number: int) -> PdfValue:
        """The object `number`."""
        if number not in self._values:
            place = self.places.get(number)
            if place is None:
                raise Unsure("no such object")
            if isinstance(place, _At):
                self._values[number] = self._object_at(place.place, number)
            else:
                group, index = self._group(place.stream), place.index
                if index >= len(group.numbers) or group.numbers[index] != number:
                    raise Astray
                value, end = _read(group.data, group.begins[index], self.work)
                if _skip(group.data, end, self.work) < group.begins[index + 1] or end > group.begins[index + 1]:
                    raise Unsure("an object of another length")
                self._values[number] = value
        return self._values[number]

    def follow(self, value: PdfValue | None) -> PdfValue | None:
        """value itself, or the object it refers to."""
        return self.value(value.number) if isinstance(value, Reference) else value


class _Digests:
    """The digests of a file's objects, each made of what it says and the digests of the objects it leads to."""

    def __init__(self, file: _File, layers: Mapping[int, int]) -> None:
        """Nothing is known yet. layers has the numbers of the document's layers, each with its place among them."""
        self.file: _File = file
        self._layers: Mapping[int, int] = layers
        self._known: dict[int, bytes | None] = {}

    def of(self, value: PdfValue, depth: int = 0) -> bytes:
        """The digest of value. Unsure when it leads back to itself, as whatever leads to a page does, or to a font whose
        letters the PDF does not hold: what the machine puts in their place may change."""
        self.file.work.spend(1)
        if depth > NESTED_MAX:
            raise Unsure("too deep")
        if isinstance(value, Reference):
            return self._object(value.number, depth)
        if isinstance(value, bytes):
            return hashlib.sha256(b"=" + value).digest()
        if isinstance(value, list):
            return hashlib.sha256(b"[" + b"".join(self.of(part, depth + 1) for part in value)).digest()
        if isinstance(value, Stream):
            told = self.of(value.about, depth + 1)
            self.file.work.spend(len(value.data) // PASSED_A_STEP)
            return hashlib.sha256(b"s" + told + hashlib.sha256(value.data).digest()).digest()
        if b"/Font" in value:
            self._know_fonts(value[b"/Font"])
        plain = self._untagged(value)
        parts = (hashlib.sha256(name).digest() + self.of(plain[name], depth + 1) for name in sorted(plain))
        return hashlib.sha256(b"<" + b"".join(parts)).digest()

    def _know_fonts(self, value: PdfValue) -> None:
        """Pass over the fonts a page may take from value, what a dictionary has under /Font: fonts by name, or one font
        with its size. Unsure when one has letters that the PDF does not hold."""
        held = self.file.follow(value)
        if not isinstance(held, dict | list):
            raise Unsure("no fonts")
        for font in held.values() if isinstance(held, dict) else held[:1]:
            self._know_font(font)

    def _know_font(self, value: PdfValue) -> None:
        """Unsure unless value is a font drawn by the PDF itself, or one whose program the PDF holds."""
        self.file.work.spend(1)
        font = self.file.follow(value)
        if not isinstance(font, dict):
            raise Unsure("no font")
        kind = font.get(b"/Subtype")
        if kind == b"/Type3":
            return
        if kind == b"/Type0":
            below = self.file.follow(font.get(b"/DescendantFonts"))
            if not isinstance(below, list) or not below:
                raise Unsure("no font below")
            for part in below:
                self._know_font(part)
            return
        about = self.file.follow(font.get(b"/FontDescriptor"))
        programs = [name for name in _PROGRAMS if name in about] if isinstance(about, dict) else []
        if kind not in _NEEDS_PROGRAM or not isinstance(about, dict) or len(programs) != 1:
            raise Unsure("a font of the machine")
        program = self.file.follow(about[programs[0]])
        if not isinstance(program, Stream):
            raise Unsure("a font of the machine")
        if programs[0] == b"/FontFile3" and program.about.get(b"/Subtype") not in _PROGRAM_KINDS:
            raise Unsure("a font program of no known kind")

    def _untagged(self, value: Mapping[bytes, PdfValue]) -> Mapping[bytes, PdfValue]:
        """A font or its description without the letters that mark it as held in part: in its name, and in the program
        that repeats the name. Any other dictionary is answered as it is."""
        for name in (b"/BaseFont", b"/FontName"):
            said = self.file.follow(value.get(name))
            tag = _TAG.match(said) if isinstance(said, bytes) else None
            if tag is None or not isinstance(said, bytes):
                continue
            value = {**value, name: b"/" + said[tag.end() :]}
            program = self.file.follow(value.get(b"/FontFile3"))
            if isinstance(program, Stream):
                about = {held: what for held, what in program.about.items() if held != b"/Filter"}
                value = {**value, b"/FontFile3": [about, *_unpacked(program, self.file.work).split(tag[1])]}
        return value

    def _object(self, number: int, depth: int) -> bytes:
        """The digest of the object `number`, made once."""
        if number not in self._known:
            self._known[number] = None  # what leads here again before the digest is made goes round in a circle
            told = self.of(self.file.value(number), depth + 1)
            if number in self._layers:  # two layers may say the same of themselves, and one be shown and one not
                told = hashlib.sha256(b"layer %d" % self._layers[number] + told).digest()
            self._known[number] = told
        known = self._known[number]
        if known is None:
            raise Unsure("a circle, or something already not sure of")
        return known

    def page(self, page: Mapping[bytes, PdfValue], everywhere: bytes) -> bytes:
        """The digest of all of a page that is drawn; `everywhere` is what the document says of every page."""
        parts = [everywhere, *(self.of(page[name]) if name in page else b"-" for name in _OF_PAGE)]
        notes = self.file.follow(page.get(b"/Annots", []))
        if not isinstance(notes, list):
            raise Unsure("no list of links")
        for note in notes:
            self.file.work.spend(1)
            about = self.file.follow(note)
            if not isinstance(about, dict) or about.get(b"/Subtype") != b"/Link":
                raise Unsure("a note that is no link")
            parts.append(self.of({name: held for name, held in about.items() if name not in _NOT_DRAWN}))
        return hashlib.sha256(b"".join(parts)).digest()


def _layers(file: _File, catalog: Mapping[bytes, PdfValue]) -> dict[int, int]:
    """The numbers of the objects that are the document's layers, each with its place in their list."""
    about = file.follow(catalog.get(b"/OCProperties"))
    if about is None:
        return {}
    listed = file.follow(about.get(b"/OCGs")) if isinstance(about, dict) else None
    if not isinstance(listed, list):
        raise Unsure("no list of layers")
    return {layer.number: place for place, layer in enumerate(listed) if isinstance(layer, Reference)}


def _pages(file: _File, catalog: Mapping[bytes, PdfValue]) -> list[dict[bytes, PdfValue]]:
    """The pages in order, each with what it has from the folders of pages above it."""
    pages: list[dict[bytes, PdfValue]] = []
    seen: set[int] = set()
    todo: list[tuple[PdfValue | None, dict[bytes, PdfValue]]] = [(catalog.get(b"/Pages"), {})]
    while todo:
        value, above = todo.pop()
        file.work.spend(1)
        if not isinstance(value, Reference) or value.number in seen:
            raise Unsure("pages that are no tree")
        seen.add(value.number)
        node = file.value(value.number)
        if not isinstance(node, dict):
            raise Unsure("no page")
        # A value that is none, as null or a box of three numbers, leaves the one from above: so both are told.
        own = {name: node[name] for name in _INHERITED if name in node}
        handed = {**above, **{name: [value, above[name]] if name in above else value for name, value in own.items()}}
        kind, kids = node.get(b"/Type"), file.follow(node.get(b"/Kids"))
        if kind == b"/Page" and kids is None:
            pages.append({**node, **handed})
        elif kind == b"/Pages" and isinstance(kids, list):
            todo += [(kid, handed) for kid in reversed(kids)]
        else:
            raise Unsure("no page")
    return pages


def _sure(make: Callable[[], bytes]) -> bytes | None:
    """What make answers, or None when it is not sure."""
    try:
        return make()
    except (Unsure, RecursionError):
        return None


def page_digests(data: bytes) -> tuple[bytes | None, ...]:
    """The digest of each page of the PDF `data`, page 1 first; None for a page that has to be drawn whatever was drawn
    before, and no digest at all for a file whose pages cannot be told."""
    try:
        file = _File(data)
        root = file.trailer.get(b"/Root")
        catalog = file.follow(root)
        if not isinstance(root, Reference) or not isinstance(catalog, dict):
            return ()
        digests = _Digests(file, _layers(file, catalog))
        everywhere = b"".join(
            digests.of(catalog[name]) if name in catalog else b"-" for name in (b"/OCProperties", b"/OutputIntents")
        )
        pages = _pages(file, catalog)
        return tuple(_sure(lambda page=page: digests.page(page, everywhere)) for page in pages)
    except (Unsure, Astray, RecursionError):
        return ()
