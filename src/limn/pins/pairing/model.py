"""The values of translation pair documents: alignment blocks, the bundles that pair them, and pair places.

A document is read as a sequence of alignment blocks (block_rules); two documents of a pair are aligned into bundles
(align_rules), each a set of source blocks and a set of translation blocks with how precisely they are known to say
the same thing (docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md §3).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, NewType

DocKey = NewType("DocKey", str)
FileRel = NewType("FileRel", str)  # POSIX path below the manuscript root, as a pin's file_rel
LineNo = NewType("LineNo", int)  # 1-based
SourceLine = NewType("SourceLine", str)  # one line of manuscript text, without its line end
BlockIndex = NewType("BlockIndex", int)  # position in a document's block sequence
HeadingLevel = NewType("HeadingLevel", int)  # 0 part, 1 chapter, 2 section ... 5 paragraph, 6 subparagraph
EnvName = NewType("EnvName", str)
Token = NewType("Token", str)  # "<kind>:<value>", kinds L R C G M X N W
CommitId = NewType("CommitId", str)  # full object name
Count = NewType("Count", int)
LineKind = Literal["blank", "comment", "heading", "item", "text"]
BlockKind = Literal["heading", "env", "item", "para"]
Level = Literal["block", "group", "section"]
How = Literal["label", "tokens", "between", "limit"]
PlaceHow = Literal["label", "tokens", "between", "limit", "mixed"]
Side = Literal["source", "translation"]


@dataclass(frozen=True)
class LineFact:
    """What one line of a manuscript file is, as the LaTeX parser reads it: blank, a comment (or a line TeX skips),
    a heading of a level, a line that starts a list item, or text."""

    kind: LineKind
    level: HeadingLevel | None = None


@dataclass(frozen=True)
class EnvSpan:
    """An environment from its \\begin line to its \\end line (1-based, inclusive), by the name it is written with."""

    lo: LineNo
    hi: LineNo
    name: EnvName


@dataclass(frozen=True)
class BodyRange:
    """The lines of a file that the document body holds (1-based, inclusive)."""

    lo: LineNo
    hi: LineNo


@dataclass(frozen=True)
class Block:
    """One alignment block: a heading line, an environment, a list item or a paragraph, at lines lo..hi of one file.

    level is a heading's level, env an environment's name without a trailing `*`, floating whether that environment
    is one TeX places where it finds room (a figure, a table). lines are the block's lines as TeX reads them."""

    file: FileRel
    lo: LineNo
    hi: LineNo
    kind: BlockKind
    level: HeadingLevel | None
    env: EnvName | None
    floating: bool
    lines: tuple[SourceLine, ...]


@dataclass(frozen=True)
class Span:
    """Lines lo..hi (1-based, inclusive) of one file."""

    file: FileRel
    lo: LineNo
    hi: LineNo


@dataclass(frozen=True)
class Edge:
    """One line of one file: where an empty side of a pair place stands (after a block's last line, before the next
    block's first)."""

    file: FileRel
    line: LineNo


@dataclass(frozen=True)
class Bundle:
    """Source blocks and translation blocks that say the same thing, and how that is known.

    level "block" with how "label" or "tokens": one block and one block, with evidence of their own. level "group" with
    how "between": the blocks left between evidenced pairs, matched only by their order; one side may be empty.
    level "section" with how "limit": a range past a limit, of which only the two ends are known."""

    level: Level
    how: How
    source: tuple[BlockIndex, ...]
    translation: tuple[BlockIndex, ...]


@dataclass(frozen=True)
class Alignment:
    """Two documents' blocks and the bundles that pair them. Every block is in exactly one bundle.

    bundles are in reading order on both sides, then the label pairs that left that order (floating environments and
    label pairs that cross the anchors), in the source's order. partial: a document was not followed to its end."""

    source: tuple[Block, ...]
    translation: tuple[Block, ...]
    bundles: tuple[Bundle, ...]
    partial: bool


@dataclass(frozen=True)
class TooLarge:
    """A document holds more than the alignment reads (spec §3 한도)."""


@dataclass(frozen=True)
class Place:
    """Where a set of blocks of one document stands in the other: line ranges in reading order, at most RANGES_MAX of
    them (more: there were more). An empty place stands after a block's last line, or before the first block's first
    line at the head of the document. level is the least precise level of the bundles it comes from; how is theirs, or
    "mixed" when they differ."""

    level: Level
    how: PlaceHow
    ranges: tuple[Span, ...]
    more: bool = False
    after: Edge | None = None
    before: Edge | None = None


@dataclass(frozen=True)
class BlockCounts:
    """How many bundles of each level an alignment holds."""

    block: Count
    group: Count
    section: Count
