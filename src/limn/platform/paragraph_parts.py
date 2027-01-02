"""What the document readers hand out: paragraphs in file order, the place each one has in the document's structure,
and the limits every reader keeps.

A paragraph of a HWP or Word document takes the part a line has in a text file, so its text never holds a line break.
The place serves only to match a paragraph with a layout and to edit the original. It is never stored with a pin,
because it moves whenever an earlier paragraph is added or removed.
"""

from dataclasses import dataclass, field
from pathlib import PurePath
from typing import TypeAlias

PARAGRAPH_SUFFIXES = (".hwp", ".hwpx", ".docx")
FILE_LIMIT = 256 * 1024 * 1024  # a document file larger than this is not read
INFLATED_LIMIT = 64 * 1024 * 1024  # the unpacked bytes of one document's text parts
TEXT_LIMIT = 4 * 1024 * 1024  # the UTF-8 bytes of its paragraphs, as a build's source record holds for one file
PARAGRAPH_LIMIT = 200_000
NESTING_LIMIT = 32  # tables in cells, text boxes in tables and so on

# Everything str.splitlines breaks a line at, and the tab: one space each. NUL is dropped.
_FLAT = str.maketrans({**dict.fromkeys("\t\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029", " "), "\0": ""})


class Unreadable(ValueError):
    """The document cannot be read. The message says why, for a person. Never an empty document in its place: a caller
    that keeps positions would take the empty text for the author's edit. The classes below are the reasons a caller can
    tell apart; a damaged file, or one of another format, is this class itself."""


class HasPassword(Unreadable):
    """The document is encrypted with a password."""


class HasPasswordOrIsOld(Unreadable):
    """A file called .docx that is either an encrypted Word document or one in the format of Word 97-2003."""


class IsDistributionCopy(Unreadable):
    """A HWP document saved for distribution: its text is scrambled."""


class PastLimit(Unreadable):
    """The document is larger, or holds more, than is read."""


@dataclass(frozen=True)
class Cell:
    """The table cell at row and col, both from 0. A merged cell has the place of its top left corner."""

    row: int
    col: int


@dataclass(frozen=True)
class Box:
    """The nth text box of a drawing, from 0. A group of shapes can hold several."""

    nth: int


@dataclass(frozen=True)
class Note:
    """A footnote, or with at_end an endnote."""

    at_end: bool = False


@dataclass(frozen=True)
class Margin:
    """A page header or footer: printed on many pages."""


@dataclass(frozen=True)
class Caption:
    """The caption of a table or a drawing."""


@dataclass(frozen=True)
class Elsewhere:
    """Any other holder of paragraphs, such as a hidden comment."""


Part: TypeAlias = Cell | Box | Note | Margin | Caption | Elsewhere


@dataclass(frozen=True)
class Inside:
    """One step into a control: the control's number in its paragraph, the part of it, the paragraph in that part."""

    control: int
    part: Part
    para: int


@dataclass(frozen=True)
class Place:
    """Where a paragraph is: section and paragraph of the body, both from 0, then a step for every level inside."""

    section: int
    para: int
    inside: tuple[Inside, ...] = ()


@dataclass(frozen=True)
class Paragraph:
    """One paragraph: its text on one line, and its place. worked_out says that a field of a Word document wrote some of
    the text, or that a content control prints a value kept elsewhere in its place: a program that prints the document
    may write it differently."""

    text: str
    place: Place
    worked_out: bool = False


def holds_paragraphs(name: str | PurePath) -> bool:
    """Whether the file called name is a document whose paragraphs stand for lines, by its suffix in any case."""
    return PurePath(name).suffix.lower() in PARAGRAPH_SUFFIXES


def flat(text: str) -> str:
    """text without the characters that would end a line."""
    return text.translate(_FLAT)


@dataclass
class Meter:
    """Counts what one document has given so far and raises Unreadable at the first limit passed."""

    text: int = field(default=0)
    paragraphs: int = field(default=0)
    inflated: int = field(default=0)

    def add_text(self, text: str) -> None:
        """Count one paragraph's text."""
        self.text += len(text.encode("utf-8"))
        if self.text > TEXT_LIMIT:
            raise PastLimit("the document holds more than %d MiB of text" % (TEXT_LIMIT >> 20))

    def add_paragraph(self, depth: int) -> None:
        """Count one paragraph that lies depth levels inside the body."""
        self.paragraphs += 1
        if self.paragraphs > PARAGRAPH_LIMIT:
            raise PastLimit("the document holds more than %d paragraphs" % PARAGRAPH_LIMIT)
        if depth > NESTING_LIMIT:
            raise PastLimit("the document nests more than %d levels" % NESTING_LIMIT)

    def room(self) -> int:
        """The unpacked bytes the document may still give."""
        return INFLATED_LIMIT - self.inflated

    def add_inflated(self, size: int) -> None:
        """Count unpacked bytes."""
        self.inflated += size
        if self.inflated > INFLATED_LIMIT:
            raise PastLimit("the document unpacks to more than %d MiB" % (INFLATED_LIMIT >> 20))
