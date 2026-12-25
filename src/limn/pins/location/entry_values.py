"""What a drag on a bibliography is weighed by: the entries a build printed, and one line of print
(docs/handbook/domain.md §참고문헌 항목)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NewType, TypeAlias

from limn.platform.text import SourceLine

# An entry's key as the .bbl writes it.
EntryKey = NewType("EntryKey", str)
# A word or number of print in the one form two texts are compared in (entry_parse.tokens).
Token = NewType("Token", str)
# The tokens of an entry run together, so that a word cut at a line end and a word joined to the next are both found.
Joined = NewType("Joined", str)
# How many characters of evidence a text holds (entry_rules.weight).
Weight = NewType("Weight", int)
# How often a token stands in a text.
Times = NewType("Times", int)

Edges: TypeAlias = tuple[float, float, float, float]  # left, top, right, bottom in points from the page's top left


@dataclass(frozen=True)
class Entry:
    """One entry of a build's .bbl. text holds every word the entry may print and more: a field no style prints only
    makes the entry harder to tell from others. macros: it holds a command of unknown meaning, which may print words
    text lacks. lines: its lines of the .bbl, first and last."""

    key: EntryKey
    text: Joined
    macros: bool
    lines: tuple[SourceLine, SourceLine]


@dataclass(frozen=True)
class BibtexKeys:
    """The keys were matched by BibTeX, which takes two keys that differ in letter case for one."""


@dataclass(frozen=True)
class BiberKeys:
    """The keys were matched by biber, letter for letter."""


KeyMatching: TypeAlias = BibtexKeys | BiberKeys


@dataclass(frozen=True)
class Bibliography:
    """The entries of one build's .bbl by key, in the order the file has them, and how its keys are compared."""

    entries: Mapping[EntryKey, Entry]
    keys: KeyMatching


@dataclass(frozen=True)
class PrintedLine:
    """One line of print in one column of a page: its box and its tokens. An entry starts on a line of its own, so all
    the words of such a line are of one entry."""

    box: Edges
    tokens: Sequence[Token]
