"""The paragraphs of an XML part with the bytes each one is made of, so that an editor can change one of them alone."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypeAlias

from limn.platform.paragraph_parts import Elsewhere, Inside, Paragraph, Part, Place, flat


@dataclass
class Link:
    """A link inside one paragraph: the bytes it takes, and which of the paragraph's atoms stand in it. end is 0 while
    the link is open, and stays so when it runs into the next paragraph."""

    start: int
    first: int
    name: str | None = None  # by which the mark that ends it names it, in .hwpx
    end: int = 0
    last: int = 0


@dataclass(frozen=True)
class Written:
    """Characters written plainly at bytes start to end of the part, which other characters may take the place of.
    tag is the offset of the element that holds them; spaced says that the element keeps spaces at its ends; link is
    the link of the same paragraph that they stand in."""

    text: str
    start: int
    end: int
    tag: int
    spaced: bool = True
    link: Link | None = None


@dataclass(frozen=True)
class Fixed:
    """Something between the characters that an edit must leave alone - a tab, a line break, a field, a picture, a
    footnote's mark, an equation, a tracked change - with the text it reads as."""

    text: str = ""


Atom: TypeAlias = Written | Fixed


@dataclass
class Run:
    """One run of a paragraph: the offsets of its start tag and of what follows it, the prefix of its element's name,
    and the byte ranges of its properties element, of the colour in it and of the record of its look before a tracked
    change, when it has them. marks says that its look is that of a mark or a link in a Word paragraph and not of the
    paragraph's text, inserted that it was put or moved in while changes were tracked."""

    start: int
    inner: int
    prefix: str
    style: tuple[int, int] | None = None
    style_inner: int | None = None  # where the properties' content begins; None for an element without content
    colour: tuple[int, int] | None = None
    marks: bool = False
    former: tuple[int, int] | None = None
    inserted: bool = False


@dataclass
class Row:
    """A row of paragraphs that follow each other in one place. part is set late when the file names the place only
    after what stands in it, as .hwpx does for a table cell."""

    outer: XmlParagraph | None = None
    control: int = 0
    part: Part = field(default_factory=Elsewhere)
    count: int = 0
    tables: int = 0  # the tables met between its paragraphs so far, which Word keeps outside of them


@dataclass
class XmlParagraph:
    """One paragraph of the part called `source`: its element is bytes start to end, its content inner to close."""

    source: str
    row: Row
    number: int
    start: int
    inner: int
    prefix: str
    close: int = 0
    end: int = 0
    section: int = 0
    controls: int = 0  # the controls opened in it so far
    atoms: list[Atom] = field(default_factory=list)
    runs: list[Run] = field(default_factory=list)
    properties: tuple[int, int] | None = None  # the bytes of Word's paragraph properties element
    former: tuple[int, int] | None = None  # of the record of its properties before a tracked change
    breaks_section: bool = False  # Word keeps a section's page settings in its last paragraph
    open_end: bool = False  # a field, a tracked change or a bound content control goes on behind it
    link: Link | None = None  # the one the walk is in
    worked_out: bool = False  # a field or a bound content control of a Word document writes some of its text

    @property
    def text(self) -> str:
        """The paragraph's text on one line."""
        return flat("".join(atom.text for atom in self.atoms))

    @property
    def depth(self) -> int:
        """How many levels inside the body the paragraph lies."""
        depth, outer = 0, self.row.outer
        while outer is not None:
            depth, outer = depth + 1, outer.row.outer
        return depth

    @property
    def place(self) -> Place:
        """The paragraph's place in the structure."""
        steps: list[Inside] = []
        at = self
        while at.row.outer is not None:
            steps.append(Inside(at.row.control, at.row.part, at.number))
            at = at.row.outer
        return Place(at.section, at.number, tuple(reversed(steps)))

    def run_of(self, atom: Written) -> Run | None:
        """The run the text stands in."""
        return next((run for run in reversed(self.runs) if run.start <= atom.tag), None)

    def plain(self) -> Paragraph:
        """The paragraph without its bytes."""
        return Paragraph(self.text, self.place, self.worked_out)
