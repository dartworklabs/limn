"""This run's translation pairs: the declared pairs with their documents, each pair's link read now, and one
alignment per pair kept in memory (spec §3 기억, §11).

An alignment is kept with the identity of every file both documents read, the name each was reached by, and the
names TeX would have read first that were no file. It is about today's files while each name still leads to a file
of the same identity (a name that is a symlink pointed elsewhere does not) and none of those names is a file now - a
stat per file, never a read. A pair keeps one result: a new one replaces the old.
Asks of the same pair at once wait for one computation (a lock per pair, the memory looked at again inside it).
A document that cannot be aligned (too large, unreadable) is remembered too, by its two main files, for at most
FAILED_FOR seconds, so a run of asks reads it once; a main file that was gone and is back is noticed at once. Nothing
is written.

Each linked pair's lag list (spec §6) is kept too, computed only by the maintenance run (refresh), before it takes the
pin lock: never by a GET, never under the lock. It is kept with the alignment entry it was computed on, the HEAD
commit read then and the stamps of the repository's ref files, and answered (lag) only while that entry is still the
pair's about today's files and no ref file's stamp moved - else it is pending. It is computed again once its inputs
changed, and while they keep changing at most once every LAG_EVERY seconds; lag_due tells the maintenance run when a
held-back computation may run.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from limn.pins.model import DonePin, LineSpan, OpenPin, Pin, Region, ReviewPin
from limn.pins.pairing import git_queries
from limn.pins.pairing.align_rules import align, blocks_by_level, from_place, place_of
from limn.pins.pairing.block_rules import overlapping
from limn.pins.pairing.git_queries import Budget, Repository
from limn.pins.pairing.lag_service import KeptHistory, rows_in
from limn.pins.pairing.link_parse import link_value, next_bytes, parse_links
from limn.pins.pairing.link_queries import read_links
from limn.pins.pairing.model import (
    Alignment,
    BlockCounts,
    BlockIndex,
    BuildGone,
    CommitId,
    Count,
    DocKey,
    Edge,
    EnvName,
    FileNotInDoc,
    FileRel,
    LagError,
    LagNow,
    LagRow,
    LagSection,
    LineNo,
    LineRequest,
    LinkDamaged,
    LinkFile,
    LinkMissing,
    LinkRead,
    LinkUnreadable,
    LinkValue,
    Located,
    LocateResult,
    NoPlace,
    NoSourceHere,
    NoTextHere,
    NotPrinted,
    PairKey,
    PairLine,
    PairsMd,
    Piece,
    PinId,
    PinPlace,
    PlaceFound,
    PlaceNone,
    PlaceOutcome,
    PointRequest,
    Printed,
    PrintResult,
    Side,
    SourceLine,
    SourceUnreadable,
    Span,
    TooLarge,
    Where,
)
from limn.pins.pairing.reading_service import LatexParser, Reached, ReadDoc, Unreadable, file_blocks, read_document
from limn.pins.store import PinsMdNotWritten, PinStore
from limn.platform.diagnostics import diagnostics
from limn.platform.files import BadPath, FileIdentity, ManuscriptFile, NotAFile, OutsideTree, file_in_tree
from limn.runtime.documents import Doc, PairDecl

# Whether a stored line pin's anchor stands on its stored lines in lines (a file's lines as the alignment read
# them): bound by the pins assembly to limn.pins.location.line_anchors.anchor_stands on the pin's anchor, lo and hi.
AnchorStands = Callable[[Pin, Sequence[SourceLine]], bool]

FAILED_FOR = 15.0  # seconds a pair that could not be aligned is answered from memory while its main files stay
# How many times a pair place is made again when the files changed while it was made (the alignment it used is no
# longer about today's files, while the point was traced into today's lines); past them the answer is no_source_here.
PLACE_TRIES = 3
# The points a pair-place point request asks, in turn, as offsets from it in fractions of the page: the point itself,
# then at the same height 0.2 of the page width to the left and to the right, then those three 0.03 and 0.06 of the
# page height lower (spec §4: a margin, the gap between two columns or a picture is passed over to the nearest text).
# Each is clamped to the page; the first whose lines lie in a block of the document wins.
PROBES: tuple[tuple[float, float], ...] = tuple((dx, dy) for dy in (0.0, 0.03, 0.06) for dx in (0.0, -0.2, 0.2))
# Of the reasons the probes met when none found text, the one answered: the first of these met, else no_text_here.
PROBE_FAILURES: tuple[NoPlace, ...] = ("source_unreadable", "no_source_here", "pair_too_large")
LAG_EVERY = 15.0  # seconds at least between two computations of one pair's lag list while its inputs keep changing
# Failures of a lag computation the next maintenance pass tries again although its inputs did not change: they may pass
# by themselves (a busy machine, a git that failed once). The others stay until an input changes.
LAG_RETRIED: tuple[LagError, ...] = ("timeout", "git_failed")
REPO_TRIES = 3  # times HEAD and the ref files' stamps are read again when HEAD moved in between

# A file's stat as the lag memory compares it: modification time (ns), size, inode; None when it cannot be stat'ed.
Stamp = tuple[int, int, int] | None


@dataclass(frozen=True)
class PairDocs:
    """A declared pair with the documents its keys name."""

    decl: PairDecl
    source: Doc
    translation: Doc


@dataclass(frozen=True)
class Aligned:
    """What one computation read of the two documents and the alignment it made of them."""

    alignment: Alignment
    source: ReadDoc
    translation: ReadDoc


AlignedNow = Aligned | TooLarge | Unreadable


@dataclass(frozen=True)
class _Kept:
    """One pair's remembered result: the files it is about (their identities; every name they were reached by, with
    the identity it led to; and names that were no file), and, for a result that is no alignment, when it was
    computed."""

    result: AlignedNow
    files: tuple[FileIdentity, ...]
    reached: tuple[Reached, ...]
    absent: tuple[Path, ...]
    failed_at: float | None


@dataclass(frozen=True)
class _LagKept:
    """One pair's last lag computation: the alignment entry it was computed on, the repository's top (None when there
    was none to read) and the HEAD commit it read, the repository's ref files with their stamps then, and the rows or
    why there are none."""

    entry: _Kept
    top: Path | None
    head: CommitId | None
    refs: tuple[tuple[Path, Stamp], ...]
    outcome: tuple[LagRow, ...] | LagError


@dataclass(frozen=True)
class PairView:
    """GET /api/pair's values, all of one remembered alignment: the document entry's pair facts (brief), the bundle
    counts by level and the lag list as the brief tells it."""

    brief: dict[str, object]
    blocks: BlockCounts
    lag: LagNow


@dataclass(frozen=True)
class LinkWriter:
    """What switching a link needs of the run: the pin store (its lock and write_link), the check of a request's
    authority for "pair-link" on a document - it answers who pressed ({login, name}) or raises 403
    invalid_authority - the renderer of pins.md for pins with a given link file
    (limn.pins.listing.markdown.PinMarkdown: pins_md_text(pins, links=...)) and the wall clock the switch is stamped
    with."""

    store: Callable[[], PinStore]
    authorize: Callable[[object, Doc], Mapping[str, str]]
    render: Callable[[Sequence[Pin], LinkFile], str]
    wall: Callable[[], float]


@dataclass(frozen=True)
class LinkSet:
    """The link is as asked - switched now, or already so: the changed pair's brief."""

    brief: dict[str, object]


@dataclass(frozen=True)
class LinkStateUnreadable:
    """pairs.json cannot be opened: nothing was written."""


@dataclass(frozen=True)
class LinkSetMdNotWritten:
    """The link was switched but pins.md could not be replaced (error: the system's text, for the log only); the
    brief says the new value."""

    brief: dict[str, object]
    error: str


LinkOutcome = LinkSet | LinkStateUnreadable | LinkSetMdNotWritten


@dataclass(frozen=True)
class PairPlacing:
    """What GET /api/pair-place needs of the run's builds (limn.pins.runtime.PinCommands.pair_locate and pair_printed):
    where one point of a document's build traces to in today's lines, and where lines of a document's file print on
    the build it has on screen - given the file's lines as the alignment read them, so lines of another version of
    the file are not measured (not_in_build)."""

    locate: Callable[[Doc, PointRequest], LocateResult]
    printed: Callable[[Doc, Span, Sequence[SourceLine]], PrintResult]


def pair_docs(pairs: Sequence[PairDecl], by_key: Callable[[str], Doc | None]) -> list[PairDocs]:
    """The declared pairs whose two keys name a document of this run (startup refuses any other), in declared order."""
    out: list[PairDocs] = []
    for decl in pairs:
        source, translation = by_key(decl.source), by_key(decl.translation)
        if source is not None and translation is not None:
            out.append(PairDocs(decl, source, translation))
    return out


class PairService:
    """The run's translation pairs and the memory of their alignments. Made once per run by the pins assembly; its
    collaborators are read at each call, so a test that replaces the run settings is seen at once."""

    def __init__(
        self,
        pairs: Callable[[], Sequence[PairDocs]],
        links_file: Callable[[], Path],
        root: Callable[[], Path],
        state: Callable[[], Path],
        floats: Callable[[], frozenset[EnvName]],
        parser: LatexParser,
        clock: Callable[[], float],
        doc_of: Callable[[Pin], str] = lambda pin: pin.core.doc or "",
        writer: LinkWriter | None = None,
        placing: PairPlacing | None = None,
    ) -> None:
        """A service over the declared pairs, the link state file, the manuscript tree root and the state folder, the
        floating environments, the LaTeX parser and a monotonic clock; nothing remembered yet. doc_of names the
        document a pin belongs to (the run binds limn.runtime.documents.pin_doc_key: a pin stored without one is
        the first document's). writer is what switching a link needs (set_link), placing what a pair place needs of
        the builds (place); a service without them answers neither."""
        self._pairs: Callable[[], Sequence[PairDocs]] = pairs
        self._links_file: Callable[[], Path] = links_file
        self._root: Callable[[], Path] = root
        self._state: Callable[[], Path] = state
        self._floats: Callable[[], frozenset[EnvName]] = floats
        self._parser: LatexParser = parser
        self._clock: Callable[[], float] = clock
        self._doc_of: Callable[[Pin], str] = doc_of
        self._writer: LinkWriter | None = writer
        self._placing: PairPlacing | None = placing
        self._memory: dict[str, _Kept] = {}
        self._guard: threading.Lock = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._links_kept: tuple[tuple[str, int, int, int, int, int, int], LinkFile] | None = None
        self._lags: dict[str, _LagKept] = {}
        self._lag_tried: dict[str, float] = {}
        self._lag_wanted: set[str] = set()
        self._history: KeptHistory = KeptHistory()

    def declared(self) -> Sequence[PairDocs]:
        """The declared pairs, in declared order."""
        return self._pairs()

    def pair_for(self, doc_key: str) -> PairDocs | None:
        """The pair the document keyed doc_key is a side of, or None."""
        return next((p for p in self._pairs() if doc_key in (p.decl.source, p.decl.translation)), None)

    def link(self, pair: PairDocs) -> LinkValue:
        """The pair's link as pairs.json says it now (read at this call; never written here)."""
        return link_value(self._read_links(), PairKey(pair.decl.key))

    def aligned(self, pair: PairDocs) -> AlignedNow:
        """The pair's alignment about today's files: the remembered one when a stat says it still is, else computed
        now - once for every ask that comes while it is computed - and remembered in place of the pair's last one."""
        return self._aligned_entry(pair).result

    def _aligned_entry(self, pair: PairDocs) -> _Kept:
        """aligned, as the remembered entry itself: the result with the files it is about."""
        kept = self._entry(pair)
        if kept is not None:
            return kept
        with self._lock_of(pair.decl.key):
            kept = self._entry(pair)
            if kept is not None:
                return kept
            fresh = self._compute(pair)
            with self._guard:
                self._memory[pair.decl.key] = fresh
            return fresh

    def remembered(self, pair: PairDocs) -> AlignedNow | None:
        """The remembered result when a stat says it is about today's files, else None. Never reads a manuscript
        file and never computes."""
        return self._kept(pair)

    def rev(
        self, pair: PairDocs, value: LinkValue | None = None, entry: _Kept | None = None, lag: LagNow | None = None
    ) -> str:
        """pair_rev: 12 hexadecimal characters that change when the pair's link, its link error, the identities of
        the files its remembered result is about, the file each name it read led to, or its lag list - its state,
        its error or any row, the count staying or not - change (spec §8). value is the link already read for this
        answer; None reads it now. entry is the remembered entry the answer is about; None takes the one remembered
        now. lag is the lag list already taken for this answer; None takes it now."""
        value = value if value is not None else self.link(pair)
        lag = lag if lag is not None else self.lag(pair, value, entry)
        kept = entry
        if kept is None:
            with self._guard:
                kept = self._memory.get(pair.decl.key)
        files = "-" if kept is None else ";".join(_identity_text(i) for i in kept.files)
        names = (
            "-"
            if kept is None
            else ";".join("%s>%s" % (way.name, _identity_text(way.identity)) for way in kept.reached)
        )
        rows = hashlib.blake2s("\n".join(map(repr, lag.rows)).encode("utf-8", errors="replace")).hexdigest()
        text = "%s|%s|%s|%s|%s|%s|%s" % (value.linked, value.error or "-", files, names, lag.state, lag.error, rows)
        return hashlib.blake2s(text.encode("utf-8", errors="replace"), digest_size=6).hexdigest()

    def lag(self, pair: PairDocs, value: LinkValue | None = None, entry: _Kept | None = None) -> LagNow:
        """The pair's lag list from memory, never computed here (spec §6 lag_state): off when the link is off; ready
        with its rows, or unavailable with why, when the last computation is about entry - the remembered alignment
        entry the answer is about; None takes the one about today's files, a failed one past FAILED_FOR too - and no
        ref file of the repository moved since; else pending. An entry too large to align is unavailable by itself:
        nothing is computed for it. value is the link already read; None reads it now. A stat per ref file, no read and
        no git."""
        value = value if value is not None else self.link(pair)
        if not value.linked:
            return LagNow("off", None, ())
        about = entry if entry is not None else self._entry(pair, expire=False)
        if about is not None and about.result == TooLarge():
            return LagNow("unavailable", "pair_too_large", ())
        with self._guard:
            kept = self._lags.get(pair.decl.key)
        if about is None or kept is None or kept.entry is not about or not _refs_hold(kept.refs):
            return LagNow("pending", None, ())
        match kept.outcome:
            case str() as error:
                return LagNow("unavailable", error, ())
            case tuple() as rows:
                return LagNow("ready", None, rows)

    def lag_due(self) -> bool:
        """Whether a lag computation held back by LAG_EVERY may run now: the maintenance run's watch then runs a pass
        although no file changed again (limn.pins.maintenance.PinMaintenance.due)."""
        now = self._clock()
        with self._guard:
            return any(now - self._lag_tried.get(key, now) >= LAG_EVERY for key in self._lag_wanted)

    def brief(
        self, doc_key: str, links: LinkFile | None = None, entry: _Kept | None = None, lag: LagNow | None = None
    ) -> dict[str, object] | None:
        """The pair facts a document entry of /api/docs and /api/meta carries (spec §8), or None when the document
        keyed doc_key is in no pair: the other document's key, this one's role, whether the pair is linked, then -
        only when they exist - link_error, at and by, then lag_state, lag_n (the number of rows when the list is
        ready, else None) and pair_rev. Reads pairs.json once - or takes links, a link file already read for this
        answer - and the run's memory (or entry, the remembered entry the answer is about, and lag, the lag list
        already taken for it); never aligns, never reads a manuscript file and never runs git, so a poll can carry
        it."""
        pair = self.pair_for(doc_key)
        if pair is None:
            return None
        value = self.link(pair) if links is None else link_value(links, PairKey(pair.decl.key))
        source = doc_key == pair.decl.source
        out: dict[str, object] = {
            "doc": pair.decl.translation if source else pair.decl.source,
            "role": "source" if source else "translation",
            "linked": value.linked,
        }
        if value.error is not None:
            out["link_error"] = value.error
        if value.at is not None:
            out["at"] = value.at
        if value.by is not None:
            out["by"] = {"login": value.by.login, "name": value.by.name}
        lag = lag if lag is not None else self.lag(pair, value, entry)
        out["lag_state"] = lag.state
        out["lag_n"] = len(lag.rows) if lag.state == "ready" else None
        out["pair_rev"] = self.rev(pair, value, entry, lag)
        return out

    def pair_view(self, doc_key: str) -> PairView | None:
        """GET /api/pair's values for the document keyed doc_key, or None when it is in no pair: the pair is aligned
        now when no remembered alignment is about today's files, and the bundle counts and the brief's pair_rev are
        both of that one entry - another ask that aligns the pair meanwhile lends neither - and so is the lag list
        (lag: one taking of it serves the brief and the rows), all of one reading of pairs.json, so a switch meanwhile
        cannot make the answer linked with no list or unlinked with one. Counts are all zero for a pair that cannot be
        aligned (too large, unreadable)."""
        pair = self.pair_for(doc_key)
        if pair is None:
            return None
        entry = self._aligned_entry(pair)
        match entry.result:
            case Aligned() as now:
                counts = blocks_by_level(now.alignment)
            case TooLarge() | Unreadable():
                counts = BlockCounts(Count(0), Count(0), Count(0))
        links = self._read_links()
        lag = self.lag(pair, link_value(links, PairKey(pair.decl.key)), entry)
        brief = self.brief(doc_key, links=links, entry=entry, lag=lag)
        if brief is None:
            raise RuntimeError("the document %s is in no pair" % doc_key)
        return PairView(brief, counts, lag)

    def blocks(self, doc_key: str) -> BlockCounts | None:
        """How many bundles of each level the alignment of the pair of the document keyed doc_key holds, aligning it
        now when no remembered alignment is about today's files (aligned); all zero when it cannot be aligned (too
        large, unreadable). None when the document is in no pair."""
        pair = self.pair_for(doc_key)
        if pair is None:
            return None
        match self.aligned(pair):
            case Aligned() as now:
                return blocks_by_level(now.alignment)
            case TooLarge() | Unreadable():
                return BlockCounts(Count(0), Count(0), Count(0))

    def set_link(self, pair: PairDocs, linked: bool, authority: object, doc: Doc) -> LinkOutcome:
        """Switch pair's link to linked for POST /api/pair-link on doc (spec §2 쓰기), as authority (its login and name
        are recorded), and answer the pair's brief from doc's side.

        The authority must be this run's, for "pair-link" on doc (writer.authorize; else 403 invalid_authority,
        before anything is read). pairs.json that cannot be opened answers LinkStateUnreadable and writes nothing. Switching on aligns the
        pair now, before the pin lock is taken, so the pins.md of this request has the places. Under the pin lock the
        file is read again and its next bytes made (next_bytes): none - the value is already so - writes nothing;
        else the pin store writes pairs.json, then pins.md drawn with the file about to be written (write_link); a
        damaged file's bytes are kept as a .bak first. No alignment and no git run under the lock. The brief answered
        is of the file this request left - the one it wrote, or the one it read under the lock when there was nothing
        to write - never one a later switch wrote after it."""
        writer = self._writer
        if writer is None:
            raise RuntimeError("this pair service has no link writer")
        by = writer.authorize(authority, doc)
        match self._read_links():
            case LinkUnreadable():
                return LinkStateUnreadable()
            case LinkMissing() | LinkRead() | LinkDamaged():
                pass
        if linked:
            self.aligned(pair)
        store = writer.store()
        with store.lock:
            file = read_links(self._links_file())
            backup: bytes | None = None
            match file:
                case LinkUnreadable():
                    return LinkStateUnreadable()
                case LinkDamaged(original=original):
                    backup = original
                case LinkMissing() | LinkRead():
                    pass
            ts = writer.wall()
            at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
            declared = [PairKey(p.decl.key) for p in self._pairs()]
            data = next_bytes(file, declared, PairKey(pair.decl.key), linked, at, ts, by)
            if data is None:
                return LinkSet(self._brief_now(doc.key, file))
            about = parse_links(data)
            written = store.write_link(data, backup, lambda pins: writer.render(pins, about))
        match written:
            case PinsMdNotWritten(error=error):
                print("warning: the pair link was written but pins.md was not: %s" % error, file=sys.stderr)
                return LinkSetMdNotWritten(self._brief_now(doc.key, about), error)
            case None:
                return LinkSet(self._brief_now(doc.key, about))

    def place(self, pair: PairDocs, doc: Doc, request: PointRequest | LineRequest) -> PlaceOutcome:
        """Where request - a point of doc's build or lines of a file doc reads - lies in the other document of pair
        (GET /api/pair-place, spec §4).

        No place for an unlinked pair (unlinked, nothing traced) or one that cannot be aligned (pair_too_large,
        source_unreadable). The answer is made on the pair's alignment about today's files (_place_on); a point is
        traced into today's lines, so when the files changed while it was made - the alignment it used is no longer
        the one remembered for today's files - it is made again on the new alignment, PLACE_TRIES times at most, and
        a manuscript that never holds still answers no_source_here. Aligns the pair when no remembered alignment is
        about today's files; writes nothing."""
        placing = self._placing
        if placing is None:
            raise RuntimeError("this pair service has no placing")
        other_key = DocKey(pair.decl.translation if doc.key == pair.decl.source else pair.decl.source)
        if not self.link(pair).linked:
            return PlaceNone(other_key, False, "unlinked")
        for _ in range(PLACE_TRIES):
            match self.aligned(pair):
                case Aligned() as now:
                    pass
                case TooLarge():
                    return PlaceNone(other_key, True, "pair_too_large")
                case Unreadable():
                    return PlaceNone(other_key, True, "source_unreadable")
            outcome = self._place_on(now, pair, doc, request, placing)
            if self.remembered(pair) is now:
                return outcome
        return PlaceNone(other_key, True, "no_source_here")

    def _place_on(
        self, now: Aligned, pair: PairDocs, doc: Doc, request: PointRequest | LineRequest, placing: PairPlacing
    ) -> PlaceOutcome:
        """The place of request on the alignment now. The request becomes doc's blocks: a line request's lines
        (_line_blocks), a point by the probes (_point_blocks). The answer has both sides: the leaving side - those
        blocks (from_place) - and the arriving side (place_of), each with where its lines print on its own document's
        build on screen (_printed), measured only on the lines the alignment read; an empty arriving side is placed
        at its after (else before) line, with no boxes."""
        side: Side = "source" if doc.key == pair.decl.source else "translation"
        other = pair.translation if side == "source" else pair.source
        other_key = DocKey(other.key)
        read, read_other = (now.source, now.translation) if side == "source" else (now.translation, now.source)
        match request:
            case LineRequest():
                found = _line_blocks(read, request)
            case PointRequest():
                found = _point_blocks(read, doc, request, placing)
        match found:
            case FileNotInDoc():
                return found
            case str() as why:
                return PlaceNone(other_key, True, why)
            case tuple() as blocks:
                pass
        leaving, arriving = from_place(now.alignment, side, blocks), place_of(now.alignment, side, blocks)
        if leaving is None or arriving is None:
            return PlaceNone(other_key, True, "no_text_here")
        if arriving.ranges:
            arrived = _printed(placing, other, arriving.ranges, read_other)
        else:
            arrived = _at_edge(placing, other, arriving.after or arriving.before, read_other)
        return PlaceFound(
            other_key,
            now.alignment.partial,
            Where(leaving, _printed(placing, doc, leaving.ranges, read)),
            Where(arriving, arrived),
        )

    def _brief_now(self, doc_key: str, links: LinkFile) -> dict[str, object]:
        """brief of a document known to be in a pair, from the link file links."""
        brief = self.brief(doc_key, links)
        if brief is None:
            raise RuntimeError("the document %s is in no pair" % doc_key)
        return brief

    def md_facts(self, pins: Sequence[Pin], stands: AnchorStands, links: LinkFile | None = None) -> PairsMd | None:
        """What pins.md says of the pairs for pins, or None when no pair is declared (spec §7, §11).

        The link is read now from pairs.json, or taken from links - the file about to be written, for a switch that
        draws pins.md under the pin lock before it writes. Only remembered alignments are used: a linked pair without
        one about today's files says its places are pending and places no pin; one too large to align places none and
        says nothing, past FAILED_FOR too (nothing is being computed). A pin gets a place when it is open, a line pin
        of one of a linked pair's documents, its file was read by the alignment and its anchor stands (stands) on the
        lines the alignment read. A linked pair's line says its lag list is pending or unavailable when it is (lag),
        and a ready list with rows is a section. Never reads a manuscript file, never computes and never runs git."""
        declared = self._pairs()
        if not declared:
            return None
        file = links if links is not None else self._read_links()
        lines: list[PairLine] = []
        places: dict[PinId, PinPlace] = {}
        sections: list[LagSection] = []
        for pair in declared:
            value = link_value(file, PairKey(pair.decl.key))
            pending = False
            lag = self.lag(pair, value)
            if lag.state == "ready" and lag.rows:
                sections.append(LagSection(DocKey(pair.decl.source), DocKey(pair.decl.translation), lag.rows))
            if value.linked:
                entry = self._entry(pair, expire=False)
                match None if entry is None else entry.result:
                    case Aligned() as now:
                        for pin in pins:
                            match pin:
                                case OpenPin():
                                    at = self._pin_place(pair, now, pin, stands)
                                case ReviewPin() | DonePin():
                                    at = None  # pins.md lists open pins only
                            if at is not None and pin.core.id is not None:
                                places[PinId(pin.core.id)] = at
                    case TooLarge():
                        pass
                    case Unreadable() | None:
                        pending = True
            lines.append(
                PairLine(
                    pair.source.name,
                    DocKey(pair.decl.source),
                    pair.translation.name,
                    DocKey(pair.decl.translation),
                    value.linked,
                    value.error,
                    pending,
                    "pending" if lag.state == "pending" else "unavailable" if lag.state == "unavailable" else "none",
                )
            )
        return PairsMd(tuple(lines), places, tuple(sections))

    def refresh(self) -> None:
        """Bring every linked pair's alignment up to today's files (aligned), then its lag list when that is due
        (_refresh_lag): the maintenance run calls this before it takes the pin lock, so the pins.md it draws has
        today's places and list. An unlinked pair runs no git and has no list waiting. A lag computation that raises
        is reported and leaves the other pairs and the pass to run; its list stays pending."""
        for pair in self._pairs():
            key = pair.decl.key
            if not self.link(pair).linked:
                with self._guard:
                    self._lag_wanted.discard(key)
                continue
            entry = self._aligned_entry(pair)
            try:
                self._refresh_lag(pair, entry)
            except Exception as error:  # noqa: BLE001 — one pair's list must not stop the others or the pin pass
                text = "warning: the lag list of the pair %s could not be computed: %s" % (key, error)
                diagnostics.emit("pair lag:" + type(error).__name__, lambda text=text: text)

    def _refresh_lag(self, pair: PairDocs, entry: _Kept) -> None:
        """Compute the pair's lag list on entry when its inputs changed since the last computation - another entry,
        another repository or HEAD commit (read now, with the ref files' stamps: _repository_now), or a failure
        LAG_RETRIED names - and the last one is LAG_EVERY seconds old; a computation that must wait, or one whose HEAD
        kept moving while it was read, is noted for lag_due. A ref file whose stamp alone moved (a branch made, refs
        packed) is stamped again without computing. A pair too large to align runs no git (lag says it is unavailable);
        one that cannot be read stays pending."""
        key = pair.decl.key
        match entry.result:
            case Aligned() as now:
                pass
            case TooLarge():
                with self._guard:
                    self._lags.pop(key, None)
                    self._lag_wanted.discard(key)
                return
            case Unreadable():
                return
        budget = Budget()
        settled = self._repository_now(budget)
        if settled is None:
            with self._guard:
                self._lag_tried[key] = self._clock()
                self._lag_wanted.add(key)
            return
        repo, refs = settled
        match repo:
            case str():
                top, head = None, None
            case Repository():
                top, head = repo.top, repo.head
        with self._guard:
            kept = self._lags.get(key)
            tried = self._lag_tried.get(key)
        if (
            kept is not None
            and kept.entry is entry
            and (kept.top, kept.head) == (top, head)
            and kept.outcome not in LAG_RETRIED
        ):
            with self._guard:
                self._lags[key] = _LagKept(entry, top, head, refs, kept.outcome)
                self._lag_wanted.discard(key)
            return
        clock = self._clock()
        if tried is not None and clock - tried < LAG_EVERY:
            with self._guard:
                self._lag_wanted.add(key)
            return
        with self._guard:
            self._lag_tried[key] = clock
        match repo:
            case str() as error:
                outcome: tuple[LagRow, ...] | LagError = error
            case Repository():
                source, translation = now.source.lines, now.translation.lines
                git_lines = {**now.source.git_lines, **now.translation.git_lines}
                floats = self._floats()
                split = partial(file_blocks, floats=floats, parser=self._parser)
                outcome = rows_in(repo, now.alignment, source, translation, self._history, budget, split, git_lines)
        with self._guard:
            self._lags[key] = _LagKept(entry, top, head, refs, outcome)
            self._lag_wanted.discard(key)

    def _repository_now(self, budget: Budget) -> tuple[Repository | LagError, tuple[tuple[Path, Stamp], ...]] | None:
        """The repository that holds the manuscripts and its ref files' stamps, taken so that they agree: HEAD is read,
        the ref files stamped, then HEAD read again; when it moved in between (a commit, a checkout) all of it is taken
        again, at most REPO_TRIES times. None when HEAD kept moving: the list is computed on a later pass. Stamps
        taken after a commit the HEAD read missed would let an old list read ready."""
        for _try in range(REPO_TRIES):
            repo = git_queries.repository(self._root(), budget)
            match repo:
                case str():
                    return repo, ()
                case Repository():
                    pass
            refs = tuple((path, _stamp(path)) for path in repo.ref_files())
            again = git_queries.head_names(repo.top, budget)
            match again:
                case str() as error:
                    return error, ()
                case (commit, ref):
                    if (commit, ref) == (repo.head, repo.head_ref):
                        return repo, refs
        return None

    def watched(self) -> set[Path]:
        """Every file whose change may change a pair's places or list: both main files of every pair, every file the
        remembered alignments read and the name each was reached by, the names TeX would have read first that were
        no file, and the ref files of the repository a list was last computed in (HEAD, the branch file it names,
        packed-refs, a reftable's table list) - so a commit is noticed by a stat."""
        out: set[Path] = set()
        for pair in self._pairs():
            out.update((pair.source.main, pair.translation.main))
            with self._guard:
                kept = self._memory.get(pair.decl.key)
                lag = self._lags.get(pair.decl.key)
            if lag is not None:
                out.update(path for path, _stamp in lag.refs)
            if kept is not None:
                out.update(Path(identity.path) for identity in kept.files)
                out.update(way.name for way in kept.reached)
                out.update(kept.absent)
        return out

    def placer(self, doc_key: str, stands: AnchorStands) -> Callable[[Pin], PinPlace | None] | None:
        """Where the line pins of the document keyed doc_key stand in the other document of its pair (spec §5), or None
        when no pin of it can have a place: it is in no pair, the pair is not linked, or it cannot be aligned (too
        large, unreadable). Reads the link once and aligns the pair now when no remembered alignment is about today's
        files (aligned), so a listing asks once per document. The answer places a pin of any state while its anchor
        stands (stands) on the lines the alignment read (_pin_place)."""
        pair = self.pair_for(doc_key)
        if pair is None or not self.link(pair).linked:
            return None
        match self.aligned(pair):
            case Aligned() as now:
                return lambda pin: self._pin_place(pair, now, pin, stands)
            case TooLarge() | Unreadable():
                return None

    def _pin_place(self, pair: PairDocs, now: Aligned, pin: Pin, stands: AnchorStands) -> PinPlace | None:
        """Where pin stands in the other document of pair by the alignment now, or None: not a line pin of one of the
        pair's documents, its file not among the files read (a partial read's file past the limit too), its anchor
        not standing on those lines, or no block. The pin's state does not matter."""
        match pin.core.place:
            case LineSpan() as span:
                pass
            case Region() | None:
                return None
        doc = self._doc_of(pin)
        side: Side
        if doc == pair.decl.source:
            side, read, other = "source", now.source, pair.decl.translation
        elif doc == pair.decl.translation:
            side, read, other = "translation", now.translation, pair.decl.source
        else:
            return None
        rel = self._rel(pin, span)
        lines = read.lines.get(rel) if rel is not None else None
        if rel is None or lines is None or not stands(pin, lines):
            return None
        blocks = overlapping(read.by_line, Span(rel, LineNo(span.lo), LineNo(span.hi)))
        place = place_of(now.alignment, side, blocks)
        return None if place is None else PinPlace(DocKey(other), place)

    def _rel(self, pin: Pin, span: LineSpan) -> FileRel | None:
        """A line pin's file below the manuscript root: its stored path (span.file) made relative to the root, else, when
        the manuscript was somewhere else then, its stored file_rel, else None. A file_rel that the path does not end
        with is of a file the pin has left."""
        try:
            return FileRel(Path(span.file).relative_to(self._root()).as_posix())
        except ValueError:
            kept = Path(pin.core.file_rel or "").parts
            if pin.core.file_rel and Path(span.file).parts[-len(kept) :] == kept:
                return FileRel(pin.core.file_rel)
            return None

    def _read_links(self) -> LinkFile:
        """pairs.json as read_links reads it now, its last parse reused while an lstat of the file gives the same
        device, inode, size, modification time (ns), mode and change time (ns): a poll then costs a stat, not a read.
        The pin store replaces the file whole (a new inode), so a write is never missed; a change of mode alone moves
        the mode and the change time, so a file that can no longer be opened is read again at once. A file that cannot
        be stat'ed is read each time, and so is one that was there and could not be opened: a failed read is never
        kept."""
        path = self._links_file()
        try:
            st = os.lstat(path)
        except OSError:
            return read_links(path)
        key = (str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode, st.st_ctime_ns)
        with self._guard:
            kept = self._links_kept
        if kept is not None and kept[0] == key:
            return kept[1]
        file = read_links(path)
        match file:
            case LinkUnreadable():
                return file
            case LinkMissing() | LinkRead() | LinkDamaged():
                pass
        with self._guard:
            self._links_kept = (key, file)
        return file

    def _lock_of(self, key: str) -> threading.Lock:
        """The lock one computation of the pair key holds."""
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def _kept(self, pair: PairDocs) -> AlignedNow | None:
        """The remembered result of pair when it is about today's files, else None."""
        entry = self._entry(pair)
        return None if entry is None else entry.result

    def _entry(self, pair: PairDocs, expire: bool = True) -> _Kept | None:
        """The remembered entry of pair when it is about today's files, else None; one that is no alignment only
        until FAILED_FOR seconds after it was computed, unless expire is False."""
        with self._guard:
            kept = self._memory.get(pair.decl.key)
        if kept is None:
            return None
        if expire and kept.failed_at is not None and self._clock() - kept.failed_at >= FAILED_FOR:
            return None
        root, state = self._root(), self._state()
        for way in kept.reached:
            match file_in_tree(str(way.name), root, state):
                case ManuscriptFile() as file:
                    if file.identity() != way.identity:
                        return None
                case BadPath() | OutsideTree() | NotAFile():
                    return None
        for path in kept.absent:
            match file_in_tree(str(path), root, state):
                case ManuscriptFile():
                    return None
                case BadPath() | OutsideTree() | NotAFile():
                    pass
        return kept

    def _compute(self, pair: PairDocs) -> _Kept:
        """Read both documents and align them; a document too large or unreadable is the pair's result, about the two
        main files: those that are there by their identities, the others as names that were no file."""
        root, state, floats = self._root(), self._state(), self._floats()
        read: list[ReadDoc] = []
        for doc in (pair.source, pair.translation):
            match read_document(doc.main, root, state, floats, self._parser):
                case ReadDoc() as got:
                    read.append(got)
                case TooLarge() | Unreadable() as failed:
                    reached = self._mains(pair)
                    there = {way.name for way in reached}
                    gone = tuple(m for m in (pair.source.main, pair.translation.main) if m not in there)
                    return _Kept(failed, tuple(way.identity for way in reached), reached, gone, self._clock())
        source, translation = read
        alignment = align(source.blocks, translation.blocks, source.partial or translation.partial)
        return _Kept(
            Aligned(alignment, source, translation),
            source.files + translation.files,
            source.reached + translation.reached,
            source.absent + translation.absent,
            None,
        )

    def _mains(self, pair: PairDocs) -> tuple[Reached, ...]:
        """The pair's two main files now (those that are files), each by its path with its identity."""
        out: list[Reached] = []
        for doc in (pair.source, pair.translation):
            match file_in_tree(str(doc.main), self._root(), self._state()):
                case ManuscriptFile() as file:
                    identity = file.identity()
                    if identity is not None:
                        out.append(Reached(doc.main, identity))
                case BadPath() | OutsideTree() | NotAFile():
                    pass
        return tuple(out)


def _stamp(path: Path) -> Stamp:
    """path's stamp now: modification time (ns), size and inode, None when it cannot be stat'ed (a ref file that is
    not there: a branch with no loose file, a repository without packed-refs)."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino


def _refs_hold(refs: Sequence[tuple[Path, Stamp]]) -> bool:
    """Whether every ref file still has the stamp it had (nothing committed, checked out or packed since)."""
    return all(_stamp(path) == stamp for path, stamp in refs)


def _identity_text(identity: FileIdentity) -> str:
    """One file identity as text for pair_rev."""
    return "%s:%d:%d:%d:%d:%d" % (
        identity.path,
        identity.dev,
        identity.inode,
        identity.size,
        identity.mtime_ns,
        identity.ctime_ns,
    )


def _line_blocks(read: ReadDoc, request: LineRequest) -> tuple[BlockIndex, ...] | FileNotInDoc | NoPlace:
    """The blocks of the document read that a line request's lines overlap. A file the document does not read is
    FileNotInDoc when the document was read to its end, and pair_too_large when the read stopped at the file limit -
    the file may be one past it (spec §3 한도). Lines in no block (blank lines, comments, the preamble) are
    no_text_here."""
    if request.file not in read.lines:
        return "pair_too_large" if read.partial else FileNotInDoc(request.file)
    blocks = overlapping(read.by_line, Span(request.file, request.lo, request.hi))
    return blocks if blocks else "no_text_here"


def _clamped(value: float) -> float:
    """value within a page, 0..1."""
    return min(max(value, 0.0), 1.0)


def _point_blocks(
    read: ReadDoc, doc: Doc, point: PointRequest, placing: PairPlacing
) -> tuple[BlockIndex, ...] | NoPlace:
    """The blocks of the document read that a point traces to: each probe point (PROBES, a point already asked is not
    asked again) is traced in turn (placing.locate) and the first whose lines overlap a block wins - lines in no block,
    or in a file the read did not reach, are passed over. So is a float that prints elsewhere (_beside_float): the
    first of those wins only when no other probe does. A build that is gone ends the probing (pdf_build_gone);
    otherwise, with no win, the first of PROBE_FAILURES a probe met (a file past the limit of a partial read counts as
    pair_too_large), else no_text_here."""
    met: set[NoPlace] = set()
    asked: set[tuple[float, float]] = set()
    elsewhere: tuple[BlockIndex, ...] = ()
    for dx, dy in PROBES:
        at = (_clamped(point.x + dx), _clamped(point.y + dy))
        if at in asked:
            continue
        asked.add(at)
        probe = PointRequest(point.page, at[0], at[1], point.pdf_build)
        match placing.locate(doc, probe):
            case BuildGone():
                return "pdf_build_gone"
            case Located(file=file, lo=lo, hi=hi):
                if file not in read.lines:
                    if read.partial:
                        met.add("pair_too_large")
                    continue
                blocks = overlapping(read.by_line, Span(file, lo, hi))
                if blocks and _beside_float(read, doc, blocks, probe, placing):
                    elsewhere = elsewhere or blocks
                elif blocks:
                    return blocks
            case NoTextHere():
                pass
            case NoSourceHere():
                met.add("no_source_here")
            case SourceUnreadable():
                met.add("source_unreadable")
    if elsewhere:
        return elsewhere
    for why in PROBE_FAILURES:
        if why in met:
            return why
    return "no_text_here"


def _beside_float(
    read: ReadDoc, doc: Doc, blocks: tuple[BlockIndex, ...], probe: PointRequest, placing: PairPlacing
) -> bool:
    """Whether blocks are one floating block (a figure, a table) that prints away from probe. SyncTeX answers a point
    with no text at it - the gap between two columns - with the lines read last beside it, and those may be a float's,
    set in the other column or on another page. False where the build on screen, the one that can be measured, is not
    the probe's or does not print the float."""
    block = read.blocks[blocks[0]]
    if len(blocks) > 1 or not block.floating:
        return False
    match placing.printed(doc, Span(block.file, block.lo, block.hi), read.lines.get(block.file, ())):
        case NotPrinted():
            return False
        case Printed(pdf_build=build, boxes=boxes):
            return probe.pdf_build in (None, build) and not any(
                box.page == probe.page and box.x <= probe.x <= box.x + box.w and box.y <= probe.y <= box.y + box.h
                for box in boxes
            )


def _printed(placing: PairPlacing, doc: Doc, spans: Sequence[Span], read: ReadDoc) -> PrintResult:
    """Where spans (a place's ranges, not empty) print on doc's build on screen, measured on the lines read has of
    each file (the alignment's): page and top are where the first span starts to print (_first_print) - a range running
    into the next column or page can hold a box above it - and the boxes are the pieces of every span, the first
    included, that prints on that build. No build is no_build; a start that does not print is not_in_build, whatever
    the rest of the first span and the later spans do."""
    match _first_print(placing, doc, spans[0], read):
        case Printed() as first:
            pass
        case NotPrinted() as missing:
            return missing
    boxes: list[Piece] = []
    for span in spans:
        match placing.printed(doc, span, read.lines.get(span.file, ())):
            case Printed() as got:
                if got.pdf_build == first.pdf_build:
                    boxes.extend(got.boxes)
            case NotPrinted():
                pass
    return Printed(first.page, first.y, first.pdf_build, tuple(boxes))


def _first_print(placing: PairPlacing, doc: Doc, head: Span, read: ReadDoc) -> PrintResult:
    """Where head starts to print on doc's build on screen, with no boxes: where its first line prints, measured on
    that line alone, unless head opens with a floating block (a figure, a table) that prints there: then that block's
    first piece. TeX sets a float where it finds room, and its \\begin line answers the text it stands beside in the
    manuscript, or nothing."""
    for block in read.blocks:
        if block.floating and block.file == head.file and block.lo == head.lo:
            match placing.printed(doc, Span(block.file, block.lo, block.hi), read.lines.get(block.file, ())):
                case Printed() as got:
                    return Printed(got.page, got.y, got.pdf_build, ())
                case NotPrinted():
                    break
    return _at_edge(placing, doc, Edge(head.file, head.lo), read)


def _at_edge(placing: PairPlacing, doc: Doc, edge: Edge | None, read: ReadDoc) -> PrintResult:
    """Where one line prints on doc's build on screen, with no boxes, measured on the lines read has of its file: the
    line an empty side stands after or before (spec §4, 보충 4). None - a document with no block at all - prints
    nowhere (not_in_build)."""
    if edge is None:
        return NotPrinted("not_in_build")
    match placing.printed(doc, Span(edge.file, edge.line, edge.line), read.lines.get(edge.file, ())):
        case Printed() as got:
            return Printed(got.page, got.y, got.pdf_build, ())
        case NotPrinted() as missing:
            return missing
