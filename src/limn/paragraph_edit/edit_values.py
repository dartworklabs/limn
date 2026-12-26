"""What `limn para` can be asked to change, and what can come of it."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from string import ascii_letters, digits
from typing import NewType, TypeAlias

ParagraphNumber = NewType("ParagraphNumber", int)  # from 1, in file order, as in a pin
Wording = NewType("Wording", str)  # the text of one paragraph, on one line
Offset = NewType("Offset", int)  # characters before a place in a wording
Count = NewType("Count", int)
Reason = NewType("Reason", str)
ShapeNumber = NewType("ShapeNumber", int)  # the place of a character shape in its table
StyleNumber = NewType("StyleNumber", int)  # that of a paragraph style

# Why a wording is left alone in a Hangul file and in a file of XML alike
INSIDE = "it lies in a field or a tracked change, which would take the change with it"

_WORD = frozenset(ascii_letters + digits + "/")
_ADDRESS = _WORD | frozenset("?#&=%~_.:@+-")


@dataclass(frozen=True)
class SetWording:
    """Paragraph `number`, which reads `was`, shall read `text`."""

    number: ParagraphNumber
    was: Wording
    text: Wording


@dataclass(frozen=True)
class InsertParagraph:
    """A new paragraph that reads `text` shall follow paragraph `after` in its place, with the same look."""

    after: ParagraphNumber
    text: Wording


@dataclass(frozen=True)
class DeleteParagraph:
    """Paragraph `number`, which reads `was`, shall go."""

    number: ParagraphNumber
    was: Wording


Edit: TypeAlias = SetWording | InsertParagraph | DeleteParagraph


@dataclass(frozen=True)
class Splice:
    """The characters from start to end give way to text."""

    start: Offset
    end: Offset
    text: Wording

    def goes_on(self, neighbour: Wording) -> bool:
        """Whether the text, put next to this character, is part of the word or the address the character ends or
        begins: `/c` behind `https://a.b`, but not a full stop, a Korean particle or a new sentence."""
        return neighbour in _WORD and _ADDRESS.issuperset(self.text) and not _WORD.isdisjoint(self.text)


@dataclass(frozen=True)
class NoSuchParagraph:
    """The document has only `count` paragraphs."""

    count: Count


@dataclass(frozen=True)
class ReadsOtherwise:
    """The paragraph does not read as the caller believes; it reads `now`."""

    now: Wording


@dataclass(frozen=True)
class CannotChange:
    """The file cannot take this change without touching something else, and why."""

    why: Reason


Refusal: TypeAlias = NoSuchParagraph | ReadsOtherwise | CannotChange


@dataclass(frozen=True)
class Looks:
    """What the tables at the front of a HWP or HWPX document say of its character shapes, by number. raised are those of
    superscripts and subscripts; of_style gives the shape each paragraph style has."""

    raised: frozenset[ShapeNumber] = frozenset()
    of_style: Mapping[StyleNumber, ShapeNumber] = field(default_factory=dict[StyleNumber, ShapeNumber])


NO_LOOKS = Looks()
