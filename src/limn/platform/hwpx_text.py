"""The paragraphs of a .hwpx document, read with the standard library: a zip file with one XML part for each section."""

import re
from collections.abc import Mapping

from limn.platform.paragraph_parts import Box, Caption, Cell, Margin, Meter, Note, Paragraph, Unreadable
from limn.platform.xml_paragraphs import Fixed, Row, Run, Written, XmlParagraph
from limn.platform.zip_parts import Package, past, walk

SECTION_RE = re.compile(r"Contents/section(\d{1,5})\.xml")
SPACES = ("tab", "lineBreak", "nbSpace", "fwSpace")


def read_hwpx(raw: bytes) -> list[Paragraph]:
    """The paragraphs of a .hwpx file's bytes, in file order. Raises Unreadable."""
    return [paragraph.plain() for part in read_sections(raw) for paragraph in part[1]]


def read_sections(raw: bytes) -> list[tuple[bytes, list[XmlParagraph]]]:
    """For each section, its part's bytes and its paragraphs with their offsets in it. Raises Unreadable."""
    meter = Meter()
    package = Package(raw, meter)
    if "META-INF/manifest.xml" in package.names and b"encryption-data" in package.read("META-INF/manifest.xml"):
        raise Unreadable("the document has a password: save a copy without one")
    numbers = sorted((int(found[1]), name) for name in package.names if (found := SECTION_RE.fullmatch(name)))
    if not numbers:
        raise Unreadable("not a HWPX document: it has no section")
    out: list[tuple[bytes, list[XmlParagraph]]] = []
    for section, (_, name) in enumerate(numbers):
        part = package.read(name)
        walker = _Section(part, name, section, meter)
        walk(part, walker)
        for paragraph in walker.paragraphs:
            meter.add_text(paragraph.text)
        out.append((part, walker.paragraphs))
    return out


class _Section:
    """Collects the paragraphs of one section part from a walk."""

    def __init__(self, part: bytes, name: str, section: int, meter: Meter) -> None:
        """Begin the part's walk."""
        self.paragraphs: list[XmlParagraph] = []
        self._part: bytes = part
        self._name: str = name
        self._section: int = section
        self._meter: Meter = meter
        self._path: list[str] = []  # local names of the open elements, '' for one of another namespace
        self._rows: list[Row] = [Row()]
        self._open: list[XmlParagraph] = []
        self._cells: list[Row | None] = []  # for each open table cell, its row of paragraphs
        self._boxes: list[int] = []  # for each open paragraph, the boxes of its last control
        self._words: str | None = None  # the characters gathered since the last tag inside a text element
        self._from: int = 0
        self._text_tag: int = 0

    def opened(self, space: str, name: str, prefix: str, values: Mapping[str, str], at: int) -> None:
        """Note the start of an element."""
        own = name if space.endswith("/paragraph") else ""
        parent = self._path[-1] if self._path else ""
        self._path.append(own)
        self._flush(at)
        if own == "p":
            self._paragraph(prefix, at)
            return
        if not self._open or not own:
            return
        held = self._open[-1]
        if own == "run" and parent == "p":
            held.runs.append(Run(at, past(self._part, at), prefix))
        elif parent == "run" and own not in ("t", "ctrl") or parent == "ctrl":
            held.controls += 1
            held.atoms.append(Fixed())
            self._boxes[-1] = 0
        elif own == "t":
            self._text_tag = at
            self._begin(at)
        elif parent == "t":
            held.atoms.append(Fixed(" " if own in SPACES else ""))
        elif own == "tc":
            self._cells.append(None)
        elif own == "subList":
            self._sublist(parent, held)
        elif own == "cellAddr" and parent == "tc" and (row := self._cells[-1]) is not None:
            row.part = Cell(_number(values.get("rowAddr")), _number(values.get("colAddr")))

    def _sublist(self, parent: str, held: XmlParagraph) -> None:
        """Begin a row of paragraphs in the control the walk is in."""
        row = Row(held, held.controls - 1)
        if parent == "tc":
            self._cells[-1] = row
        elif parent == "caption":
            row.part = Caption()
        elif parent in ("footNote", "endNote"):
            row.part = Note()
        elif parent in ("header", "footer"):
            row.part = Margin()
        elif parent == "drawText":
            row.part = Box(self._boxes[-1])
            self._boxes[-1] += 1
        self._rows.append(row)

    def _paragraph(self, prefix: str, at: int) -> None:
        """Open a paragraph in the current row."""
        row = self._rows[-1]
        paragraph = XmlParagraph(self._name, row, row.count, at, past(self._part, at), prefix, section=self._section)
        row.count += 1
        self._meter.add_paragraph(len(self._rows) - 1)
        self.paragraphs.append(paragraph)
        self._open.append(paragraph)
        self._boxes.append(0)

    def closed(self, _space: str, _name: str, at: int) -> None:
        """Note the end of an element."""
        own = self._path.pop()
        self._flush(at)
        if own == "p":
            paragraph = self._open.pop()
            self._boxes.pop()
            paragraph.close, paragraph.end = at, past(self._part, at)
        elif own == "subList" and self._open:
            self._rows.pop()
        elif own == "tc" and self._open:
            self._cells.pop()
        elif self._open and self._path and self._path[-1] == "t":
            self._begin(at)

    def _begin(self, at: int) -> None:
        """Gather characters from just past the tag at `at`."""
        self._words, self._from = "", past(self._part, at)

    def _flush(self, at: int) -> None:
        """Keep the characters gathered up to the tag at `at`."""
        if self._words is not None and self._open:
            if self._from <= at:
                self._open[-1].atoms.append(Written(self._words, self._from, at, self._text_tag))
            self._words = None

    def characters(self, text: str, _at: int) -> None:
        """Gather text that stands directly in a text element."""
        if self._words is not None:
            self._words += text


def _number(value: str | None) -> int:
    """A cell's row or column. Unreadable when it is no number."""
    if value is None or not value.isascii() or not value.isdigit() or len(value) > 9:
        raise Unreadable("the file is damaged: a table cell has no place")
    return int(value)
