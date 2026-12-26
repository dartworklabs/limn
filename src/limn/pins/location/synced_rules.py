"""Which of a file's earlier versions its pins were last matched on: the decision, over texts already read
(docs/handbook/domain.md §줄 번호 재동기화).

A pin keeps the first and last line of its text and their numbers. The version it was matched on has both lines at those
numbers, for every pin matched at the same moment. A version that has them is as good a start for a line diff as the very
one, as long as no other such version holds another text at a pin's lines.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeAlias

from limn.platform.text import FreeText, SourceLine

Text: TypeAlias = Sequence[FreeText]  # a file's lines

TELLING = 12  # letters and digits a line needs to be known by itself: more than \end{itemize} has besides its command


@dataclass(frozen=True)
class Stood:
    """Where a pin's text stood when it was last matched: its lines lo..hi, and the first and last line of its text with
    the lines they were on. Runs of white space in them are one space (_plain)."""

    lo: SourceLine
    hi: SourceLine
    head: FreeText
    head_at: SourceLine
    tail: FreeText
    tail_at: SourceLine


def stands_on(pins: Sequence[Stood], text: Text) -> bool:
    """Whether every pin stands at its lines of text: what a version that was read at the pins' own moment must show."""
    return all(_stands(pin, text) for pin in pins)


def version_matched(versions: Sequence[Text], pins: Sequence[Stood]) -> Text | None:
    """The first of versions on which every pin stands at its lines, or None when there is none, when two of them hold
    different text at a pin's lines, or when no pin's first or last line tells one place of the file: lines that every
    figure has would stand in many versions."""
    found = [text for text in versions if stands_on(pins, text)]
    if not pins or not found:
        return None
    first = found[0]
    if any(list(text[pin.lo - 1 : pin.hi]) != list(first[pin.lo - 1 : pin.hi]) for text in found[1:] for pin in pins):
        return None
    counts = Counter(map(_plain, first))
    ends = (end for pin in pins for end in (pin.head, pin.tail))
    return first if any(counts[end] == 1 and sum(map(str.isalnum, end)) >= TELLING for end in ends) else None


def _stands(pin: Stood, text: Text) -> bool:
    """Whether text has pin's lines, and its first and last line where they were."""
    return (
        max(pin.hi, pin.head_at, pin.tail_at) <= len(text)
        and _plain(text[pin.head_at - 1]) == pin.head
        and _plain(text[pin.tail_at - 1]) == pin.tail
    )


def _plain(line: FreeText) -> FreeText:
    """line as an anchor keeps it: each run of white space one space, none at the ends."""
    return " ".join(line.split())
