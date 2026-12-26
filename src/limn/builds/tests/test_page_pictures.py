"""Pages of one digest have one picture (limn.builds.pdf_page_parse), with the pixels of pdftoppm as the truth.

The PDFs are written here: one small document that shows a page in every way a PDF has, one visible change in it at a
time, and one oddity in how it is written at a time, the same before and after the change. Whatever pdftoppm makes of
the oddity, two pages it draws differently must not have one digest."""

import random
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.builds.pdf_page_parse import page_digests


@dataclass(frozen=True)
class Ref:
    """A reference to the object `number`."""

    number: int


@dataclass(frozen=True)
class Data:
    """A stream: its dictionary without /Length, and its bytes as stored."""

    about: dict[bytes, "Value"]
    data: bytes


Value: TypeAlias = "bytes | Ref | Data | list[Value] | dict[bytes, Value]"
Objects: TypeAlias = "dict[int, Value]"


def letters(right: int) -> bytes:
    """A TrueType program of two letters: an empty one, and a box that ends `right` units to the right of a thousand."""
    box = struct.pack(">hhhhh", 1, 0, 0, right, 700) + struct.pack(">HH", 3, 0) + b"\1" * 4
    box += struct.pack(">4h", 0, right, 0, -right) + struct.pack(">4h", 0, 0, 700, 0)
    tables = {
        b"cmap": struct.pack(">HHHHL", 0, 1, 1, 0, 12) + struct.pack(">HHH", 0, 262, 0) + bytes([1] * 256),
        b"glyf": box,
        b"head": struct.pack(
            ">LLLLHH16xhhhhHHhhh", 65536, 65536, 0, 0x5F0F3CF5, 0, 1000, 0, 0, 999, 700, 0, 8, 2, 0, 0
        ),
        b"hhea": struct.pack(">LhhhHhhhhhh8xhH", 65536, 800, -200, 0, 1000, 0, 0, 999, 1, 0, 0, 0, 2),
        b"hmtx": struct.pack(">HhHh", 1000, 0, 1000, 0),
        b"loca": struct.pack(">HHH", 0, 0, len(box) // 2),
        b"maxp": struct.pack(">LHHHHHHHHHHHHHH", 65536, 2, 4, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0),
    }
    head, body = struct.pack(">LHHHH", 65536, len(tables), 64, 2, 48), b""
    at = 12 + 16 * len(tables)
    for name, table in tables.items():
        head += name + struct.pack(">LLL", 0, at + len(body), len(table))
        body += table + bytes(-len(table) % 4)
    return head + body


def document() -> Objects:
    """Two pages. The first shows a letter of an embedded font, one of a drawn font, a picture with a mask, a form with
    a group, a shading, a tint, a transparent box, a layer that is off and one that is on, and a framed link; the second
    is a plain box. Paper and turn come from the folder of pages."""
    page = (
        b"BT /F 40 Tf 10 20 Td (A) Tj ET BT /T 40 Tf 60 20 Td (A) Tj ET q 30 0 0 30 110 20 cm /I Do Q /X Do "
        b"/S sh /C cs 0.5 scn 10 80 30 30 re f q /G gs 50 80 30 30 re f Q "
        b"/OC /L BDC 90 80 30 30 re f EMC /OC /M BDC 130 80 30 30 re f EMC"
    )
    square = {b"/ShadingType": b"2", b"/ColorSpace": b"/DeviceGray", b"/Coords": [b"150", b"0", b"170", b"0"]}
    ramp = {b"/FunctionType": b"2", b"/Domain": [b"0", b"1"], b"/C0": [b"0"], b"/C1": [b"1"], b"/N": b"1"}
    tint = {**ramp, b"/C0": [b"1", b"1", b"1"], b"/C1": [b"1", b"0", b"0"]}
    picture = {b"/Type": b"/XObject", b"/Subtype": b"/Image", b"/Width": b"2", b"/Height": b"1"}
    gray = {**picture, b"/ColorSpace": b"/DeviceGray", b"/BitsPerComponent": b"8"}
    layer: Value = {b"/Type": b"/OCG", b"/Name": b"(Layer)"}
    return {
        1: {b"/Type": b"/Catalog", b"/Pages": Ref(2), b"/OCProperties": Ref(20)},
        2: {
            b"/Type": b"/Pages",
            b"/MediaBox": [b"0", b"0", b"180", b"150"],
            b"/CropBox": [b"0", b"0", b"170", b"140"],
            b"/Rotate": b"0",
            b"/Count": b"2",
            b"/Kids": [Ref(3), Ref(4)],
        },
        3: {b"/Type": b"/Page", b"/Parent": Ref(2), b"/Contents": Ref(5), b"/Resources": Ref(6), b"/Annots": [Ref(19)]},
        4: {b"/Type": b"/Page", b"/Parent": Ref(2), b"/Contents": Ref(23), b"/Resources": {}},
        5: Data({b"/Filter": b"/FlateDecode"}, zlib.compress(page)),
        6: {
            b"/Font": {b"/F": Ref(7), b"/T": Ref(10)},
            b"/XObject": {b"/I": Ref(13), b"/X": Ref(15)},
            b"/Shading": {b"/S": {**square, b"/Function": Ref(16)}},
            b"/ColorSpace": {b"/C": [b"/Separation", b"/Spot", b"/DeviceRGB", Ref(17)]},
            b"/ExtGState": {b"/G": Ref(18)},
            b"/Properties": {b"/L": Ref(21), b"/M": Ref(22)},
        },
        7: {
            b"/Type": b"/Font",
            b"/Subtype": b"/TrueType",
            b"/BaseFont": b"/ABCDEF+Boxes",
            b"/FirstChar": b"65",
            b"/LastChar": b"65",
            b"/Widths": [b"1000"],
            b"/FontDescriptor": Ref(8),
        },
        8: {
            b"/Type": b"/FontDescriptor",
            b"/FontName": b"/ABCDEF+Boxes",
            b"/Flags": b"4",
            b"/FontBBox": [b"0", b"0", b"1000", b"700"],
            b"/FontFile2": Ref(9),
        },
        9: Data({}, letters(700)),
        10: {
            b"/Type": b"/Font",
            b"/Subtype": b"/Type3",
            b"/FontBBox": [b"0", b"0", b"1000", b"1000"],
            b"/FontMatrix": [b"0.001", b"0", b"0", b"0.001", b"0", b"0"],
            b"/CharProcs": {b"/box": Ref(11)},
            b"/Encoding": {b"/Differences": [b"65", b"/box"]},
            b"/FirstChar": b"65",
            b"/LastChar": b"65",
            b"/Widths": [b"1000"],
        },
        11: Data({}, b"1000 0 0 0 900 900 d1 0 0 800 800 re f"),
        13: Data({**gray, b"/SMask": Ref(14)}, b"\0\x80"),
        14: Data(dict(gray), b"\xff\xa0"),
        15: Data(
            {
                b"/Type": b"/XObject",
                b"/Subtype": b"/Form",
                b"/BBox": [b"0", b"0", b"200", b"200"],
                b"/Matrix": [b"1", b"0", b"0", b"1", b"0", b"0"],
                b"/Group": {b"/S": b"/Transparency", b"/I": b"true"},
                b"/Resources": {b"/ExtGState": {b"/G": Ref(18)}},
            },
            b"/G gs 0 0 1 rg 100 10 20 20 re f 110 15 20 20 re f",
        ),
        16: dict(ramp),
        17: dict(tint),
        18: {b"/Type": b"/ExtGState", b"/ca": b"0.5"},
        19: {
            b"/Type": b"/Annot",
            b"/Subtype": b"/Link",
            b"/Rect": [b"10", b"120", b"60", b"135"],
            b"/Border": [b"0", b"0", b"2"],
            b"/C": [b"1", b"0", b"0"],
            b"/A": {b"/S": b"/GoTo", b"/D": [Ref(4), b"/Fit"]},
        },
        20: {b"/OCGs": [Ref(21), Ref(22)], b"/D": {b"/OFF": [Ref(21)], b"/Order": [Ref(21), Ref(22)]}},
        21: layer,
        22: layer,
        23: Data({}, b"20 20 50 50 re f"),
    }


def _at(objects: Objects, number: int, *path: bytes | int, to: Value) -> Objects:
    """The objects with what stands at path in the object `number` replaced by `to`; a stream's bytes at b"data"."""

    def put(value: Value, path: tuple[bytes | int, ...]) -> Value:
        """value with `to` at the end of path."""
        if not path:
            return to
        first, rest = path[0], path[1:]
        if isinstance(value, Data):
            if first == b"data" and isinstance(to, bytes):
                return Data(value.about, to)
            about = put(value.about, path)
            return Data(about, value.data) if isinstance(about, dict) else value
        if isinstance(value, dict) and isinstance(first, bytes):
            return {**value, first: put(value.get(first, b"null"), rest)}
        if isinstance(value, list) and isinstance(first, int):
            return [put(part, rest) if place == first else part for place, part in enumerate(value)]
        raise TypeError(path)

    return {**objects, number: put(objects[number], path)}


PLAIN = document()
CONTENT = PLAIN[5]
assert isinstance(CONTENT, Data)
# What a reader sees of page 1, changed in one place each.
CHANGES: dict[str, Objects] = {
    "content": _at(
        PLAIN, 5, b"data", to=zlib.compress(zlib.decompress(CONTENT.data).replace(b"10 20 Td", b"14 24 Td"))
    ),
    "font file": _at(PLAIN, 9, b"data", to=letters(400)),
    "drawn letter": _at(PLAIN, 11, b"data", to=b"1000 0 0 0 900 900 d1 0 0 300 800 re f"),
    "picture": _at(PLAIN, 13, b"data", to=b"\x80\0"),
    "mask": _at(PLAIN, 14, b"data", to=b"\x20\xa0"),
    "form": _at(PLAIN, 15, b"data", to=b"/G gs 0 1 1 rg 100 10 20 20 re f 110 15 20 20 re f"),
    "group": _at(PLAIN, 15, b"/Matrix", 4, to=b"5"),
    "shading": _at(PLAIN, 16, b"/C0", 0, to=b"0.9"),
    "colour space": _at(PLAIN, 17, b"/C1", 1, to=b"1"),
    "transparency": _at(PLAIN, 18, b"/ca", to=b"0.1"),
    "link": _at(PLAIN, 19, b"/C", 2, to=b"1"),
    "layer shown": _at(PLAIN, 20, b"/D", b"/OFF", 0, to=Ref(22)),
    "layer used": _at(_at(PLAIN, 6, b"/Properties", b"/L", to=Ref(22)), 6, b"/Properties", b"/M", to=Ref(21)),
    "paper": _at(PLAIN, 2, b"/MediaBox", 2, to=b"160"),
    "cut": _at(PLAIN, 2, b"/CropBox", 3, to=b"100"),
    "turn": _at(PLAIN, 2, b"/Rotate", to=b"90"),
    "widths": _at(PLAIN, 10, b"/FontMatrix", 0, to=b"0.0005"),
}


@dataclass
class Writer:
    """Writes the objects of a document as a PDF, one place of it in an odd way: the nth place that takes the oddity
    named `odd`. `places` counts those it came to."""

    odd: str = ""
    nth: int = 0
    places: int = 0
    more: Objects = field(default_factory=dict)

    def here(self, odd: str) -> bool:
        """Whether this place, which takes the oddity `odd`, is the one written so."""
        if odd != self.odd:
            return False
        self.places += 1
        return self.places == self.nth + 1

    def name(self, name: bytes) -> bytes:
        """A name, with its first letter as hexadecimal digits where it is the odd one."""
        return b"/#%02x%s" % (name[1], name[2:]) if len(name) > 1 and self.here("escaped name") else name

    def value(self, value: Value) -> bytes:
        """What a value looks like in the file."""
        if isinstance(value, Ref):
            for odd, how in ODD_REFERENCES.items():
                if self.here(odd):
                    return how % value.number
            return b"%d 0 R" % value.number
        if isinstance(value, list):
            return b"[%s]" % b" ".join(map(self.value, value))
        if isinstance(value, dict):
            return b"<<%s>>" % b" ".join(self.entry(name, held) for name, held in value.items())
        if isinstance(value, bytes):
            return self.name(value) if value.startswith(b"/") else value
        raise TypeError(value)

    def entry(self, name: bytes, value: Value) -> bytes:
        """One entry of a dictionary."""
        if self.here("null"):
            value = b"null"
        elif self.here("left out"):
            return b""
        elif self.here("indirect") and not isinstance(value, Ref):
            number = 100 + len(self.more)
            self.more[number] = value
            value = Ref(number)
        told = b"%s %s" % (self.name(name), self.value(value))
        if self.here("null first"):
            return b"%s null %s" % (name, told)
        if self.here("null again"):
            return b"%s %s null" % (told, name)
        if self.here("another above"):
            return b"%s 23 0 R %s" % (name, told)
        for odd, more in ODD_PAGES.items():
            if name == b"/Parent" and self.here(odd):
                return b"%s %s" % (told, more)
        return told

    def object(self, value: Value) -> bytes:
        """What stands between `obj` and the end of an object, with the word that ends it."""
        end = b"\nendobj\n"
        if self.here("no endobj"):
            end = b"\n"
        if not isinstance(value, Data):
            return self.value(value) + end
        opened, length = b"\nstream\n", len(value.data)
        for odd, how in ODD_STREAMS.items():
            if self.here(odd):
                opened = how
        if self.here("length too small"):
            length -= 1
        if self.here("length too large"):
            length += 300
        about = {**value.about, b"/Length": b"%d" % length}
        return self.value(about) + opened + value.data + b"\nendstream" + end


ODD_REFERENCES = {
    "comment in a reference": b"%d %% 9\n 0 R",
    "signed reference": b"+%d 0 R",
    "zeros in a reference": b"00000000000%d 0 R",
    "another generation": b"%d 1 R",
    "reference and more": b"%d 0 R0",
}
ODD_STREAMS = {
    "comment before stream": b" % here\nstream\n",
    "blank after stream": b"\nstream \n",
    "comment after stream": b"\nstream % here\n",
    "only a return after stream": b"\nstream\r",
    "return and newline after stream": b"\nstream\r\n",
    "nothing before stream": b"stream\n",
}
ODD_PAGES = {  # what a page says itself of what it has from above, and it is nothing
    "no turn": b"/Rotate null",
    "half a turn": b"/Rotate 7.5",
    "no paper": b"/MediaBox null",
    "paper of three numbers": b"/MediaBox [0 0 100]",
    "no cut": b"/CropBox [/A /B /C /D]",
}
ODD_VALUES = ("escaped name", "null", "left out", "indirect", "null first", "null again", "another above")
ODD_OBJECTS = ("no endobj", "length too small", "length too large")
ODD_PLACES = (
    *("another number in the list", "two objects at one place", "free in the table", "another generation in the table"),
    *("row of an unknown kind", "row of a free object", "row of another place"),
    *("table that begins at 1", "table far from the end", "last word without a place", "places given twice"),
)
ODDITIES = (*ODD_REFERENCES, *ODD_STREAMS, *ODD_PAGES, *ODD_VALUES, *ODD_OBJECTS, *ODD_PLACES)


def plain_file(writer: Writer, objects: Objects, unused: Objects | None = None) -> bytes:
    """A PDF with a table of places. The objects `unused` stand in it too, as an older or half-saved version of the same
    numbers would, where no place leads."""
    out, places = b"%PDF-1.5\n", {}
    todo = dict(objects)
    while todo:
        for number, value in todo.items():
            places[number] = len(out)
            out += b"%d 0 obj\n" % number + writer.object(value)
        todo = {number: value for number, value in writer.more.items() if number not in places}
    for number, value in (unused or {}).items():
        out += b"%d 0 obj\n" % number + Writer().object(value)
    return out + table(writer, places, len(out))


def packed_file(writer: Writer, objects: Objects, unused: Objects | None = None) -> bytes:
    """A PDF as TeX writes it: what is no stream stands in a stream of objects, and the places in another stream."""
    out, places, loose = b"%PDF-1.5\n", {}, [number for number, value in objects.items() if isinstance(value, Data)]
    for number in loose:
        places[number] = (1, len(out), 0)
        out += b"%d 0 obj\n" % number + writer.object(objects[number])
    for number, value in (unused or {}).items():
        out += b"%d 0 obj\n" % number + Writer().object(value)
    inside = [number for number in objects if number not in loose]
    told = [writer.value(objects[number]) for number in inside]
    inside += list(writer.more)
    told += [Writer().value(value) for value in writer.more.values()]
    head, at = b"", 0
    for number, text in zip(inside, told, strict=True):
        head += b"%d %d " % (number + 50 * writer.here("another number in the list"), at)
        at += 0 if writer.here("two objects at one place") else len(text) + 1
    group: dict[bytes, Value] = {b"/Type": b"/ObjStm", b"/N": b"%d" % len(inside), b"/First": b"%d" % len(head)}
    group[b"/Filter"] = b"/FlateDecode"
    places |= {number: (2, 198, index) for index, number in enumerate(inside)} | {198: (1, len(out), 0)}
    out += b"198 0 obj\n" + writer.object(Data(group, zlib.compress(head + b"\n".join(told))))
    places[199] = (1, len(out), 0)
    rows = b""
    for kind, place, last in (row for _, row in sorted(places.items())):
        other = kind + 3 if writer.here("row of an unknown kind") else kind
        other = 0 if writer.here("row of a free object") else other
        rows += struct.pack(">BLB", other, place, last + writer.here("row of another place"))
    about: dict[bytes, Value] = {b"/Type": b"/XRef", b"/W": [b"1", b"4", b"1"], b"/Size": b"200", b"/Root": Ref(1)}
    about[b"/Index"] = [text for number in sorted(places) for text in (b"%d" % number, b"1")]
    return out + b"199 0 obj\n" + writer.object(Data(about, rows)) + b"startxref\n%d\n%%%%EOF\n" % places[199][1]


def table(writer: Writer, places: dict[int, int], at: int) -> bytes:
    """The table of places that stands at `at`, its trailer, and the end of the file."""
    rows = b""
    for number, place in sorted(places.items()):
        kind = b"f" if writer.here("free in the table") else b"n"
        rows += b"%d 1\n%010d %05d %s \n" % (number, place, writer.here("another generation in the table"), kind)
    rows = b"0 1\n0000000000 65535 f \n" + rows
    if writer.here("table that begins at 1"):
        last = max(places)
        rows = b"1 %d\n0000000000 65535 f \n" % (last + 1)
        rows += b"".join(
            b"%010d 00000 %s \n" % (places.get(n, 0), b"nf"[n not in places :][:1]) for n in range(1, last + 1)
        )
    more = b"/XRefStm 15" if writer.here("places given twice") else b""
    end = b"startxref\n%d\n%%%%EOF\n" % at
    if writer.here("table far from the end"):
        end += b"%" * 1100 + b"\n"
    if writer.here("last word without a place"):
        end += b"startxref\n%%EOF\n"
    return b"xref\n%strailer\n<< /Size 200 /Root 1 0 R %s >>\n%s" % (rows, more, end)


def pictures(pdf: bytes, folder: Path) -> list[bytes]:
    """The pixels of both pages of pdf as one pdftoppm draws them, page 1 first; b"" for a page it does not draw."""
    file = folder / "drawn.pdf"
    file.write_bytes(pdf)
    drawn = subprocess.run(
        ["pdftoppm", "-r", "40", "-cropbox", "-f", "1", "-l", "2", str(file)],
        capture_output=True,
        check=False,
        timeout=30,
    ).stdout
    split = drawn.find(b"P6\n", 1)
    return [drawn, b""] if split < 0 else [drawn[:split], drawn[split:]]


FILES = (plain_file, packed_file)


@unittest.skipUnless(shutil.which("pdftoppm"), "needs pdftoppm")
class OneDigestOnePicture(unittest.TestCase):
    """What page_digests says of two PDFs against what pdftoppm draws of them."""

    def setUp(self):
        """A folder for the PDFs that are drawn, and what was drawn of each."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.drawn: dict[bytes, list[bytes]] = {}

    def pictures(self, pdf: bytes) -> list[bytes]:
        """The pixels of both pages, drawn once."""
        if pdf not in self.drawn:
            self.drawn[pdf] = pictures(pdf, self.folder)
        return self.drawn[pdf]

    def test_every_change_a_reader_sees_changes_the_digest(self):
        """In a PDF written as it should be every page is told, and the changes are ones pdftoppm draws."""
        for write in FILES:
            before = write(Writer(), PLAIN)
            told = page_digests(before)
            self.assertNotIn(None, told)
            for name, objects in CHANGES.items():
                with self.subTest(write.__name__, change=name):
                    after = write(Writer(), objects)
                    now = page_digests(after)
                    self.assertNotIn(None, now)
                    self.assertNotEqual(self.pictures(after)[0], self.pictures(before)[0])
                    self.assertNotEqual(now[0], told[0])
                    # what comes from the folder of pages, and what the document says of its layers, is every page's
                    self.assertEqual(now[1] == told[1], name not in ("paper", "cut", "turn", "layer shown"))

    def test_no_odd_way_of_writing_hides_a_change(self):
        """For each oddity, at places and with changes drawn by lot: the change made in what the page uses, and in older
        versions of its objects, which a renderer comes to when it has to look for the objects itself."""
        rows = random.Random(1226)
        for write in FILES:
            for odd in ODDITIES:
                counting = Writer(odd, -9)
                write(counting, PLAIN)
                for nth in rows.sample(range(counting.places), min(3, counting.places)):
                    before = write(Writer(odd, nth), PLAIN)
                    beside = write(Writer(odd, nth), PLAIN, PLAIN)
                    for name in rows.sample(sorted(CHANGES), 6):
                        self.compare(before, write(Writer(odd, nth), CHANGES[name]), (write.__name__, odd, nth, name))
                    name = rows.choice(sorted(CHANGES))
                    after = write(Writer(odd, nth), PLAIN, CHANGES[name])
                    self.compare(beside, after, (write.__name__, odd, nth, name, "unused"))

    def compare(self, before: bytes, after: bytes, what: object) -> None:
        """Pages of one digest must have one picture."""
        for page, (one, other) in enumerate(zip(page_digests(before), page_digests(after), strict=False)):
            if one is not None and one == other:
                self.assertTrue(self.pictures(before)[page] == self.pictures(after)[page], (what, page + 1))


if __name__ == "__main__":
    unittest.main()
