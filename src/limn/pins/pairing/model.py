"""The values of translation pair documents: alignment blocks, the bundles that pair them, and pair places.

A document is read as a sequence of alignment blocks (block_rules); two documents of a pair are aligned into bundles
(align_rules), each a set of source blocks and a set of translation blocks with how precisely they are known to say
the same thing (docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md §3).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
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
Wording = NewType("Wording", str)  # what a run of lines says, however it is broken into lines (wording_rules)
CommitId = NewType("CommitId", str)  # full object name
Count = NewType("Count", int)
BundlePlace = NewType("BundlePlace", int)  # position in an alignment's bundles
LineKind = Literal["blank", "comment", "heading", "item", "text"]
BlockKind = Literal["heading", "env", "item", "para"]
Level = Literal["block", "group", "section"]
How = Literal["label", "tokens", "between", "limit"]
PlaceHow = Literal["label", "tokens", "between", "limit", "mixed"]
Side = Literal["source", "translation"]
PairKey = NewType("PairKey", str)  # "<source key>=<translation key>", as declared and as pairs.json names a pair
PinId = NewType("PinId", int)
LagLine = Literal["none", "pending", "unavailable"]  # what a linked pair's head line says of its lag list
PageNo = NewType("PageNo", int)  # 1-based page of a build
BuildName = NewType("BuildName", str)  # a page directory name: pages or pages-<time>
PlaceError = Literal["no_build", "not_in_build"]  # why a side of a pair place has no page: no build, or not printed
NoPlace = Literal[
    "unlinked", "pdf_build_gone", "no_text_here", "no_source_here", "source_unreadable", "pair_too_large"
]  # why GET /api/pair-place answers level none (spec §4)
LinkError = Literal[
    "damaged", "unreadable"
]  # why a pair reads as unlinked: pairs.json has another shape, or won't open
BlobId = NewType("BlobId", str)  # full object name of one version of a file
Rank = NewType("Rank", int)  # a commit's place in HEAD's history, newest first: 0 is HEAD itself
LagWhy = Literal["changed", "untranslated", "source_removed", "unsure"]  # why a row is in the lag list (spec §6)
LagState = Literal["ready", "pending", "off", "unavailable"]  # what a pair's lag list is now (spec §6)
LagError = Literal[
    "no_git", "git_failed", "timeout", "too_much_history", "pair_too_large"
]  # why a pair's lag list is unavailable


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

    bundles are in reading order on both sides, then the pairs that left that order (floating environments,
    label pairs that cross the anchors, environments found in another place by what they hold), in the source's order;
    moved is how many of the last bundles left it. partial: a document was not followed to its end."""

    source: tuple[Block, ...]
    translation: tuple[Block, ...]
    bundles: tuple[Bundle, ...]
    partial: bool
    moved: Count = Count(0)

    @cached_property
    def held_in(self) -> Mapping[Side, Mapping[BlockIndex, BundlePlace]]:
        """Where in bundles the bundle that holds each block is, by side: read once for an alignment, as the lag list
        asks for the places of every bundle it lists."""
        placed = [(BundlePlace(at), bundle) for at, bundle in enumerate(self.bundles)]
        return {
            "source": {i: at for at, bundle in placed for i in bundle.source},
            "translation": {j: at for at, bundle in placed for j in bundle.translation},
        }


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
class LagSection:
    """One linked pair's lag list as pins.md lists it: the pair's two keys and its rows, in the source's reading
    order (all of them; the rendering shows the first of them)."""

    source_key: DocKey
    translation_key: DocKey
    rows: tuple[LagRow, ...]


@dataclass(frozen=True)
class PairsMd:
    """What one rendering of pins.md says of the translation pairs: one head line per declared pair in declared
    order, the pair place of each open pin that has one, by its number, and one lag section per linked pair whose
    list is ready and has rows, in declared order."""

    lines: tuple[PairLine, ...]
    places: Mapping[PinId, PinPlace]
    lag: tuple[LagSection, ...] = ()


@dataclass(frozen=True)
class PairPage:
    """Which rows of a pair's list GET /api/pair asks for: from offset (0 is the first), at most limit of them."""

    offset: Count
    limit: Count


@dataclass(frozen=True)
class LinkRequest:
    """POST /api/pair-link's body as parsed: the value the pair's link is to have."""

    linked: bool


@dataclass(frozen=True)
class PointRequest:
    """GET /api/pair-place for a point: the page (1-based) of the build pdf_build (None: the build on screen) and the
    point's x and y as fractions of that page (0..1, from its top left)."""

    page: PageNo
    x: float
    y: float
    pdf_build: BuildName | None


@dataclass(frozen=True)
class LineRequest:
    """GET /api/pair-place for lines lo..hi of a manuscript file (below the root), checked to lie in the file."""

    file: FileRel
    lo: LineNo
    hi: LineNo


@dataclass(frozen=True)
class Located:
    """A point traced to lines lo..hi of a file, in today's lines."""

    file: FileRel
    lo: LineNo
    hi: LineNo


@dataclass(frozen=True)
class NoTextHere:
    """The point traces to no line of manuscript text: SyncTeX has no answer there, or it is no text (a picture)."""


@dataclass(frozen=True)
class NoSourceHere:
    """SyncTeX answers lines of the build that cannot be found in today's manuscript (edited since, or no record)."""


@dataclass(frozen=True)
class SourceUnreadable:
    """The file the point traces to cannot be read as text."""


@dataclass(frozen=True)
class BuildGone:
    """The build the point was asked on is gone."""


LocateResult = Located | NoTextHere | NoSourceHere | SourceUnreadable | BuildGone


@dataclass(frozen=True)
class Piece:
    """One piece of where a range prints: its page and its box as fractions of that page, from its top left."""

    page: PageNo
    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True)
class Printed:
    """Where a range prints on build pdf_build: the page and the top (a fraction of its height) of its first piece,
    and every piece (boxes; none for a side placed at the line of a neighbouring block)."""

    page: PageNo
    y: float
    pdf_build: BuildName
    boxes: tuple[Piece, ...]


@dataclass(frozen=True)
class NotPrinted:
    """A range with no page: the document has no build on screen (no_build), or that build does not print it."""

    error: PlaceError


PrintResult = Printed | NotPrinted


@dataclass(frozen=True)
class Where:
    """One side of a pair place: its line facts and where its first lines print."""

    place: Place
    printed: PrintResult


@dataclass(frozen=True)
class PlaceFound:
    """Where the leaving range stands in the pair document (spec §4): the pair document's key, whether a document
    read stopped at the file limit, the leaving side and the arriving side."""

    pair: DocKey
    partial: bool
    leaving: Where
    arriving: Where


@dataclass(frozen=True)
class PlaceNone:
    """No place can be given (spec §4): the pair document's key, whether the pair is linked, and why."""

    pair: DocKey
    linked: bool
    why: NoPlace


@dataclass(frozen=True)
class FileNotInDoc:
    """A line request names a file the document, read to its end, does not read."""

    file: FileRel


PlaceOutcome = PlaceFound | PlaceNone | FileNotInDoc


@dataclass(frozen=True)
class Worktree:
    """Lines not committed yet: a base newer than every commit."""


# The base of a translation block: the newest commit among its lines, or the working tree when one is not committed.
Base: TypeAlias = CommitId | Worktree


@dataclass(frozen=True)
class Since:
    """A commit a lag row is measured from: its full name, the short name git gives it, and its committer time in
    ISO 8601 with its offset."""

    commit: CommitId
    short: FreeText
    at: FreeText


@dataclass(frozen=True)
class LagRow:
    """One row of a pair's lag list: why it is listed, the level of its bundle, its source side and its translation
    side (a side with no block has no ranges and stands after or before a line), the first ROWS_HEAD characters of its
    first source block (None for an empty source side), and the translation side's base commit (None: the working
    tree)."""

    why: LagWhy
    level: Level
    source: Place
    translation: Place
    head: FreeText | None
    since: Since | None


@dataclass(frozen=True)
class Hunk:
    """One hunk of a diff of file: lines old..old+old_n-1 of the older version became lines new..new+new_n-1 of the
    newer (a count of 0: the hunk only adds, or only removes, after that line)."""

    file: FileRel
    old: LineNo
    old_n: Count
    new: LineNo
    new_n: Count


@dataclass(frozen=True)
class Changed:
    """How the files of one version differ from a base (spec §6 그 뒤의 변경), in that version's lines: lines added or
    changed (lines), lines after which lines were removed (removed_after), those of them where only text lines went -
    no blank line among them, so the lines around may still be one paragraph (removed_in_text) - and files every line
    of which is new (whole: no such file in the base). Blank lines and comments alone count as no change. hunks are
    every hunk of the diff it was read from, those of blank lines and comments too, for carrying a line of the older
    version across them (none when it was put together from two diffs). removed_running are those of removed_after
    where nothing but running text went for sure: no blank line and no line that makes a block of its own, so what went
    was a part of the block it stood in."""

    lines: frozenset[tuple[FileRel, LineNo]]
    removed_after: frozenset[tuple[FileRel, LineNo]]
    removed_in_text: frozenset[tuple[FileRel, LineNo]]
    whole: frozenset[FileRel] = frozenset()
    hunks: tuple[Hunk, ...] = ()
    removed_running: frozenset[tuple[FileRel, LineNo]] = frozenset()


@dataclass(frozen=True)
class FileVersions:
    """A file one commit has otherwise than another: its version in each, None in the one without the file."""

    file: FileRel
    old: BlobId | None
    new: BlobId | None


@dataclass(frozen=True)
class LagFacts:
    """What git says for one lag computation: the base of every line of each translation file (blame), each commit's
    place in HEAD's history (rank), how the source files differ from each base commit asked (since_base) and from HEAD
    (uncommitted_source), and the commits' names and times (commits). kept is the source blocks that say word for word what
    a block said at a base already, by that base: moved, put in another file or in one of another name, they are new lines
    to git and no change."""

    blame: Mapping[FileRel, tuple[Base, ...]]
    rank: Mapping[CommitId, Rank]
    since_base: Mapping[CommitId, Changed]
    uncommitted_source: Changed
    commits: Mapping[CommitId, Since]
    kept: Mapping[Base, frozenset[BlockIndex]] = field(default_factory=dict[Base, frozenset[BlockIndex]])


@dataclass(frozen=True)
class LagNow:
    """A pair's lag list now: its state, why it is unavailable (error), and its rows (only when ready)."""

    state: LagState
    error: LagError | None
    rows: tuple[LagRow, ...]
