"""Which file is the one a pinned file became: the decision, over texts already read (docs/adr/0096-a-pin-whose-file-is-gone.md).

A pin is worth following only to a place that is certain, since an agent edits what it names. So one file must hold the
text the pinned file had: the same text, or nearly the same when no file has it whole. Two such files are two answers,
and two answers are none.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import TypeAlias

from limn.platform.text import FreeText

Text: TypeAlias = Sequence[FreeText]  # a file's lines

NEAR = Fraction(4, 5)  # the share of two texts' lines that must be common for the one to be the other, edited


@dataclass(frozen=True)
class Gone:
    """The file is not in the manuscript, and nothing tells for certain where its text went."""


@dataclass(frozen=True)
class MovedTo:
    """The file is this one now: git names it as the rename, or it alone holds the text."""

    path: Path


Whereabouts: TypeAlias = Gone | MovedTo


def likeness(one: Text, other: Text) -> Fraction:
    """The share of the lines of both texts that stand in both, from 0 to 1, whatever their order: blank lines and the
    space around a line do not count, and a line that stands twice counts twice. 0 for texts without a line. Pure."""
    left, right = (Counter(line for raw in text if (line := raw.strip())) for text in (one, other))
    lines = left.total() + right.total()
    return Fraction(2 * (left & right).total(), lines) if lines else Fraction(0)


def holder(text: Text, others: Mapping[Path, Text]) -> Whereabouts:
    """The one file of others that holds text: the only one with the same lines, else, when none has them, the only one
    at least NEAR like it. Gone when no file or more than one does, and for a text with nothing but blank lines. Pure."""
    if not any(line.strip() for line in text):
        return Gone()
    same = [path for path, lines in others.items() if list(lines) == list(text)]
    alike = same or [path for path, lines in others.items() if likeness(text, lines) >= NEAR]
    return MovedTo(alike[0]) if len(alike) == 1 else Gone()
