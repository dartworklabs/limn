"""The paragraphs of a Word (.docx) document, read with the standard library: the main part in order, with table cells
and text boxes where they are anchored, then the footnotes and the endnotes.

A page header or footer lies in a part of its own and is not read. Text of a tracked deletion does not count; text of a
tracked insertion does, and an edit leaves it alone, as it does the result of a field and the text of a content control
that is bound to a value elsewhere in the file. An equation reads as nothing.
"""

import posixpath
from collections.abc import Mapping
from string import hexdigits

from limn.platform.paragraph_parts import Box, Cell, HasPasswordOrIsOld, Meter, Note, Paragraph, Unreadable
from limn.platform.xml_paragraphs import Fixed, Link, Row, Run, Written, XmlParagraph
from limn.platform.zip_parts import Package, past, walk

WORD = (
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
)
COMPATIBILITY = "http://schemas.openxmlformats.org/markup-compatibility/2006"
SKIPPED = ("del", "moveFrom", "rt")  # what stands in these is not printed as the paragraph's text
LOCKED = ("ins", "moveTo", "fldSimple")
QUIET = ("rPr", "lastRenderedPageBreak", "softHyphen")  # children of a run that print nothing and hold no place
HOLDERS = (
    "p",
    "r",
    "hyperlink",
    "ins",
    "moveTo",
    "smartTag",
    "customXml",
    "sdtContent",
    "fldSimple",
    "bdo",
    "dir",
)  # of what is printed
# Children of a run that make its look that of a mark, such as the raised number of a note
MARKS = ("footnoteReference", "endnoteReference", "footnoteRef", "endnoteRef", "commentReference", "fldChar")
NOTE_PARTS = ("footnotes", "endnotes")


def read_docx(raw: bytes) -> list[Paragraph]:
    """The paragraphs of a .docx file's bytes, in the order of their numbers. Raises Unreadable."""
    return [paragraph.plain() for part in read_parts(raw) for paragraph in part[1]]


def read_parts(raw: bytes) -> list[tuple[bytes, list[XmlParagraph]]]:
    """For the main part and each notes part, its bytes and its paragraphs with their offsets in it."""
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise HasPasswordOrIsOld(
            "the document has a password or is an old .doc file: save it as .docx without a password"
        )
    meter = Meter()
    package = Package(raw, meter)
    out: list[tuple[bytes, list[XmlParagraph]]] = []
    for name in body_parts(package):
        part = package.read(name)
        walker = _Part(part, name, meter, len(out))
        walk(part, walker)
        for paragraph in walker.paragraphs:
            meter.add_text(paragraph.text)
        out.append((part, walker.paragraphs))
    if not out[0][1]:
        raise Unreadable("the document has no body")
    return out


def body_parts(package: Package) -> list[str]:
    """The names of the main part and, behind it, of the notes parts there are. Unreadable when there is no main part."""
    main = _related(package, "", ("officeDocument",)).get("officeDocument")
    if main is None:
        raise Unreadable("not a Word document: it names no main part")
    notes = _related(package, main, NOTE_PARTS)
    return [main, *(notes[kind] for kind in NOTE_PARTS if kind in notes)]


def margin_parts(package: Package) -> list[str]:
    """The names of the parts that hold page headers and footers."""
    found = [name for name in package.names if posixpath.basename(name).startswith(("header", "footer"))]
    return [name for name in found if name.endswith(".xml")]


def read_margin(package: Package, name: str, meter: Meter) -> tuple[bytes, list[XmlParagraph]]:
    """A page header's or footer's part and its paragraphs, which have no number. meter counts those of all of them."""
    part = package.read(name)
    walker = _Part(part, name, meter)
    walk(part, walker)
    return part, walker.paragraphs


class _Relations:
    """Collects the parts a relationships part names, by the last word of their kind."""

    def __init__(self, folder: str) -> None:
        """Names are relative to folder."""
        self.found: dict[str, str] = {}
        self._folder: str = folder

    def opened(self, _space: str, name: str, _prefix: str, values: Mapping[str, str], _at: int) -> None:
        """Keep one relationship inside the file."""
        if name == "Relationship" and values.get("TargetMode") != "External":
            target = values.get("Target", "")
            joined = target.lstrip("/") if target.startswith("/") else posixpath.join(self._folder, target)
            self.found.setdefault(values.get("Type", "").rpartition("/")[2], posixpath.normpath(joined))

    def closed(self, _space: str, _name: str, _at: int) -> None:
        """Nothing to do at an end."""

    def characters(self, _text: str, _at: int) -> None:
        """A relationship holds no text."""


def _related(package: Package, source: str, kinds: tuple[str, ...]) -> dict[str, str]:
    """The parts of these kinds that `source` ('' for the file itself) names."""
    folder, base = posixpath.split(source)
    listing = posixpath.join(folder, "_rels", base + ".rels")
    if listing not in package.names:
        return {}
    relations = _Relations(folder)
    walk(package.read(listing), relations)
    return {kind: name for kind, name in relations.found.items() if kind in kinds and name in package.names}


class _Part:
    """Collects the paragraphs of one part from a walk."""

    def __init__(self, part: bytes, name: str, meter: Meter, section: int = 0) -> None:
        """Begin the part's walk; section is the number its paragraphs' places begin with."""
        self._section: int = section
        self.paragraphs: list[XmlParagraph] = []
        self._part: bytes = part
        self._name: str = name
        self._meter: Meter = meter
        self._path: list[str] = []  # local names of the open Word elements, '' for any other
        self._rows: list[Row] = [Row()]
        self._open: list[XmlParagraph] = []
        self._tables: list[list[int]] = []  # for each open table, the row and the column reached
        self._skipped: int = 0  # open elements whose content is not read
        self._locked: int = 0  # open elements whose text is read but not edited
        self._fields: int = 0  # complex fields open here; one can run over many paragraphs
        self._bound: list[bool] = []  # for each open content control, whether it or one round it is bound
        self._words: list[str] | None = None
        self._arriving: Meter = Meter()  # stops text that is too long before it is put together
        self._text_tag: int = 0
        self._spaced: bool = False

    def opened(self, space: str, name: str, prefix: str, values: Mapping[str, str], at: int) -> None:
        """Note the start of an element."""
        own = name if space in WORD else ""
        parent = self._path[-1] if self._path else ""
        self._path.append("Fallback" if space == COMPATIBILITY and name == "Fallback" else own)
        if self._path[-1] == "Fallback" or own in SKIPPED:
            if self._open and parent != "rPr":
                self._open[-1].atoms.append(Fixed())
            self._skipped += 1
        if self._skipped:
            return
        if name == "dataBinding" and self._bound:  # of Word's own namespace or of a later one
            self._bound[-1] = True
            if self._open and self._open[-1].row is self._rows[-1]:
                self._open[-1].worked_out = True
            return
        if not own:
            if self._open and parent in HOLDERS:
                self._open[-1].atoms.append(Fixed())  # an equation, or a drawing in more than one form
            return
        if own in LOCKED:
            self._locked += 1
        if own == "p":
            self._paragraph(prefix, at)
        elif own == "sdt":
            self._bound.append(self._in_bound())
        elif own in ("tbl", "tr", "tc", "txbxContent", "footnote", "endnote"):
            self._holder(own)
        elif self._open:
            self._inside(own, parent, prefix, values, at)

    def _holder(self, own: str) -> None:
        """Begin something that holds paragraphs, or a part of a table."""
        outer = self._open[-1] if self._open else self._rows[-1].outer
        if own == "tbl":
            self._tables.append([-1, -1])
            self._rows[-1].tables += 1
        elif own == "tr" and self._tables:
            self._tables[-1] = [self._tables[-1][0] + 1, -1]
        elif own == "tc" and self._tables:
            self._tables[-1][1] += 1
            self._rows.append(Row(self._anchor(), self._rows[-1].tables - 1, Cell(*self._tables[-1])))
        elif own == "txbxContent":
            self._rows.append(Row(outer, 0 if outer is None else outer.controls, Box(0)))
            if outer is not None:
                outer.controls += 1
        elif own in ("footnote", "endnote"):
            anchor = self._anchor()
            self._rows[-1].count += 1
            self._rows.append(Row(anchor, 0, Note(own == "endnote")))

    def _anchor(self) -> XmlParagraph:
        """What the place of a table cell or a note starts from: a table lies between paragraphs, so it takes the
        number of the paragraph that would stand there."""
        row = self._rows[-1]
        return XmlParagraph(self._name, row, row.count, 0, 0, "", section=self._section)

    def _paragraph(self, prefix: str, at: int) -> None:
        """Open a paragraph in the current row."""
        row = self._rows[-1]
        paragraph = XmlParagraph(self._name, row, row.count, at, past(self._part, at), prefix, section=self._section)
        row.count += 1
        paragraph.worked_out = self._fields > 0 or self._in_bound()
        self._meter.add_paragraph(len(self._rows) - 1)
        self.paragraphs.append(paragraph)
        self._open.append(paragraph)

    def _in_bound(self) -> bool:
        """Whether what stands here is the text of a content control that is bound to a value kept elsewhere in the
        file, such as the document's title: Word and LibreOffice print that value in its place."""
        return bool(self._bound) and self._bound[-1]

    def _in_any(self, *names: str) -> bool:
        """Whether what stands here is part of an element of one of these names, inside the innermost paragraph."""
        inside = self._path[len(self._path) - self._path[::-1].index("p") :] if "p" in self._path else []
        return any(name in inside for name in names)

    def _guarded(self) -> bool:
        """Whether text here belongs to a field, a tracked change or a bound content control."""
        return self._locked > 0 or self._fields > 0 or self._in_bound()

    def _inside(self, own: str, parent: str, prefix: str, values: Mapping[str, str], at: int) -> None:
        """Note an element inside the innermost paragraph."""
        held = self._open[-1]
        held.worked_out |= own in ("fldChar", "fldSimple")
        if own == "r":
            marks = self._fields > 0 or self._in_any("hyperlink", "fldSimple")
            inserted = self._in_any("ins", "moveTo")
            held.runs.append(Run(at, past(self._part, at), prefix, marks=marks, inserted=inserted))
        elif own == "hyperlink":
            held.link = Link(at, len(held.atoms))
        elif own == "sectPr" and parent == "pPr":
            held.breaks_section = True
        elif own == "color" and parent == "rPr" and self._path[-3:-2] == ["r"]:
            held.runs[-1].colour = (at, at)
        elif own == "vertAlign" and parent == "rPr" and self._path[-3:-2] == ["r"]:
            held.runs[-1].marks |= values.get("val") != "baseline"
        elif own == "rPr" and parent == "r":
            held.runs[-1].style = (at, at)
            inner = past(self._part, at)
            held.runs[-1].style_inner = None if self._part[inner - 2 : inner] == b"/>" else inner
        elif own == "rPrChange" and parent == "rPr" and self._path[-3:-2] == ["r"]:
            held.runs[-1].former = (at, at)
        elif own == "pPr" and parent == "p":
            held.properties = (at, at)
        elif own == "pPrChange" and parent == "pPr":
            held.former = (at, at)
        elif parent == "r" and own == "t":
            self._words, self._text_tag = [], at
            self._spaced = values.get("space") == "preserve"
        elif parent == "r" and own not in QUIET:
            held.runs[-1].marks |= own in MARKS
            if own == "fldChar":
                turn = {"begin": 1, "end": -1}.get(values.get("fldCharType", ""), 0)
                self._fields = max(0, self._fields + turn)
            held.atoms.append(Fixed(_reads_as(own, values)))

    def closed(self, _space: str, _name: str, at: int) -> None:
        """Note the end of an element."""
        own = self._path.pop()
        if self._skipped:
            if own == "Fallback" or own in SKIPPED:
                self._skipped -= 1
            return
        if own in LOCKED:
            self._locked -= 1
        elif own == "sdt":
            self._bound.pop()
        elif own == "p":
            paragraph = self._open.pop()
            paragraph.close, paragraph.end = at, past(self._part, at)
            paragraph.open_end = self._guarded()
        elif own in ("tc", "txbxContent", "footnote", "endnote") and len(self._rows) > 1:
            self._rows.pop()
        elif own == "tbl" and self._tables:
            self._tables.pop()
        elif self._open:
            self._leave(own, at)

    def _leave(self, own: str, at: int) -> None:
        """Note the end of an element inside the innermost paragraph."""
        held = self._open[-1]
        parent = self._path[-1] if self._path else ""
        if own == "t" and self._words is not None:
            fixed, words = self._guarded(), "".join(self._words)
            start = past(self._part, self._text_tag)
            written = Written(words, start, max(start, at), self._text_tag, self._spaced, held.link)
            held.atoms.append(Fixed(words) if fixed or at < start else written)
            self._words = None
        elif own == "hyperlink" and held.link is not None:
            held.link.end, held.link.last = past(self._part, at), len(held.atoms)
            held.link = None
        elif own == "color" and parent == "rPr" and self._path[-2:-1] == ["r"]:
            held.runs[-1].colour = (held.runs[-1].colour or (at, at))[0], past(self._part, at)
        elif own == "rPr" and parent == "r":
            held.runs[-1].style = (held.runs[-1].style or (at, at))[0], past(self._part, at)
        elif own == "rPrChange" and parent == "rPr" and self._path[-2:-1] == ["r"]:
            held.runs[-1].former = (held.runs[-1].former or (at, at))[0], past(self._part, at)
        elif own == "pPr" and parent == "p":
            held.properties = (held.properties or (at, at))[0], past(self._part, at)
        elif own == "pPrChange" and parent == "pPr":
            held.former = (held.former or (at, at))[0], past(self._part, at)

    def characters(self, text: str, _at: int) -> None:
        """Gather text that stands in a text element."""
        if self._words is not None and not self._skipped:
            self._arriving.add_text(text)
            self._words.append(text)


def _reads_as(own: str, values: Mapping[str, str]) -> str:
    """What an element of a run that holds no characters of its own reads as."""
    if own in ("tab", "cr", "ptab") or own == "br" and values.get("type", "textWrapping") == "textWrapping":
        return " "
    if own == "noBreakHyphen":
        return "-"
    if own == "sym":
        code = values.get("char", "")
        sign = int(code, 16) if len(code) == 4 and set(code) <= set(hexdigits) else 0xD800
        return "" if 0xD800 <= sign < 0xE000 else chr(sign)
    return ""
