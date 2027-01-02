"""The two copies of a Word document that LibreOffice prints: the one people see and the marked one.

In the marked copy the text of every paragraph has a colour of its own, made from its number. A colour changes neither a
line nor a page, so it prints as the other copy does, and the colour of each printed piece says which paragraph it came
from (limn.builds.office_parse.coloured_pieces). Nobody sees the marked copy.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TypeAlias
from xml.sax.saxutils import escape

from limn.platform.docx_colours import NO_PARAGRAPH, colour_of
from limn.platform.docx_text import WORD, body_parts, margin_parts, read_margin, read_parts
from limn.platform.paragraph_parts import Meter
from limn.platform.xml_paragraphs import Run, XmlParagraph
from limn.platform.zip_parts import Package, past, walk

Change: TypeAlias = tuple[int, int, bytes]  # the bytes from start to end of the part give way to these

# The elements whose runs LibreOffice prints in a colour of its own choice: runs that were inserted or moved while changes
# were tracked take their author's, a link takes its style's when more text in that style touches it, and some versions
# print a content control in black. An empty element of these names marks something else.
_WRAPPERS = ("ins", "moveTo", "hyperlink")
_CONTROL = ("sdt", "sdtContent")
_SETTINGS = ("sdtPr", "sdtEndPr")  # what a content control says of itself, which has no meaning outside of one
# Where a content control itself was inserted, deleted or moved while changes were tracked. LibreOffice takes all text up
# to the end of the document for changed when the control is gone, and Word prints the text as it is.
_CONTROL_CHANGES = tuple(
    "customXml%sRange%s" % (what, end) for what in ("Ins", "Del", "MoveFrom", "MoveTo") for end in ("Start", "End")
)
_LINK_FIELD = re.compile(r"\s*HYPERLINK\b", re.IGNORECASE)  # how the instruction of a field that makes a link starts


def shown_copy(raw: bytes) -> bytes:
    """The copy people see: a .docx file's bytes with its content controls as ordinary text. LibreOffice 7.3 prints the
    instruction of a field in a control before the field's text, `PAGE \\* MERGEFORMAT30` for the page number of a
    footer. Raises Unreadable for a file whose parts cannot be read."""
    package = Package(raw, Meter())
    changed: dict[str, bytes] = {}
    for name in (*body_parts(package), *margin_parts(package)):
        part = package.read(name)
        if (b"sdt" in part or b"customXml" in part) and (changes := _unwrapped(part, ())):
            changed[name] = _rewritten(part, changes)
    return package.rewritten(changed) if changed else raw


def marked_copy(raw: bytes) -> bytes:
    """The coloured copy of a .docx file's bytes. Raises Unreadable as read_parts does."""
    changed: dict[str, bytes] = {}
    number = 0
    for part, paragraphs in read_parts(raw):
        numbered: list[tuple[XmlParagraph, int]] = []
        for paragraph in paragraphs:
            number += 1
            numbered.append((paragraph, colour_of(number)))
        if paragraphs:
            changed[paragraphs[0].source] = _coloured(part, numbered)
    meter = Meter()
    package = Package(raw, meter)
    for name in margin_parts(package):
        part, paragraphs = read_margin(package, name, meter)
        changed[name] = _coloured(part, [(paragraph, NO_PARAGRAPH) for paragraph in paragraphs])
    return package.rewritten(changed)


@dataclass
class _Control:
    """A content control that is open in a walk: the changes that take its tags away, and whether it is bound."""

    changes: list[Change] = field(default_factory=list)
    bound: bool = False


@dataclass
class _Field:
    """A field that is open in a walk: its instruction so far, and the changes that take away all but what it shows."""

    instruction: list[str] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)


class _Fields:
    """Collects from a walk the changes that let the text of fields be printed in the colour of its paragraph.

    Of a field that makes a link only the text it shows stays, because LibreOffice prints that text in the colour of
    links. Under a name LibreOffice does not know, the field would keep the colour of its text, but its marks would take
    a place of their own in the line. A field written as one element, such as the number of a caption, gets the marks of
    one that is written as runs: LibreOffice prints what it works out for a field as the run of the first mark looks,
    and one element has no such run."""

    def __init__(self, part: bytes, colours: Mapping[int, int]) -> None:
        """Begin the walk of part. colours are those of the paragraphs that start at these offsets."""
        self.changes: list[Change] = []
        self._part: bytes = part
        self._colours: Mapping[int, int] = colours
        self._paragraphs: list[int | None] = []  # the colour of each open one
        self._fields: list[_Field] = []
        self._simple: list[tuple[int, bytes, bytes] | None] = []  # of each open one: its start and what its tags become
        self._at: int = 0  # the start of the open mark or instruction
        self._ends: bool = False  # the open mark is a field's last
        self._words: list[str] | None = None  # of the open instruction

    def opened(self, space: str, name: str, prefix: str, values: Mapping[str, str], at: int) -> None:
        """Note the start of a paragraph or of a part of a field."""
        if space not in WORD:
            return
        if name == "p":
            self._paragraphs.append(self._colours.get(at))
        elif name == "fldSimple":
            colour = self._paragraphs[-1] if self._paragraphs else None
            self._simple.append(None if colour is None else (at, *_as_runs(prefix, values.get("instr", ""), colour)))
        elif name == "fldChar":
            self._at, self._ends = at, values.get("fldCharType") == "end"
            if values.get("fldCharType") == "begin":
                self._fields.append(_Field())
        elif name == "instrText" and self._fields:
            self._at, self._words = at, self._fields[-1].instruction

    def closed(self, space: str, name: str, at: int) -> None:
        """Note the end of a paragraph or of a part of a field, and with a field's last mark whether it makes a link."""
        if space not in WORD:
            return
        if name == "p":
            self._paragraphs.pop()
        elif name == "fldSimple":
            if (field := self._simple.pop()) is not None:
                start, before, behind = field
                if start == at:
                    self.changes.append((start, past(self._part, start), before + behind))
                else:
                    self.changes += [(start, past(self._part, start), before), (at, past(self._part, at), behind)]
        elif name in ("fldChar", "instrText") and self._fields:
            self._words = None
            self._fields[-1].changes.append((self._at, past(self._part, at), b""))
            if (
                name == "fldChar"
                and self._ends
                and _LINK_FIELD.match("".join((done := self._fields.pop()).instruction))
            ):
                self.changes += done.changes

    def characters(self, text: str, _at: int) -> None:
        """Gather an instruction."""
        if self._words is not None:
            self._words.append(text)


def _as_runs(prefix: str, instruction: str, colour: int) -> tuple[bytes, bytes]:
    """What stands before and behind the text of a field with this instruction, written as runs: nothing for a link."""
    if _LINK_FIELD.match(instruction):
        return b"", b""
    name = prefix + ":" if prefix else ""
    run = "<%sr><%srPr>%s</%srPr>%%s</%sr>" % (name, name, _colour_element(name, colour), name, name)
    begin, separate, end = (
        run % '<%sfldChar %sfldCharType="%s"/>' % (name, name, kind) for kind in ("begin", "separate", "end")
    )
    said = run % ("<%sinstrText>%s</%sinstrText>" % (name, escape(instruction), name))
    return (begin + said + separate).encode(), end.encode()


class _Wrappers:
    """Collects from a walk the changes that make content controls, and the wrappers it is given, ordinary text.

    A control bound to a value the file keeps elsewhere (`dataBinding`), such as the document's title, stays a control:
    LibreOffice prints that value in it, which can take more or fewer lines than the text that stands there, and would
    put every line behind it at another place than on the page people see."""

    def __init__(self, part: bytes, wrappers: tuple[str, ...]) -> None:
        """Begin the walk of part. wrappers are the names of the other elements whose tags go."""
        self.changes: list[Change] = []
        self._part: bytes = part
        self._wrappers: tuple[str, ...] = wrappers
        self._going: tuple[str, ...] = (*wrappers, *_CONTROL, *_SETTINGS, *_CONTROL_CHANGES)
        self._starts: list[int] = []  # of the open elements that may go
        self._controls: list[_Control] = []

    def opened(self, space: str, name: str, _prefix: str, _values: Mapping[str, str], at: int) -> None:
        """Note the start of an element that may go."""
        if name == "dataBinding" and self._controls:
            self._controls[-1].bound = True
        if space not in WORD or name not in self._going:
            return
        self._starts.append(at)
        if name == "sdt":
            self._controls.append(_Control())

    def closed(self, space: str, name: str, at: int) -> None:
        """Note what goes with an element that ends."""
        if space not in WORD or name not in self._going:
            return
        start = self._starts.pop()
        if name in _SETTINGS or name in _CONTROL_CHANGES:
            gone = [(start, past(self._part, at), b"")]
        elif start == at:
            gone = []
        else:
            gone = [(start, past(self._part, start), b""), (at, past(self._part, at), b"")]
        if name in self._wrappers or name in _CONTROL_CHANGES or not self._controls:
            self.changes += gone
            return
        self._controls[-1].changes += gone
        if name == "sdt" and not (control := self._controls.pop()).bound:
            self.changes += control.changes

    def characters(self, _text: str, _at: int) -> None:
        """Text stays."""


def _unwrapped(part: bytes, wrappers: tuple[str, ...]) -> list[Change]:
    """The changes that make the part's content controls and these wrappers ordinary text."""
    found = _Wrappers(part, wrappers)
    walk(part, found)
    return found.changes


def _coloured(part: bytes, coloured: Iterable[tuple[XmlParagraph, int]]) -> bytes:
    """The part with the runs of each paragraph in its colour, and tracked insertions, links and content controls as
    ordinary text."""
    changes = _unwrapped(part, _WRAPPERS)
    paragraphs = list(coloured)
    fields = _Fields(part, {paragraph.start: colour for paragraph, colour in paragraphs})
    walk(part, fields)
    changes += fields.changes
    for paragraph, colour in paragraphs:
        changes += [(*paragraph.former, b"")] if paragraph.former is not None else []
        for run in paragraph.runs:
            changes += _colour(part, run, colour, not run.inserted and (paragraph.former or run.former) is not None)
    return _rewritten(part, changes)


def _rewritten(part: bytes, changes: Iterable[Change]) -> bytes:
    """The part with the changes made, but those inside of what another one took out."""
    out: list[bytes] = []
    at = 0
    for start, end, text in sorted(changes):
        if start < at:
            continue  # inside of something that went as a whole
        out += (part[at:start], text)
        at = end
    out.append(part[at:])
    return b"".join(out)


def _colour_element(name: str, value: int) -> str:
    """The element of a run's properties that gives it this colour; name is the prefix of Word's names, with its colon."""
    return '<%scolor %sval="%06X"/>' % (name, name, value)


def _colour(part: bytes, run: Run, value: int, changed: bool) -> list[Change]:
    """The changes that colour a run: the bytes each replaces and what stands there after. LibreOffice prints a tracked
    insertion underlined and what a tracked change gave another look bold, both in the author's colour. The record of
    the change goes, and with it that colour; the look stays, because bold letters are wider."""
    name = run.prefix + ":" if run.prefix else ""
    colour = _colour_element(name, value)
    look = '<%su %sval="single"/>' % (name, name) if run.inserted else ""
    look += "<%sb/><%sbCs/>" % (name, name) if changed else ""
    if run.style is None or run.style_inner is None:  # none, or <w:rPr/>
        at = (run.inner, run.inner) if run.style is None else run.style
        return [(*at, ("<%srPr>%s%s</%srPr>" % (name, colour, look, name)).encode())]
    changes: list[Change] = [(*(run.colour or (run.style_inner, run.style_inner)), colour.encode())]
    if run.former is not None:
        changes.append((*run.former, b""))
    if look:  # behind what the run says of itself, which it takes the place of
        end = part.rindex(b"</", *run.style)
        changes.append((end, end, look.encode()))
    return changes
