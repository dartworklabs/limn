"""What `limn para` can be asked to change, and what can come of it."""

from dataclasses import dataclass
from typing import NewType, TypeAlias

ParagraphNumber = NewType("ParagraphNumber", int)  # from 1, in file order, as in a pin
Wording = NewType("Wording", str)  # the text of one paragraph, on one line
Offset = NewType("Offset", int)  # characters before a place in a wording
Count = NewType("Count", int)
Reason = NewType("Reason", str)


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
