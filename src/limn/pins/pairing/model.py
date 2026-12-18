"""The values of translation pair documents: alignment blocks, the bundles that pair them, and pair places.

A document is read as a sequence of alignment blocks (block_rules); two documents of a pair are aligned into bundles
(align_rules), each a set of source blocks and a set of translation blocks with how precisely they are known to say
the same thing (docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md §3).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, NewType, TypeAlias

from limn.platform.text import FreeText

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
PairKey = NewType("PairKey", str)  # "<source key>=<translation key>", as declared and as pairs.json names a pair
PinId = NewType("PinId", int)
LagLine = Literal["none", "pending", "unavailable"]  # what a linked pair's head line says of its lag list
LinkError = Literal[
    "damaged", "unreadable"
]  # why a pair reads as unlinked: pairs.json has another shape, or won't open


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


@dataclass(frozen=True)
class By:
    """Who switched a pair's link: the login and display name the request was recorded as."""

    login: FreeText
    name: FreeText


@dataclass(frozen=True)
class LinkEntry:
    """One pair's entry of pairs.json: whether it is linked, and when (at, as written; ts, epoch seconds) and by whom
    it was last switched - each None when the entry does not say."""

    linked: bool
    at: FreeText | None
    ts: float | None
    by: By | None


@dataclass(frozen=True)
class LinkMissing:
    """pairs.json does not exist: every declared pair is linked."""


@dataclass(frozen=True)
class LinkRead:
    """pairs.json read and of the limn-pairs/1 shape: the entries by pair key (undeclared keys included), and the
    file's bytes, which the next write keeps apart from the one entry it changes."""

    entries: Mapping[PairKey, LinkEntry]
    original: bytes


@dataclass(frozen=True)
class LinkDamaged:
    """pairs.json opened but is not of the limn-pairs/1 shape: every pair is unlinked; original is kept as a .bak
    before the next write replaces the file."""

    original: bytes


@dataclass(frozen=True)
class LinkUnreadable:
    """pairs.json exists but cannot be opened or read (permissions, an I/O error, a folder or a link in its place):
    every pair is unlinked and nothing is written."""


LinkFile: TypeAlias = LinkMissing | LinkRead | LinkDamaged | LinkUnreadable


@dataclass(frozen=True)
class LinkValue:
    """What a pair's link is now: linked, why it is unlinked against its will (error), and the last switch's time and
    person when the file records them."""

    linked: bool
    error: LinkError | None
    at: FreeText | None
    by: By | None


@dataclass(frozen=True)
class PinPlace:
    """Where one pin's lines stand in the other document of its pair: that document's key and the place."""

    doc: DocKey
    place: Place


@dataclass(frozen=True)
class PairLine:
    """What pins.md's head says of one declared pair: the two documents (name and key), whether the pair is linked
    and why not against its will (link_error), whether its places wait for an alignment about today's files
    (places_pending), and what its lag list is (lag; "none" says nothing)."""

    source_name: FreeText
    source_key: DocKey
    translation_name: FreeText
    translation_key: DocKey
    linked: bool
    link_error: LinkError | None
    places_pending: bool
    lag: LagLine


@dataclass(frozen=True)
class PairsMd:
    """What one rendering of pins.md says of the translation pairs: one head line per declared pair in declared
    order, and the pair place of each open pin that has one, by its number."""

    lines: tuple[PairLine, ...]
    places: Mapping[PinId, PinPlace]


@dataclass(frozen=True)
class PairPage:
    """Which rows of a pair's list GET /api/pair asks for: from offset (0 is the first), at most limit of them."""

    offset: Count
    limit: Count


@dataclass(frozen=True)
class LinkRequest:
    """POST /api/pair-link's body as parsed: the value the pair's link is to have."""

    linked: bool
