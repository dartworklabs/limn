"""This run's translation pairs: the declared pairs with their documents, each pair's link read now, and one
alignment per pair kept in memory (spec §3 기억, §11).

An alignment is kept with the identity of every file both documents read, the name each was reached by, and the
names TeX would have read first that were no file. It is about today's files while each name still leads to a file
of the same identity (a name that is a symlink pointed elsewhere does not) and none of those names is a file now - a
stat per file, never a read. A pair keeps one result: a new one replaces the old.
Asks of the same pair at once wait for one computation (a lock per pair, the memory looked at again inside it).
A document that cannot be aligned (too large, unreadable) is remembered too, by its two main files, for at most
FAILED_FOR seconds, so a run of asks reads it once and a file that comes back is noticed. Nothing is written.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.pins.model import DonePin, LineSpan, OpenPin, Pin, Region, ReviewPin
from limn.pins.pairing.align_rules import align, blocks_by_level, from_place, place_of
from limn.pins.pairing.block_rules import overlapping
from limn.pins.pairing.link_parse import link_value, next_bytes, parse_links
from limn.pins.pairing.link_queries import read_links
from limn.pins.pairing.model import (
    Alignment,
    BlockCounts,
    BlockIndex,
    BuildGone,
    Count,
    DocKey,
    Edge,
    EnvName,
    FileNotInDoc,
    FileRel,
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
from limn.pins.pairing.reading_service import LatexParser, Reached, ReadDoc, Unreadable, read_document
from limn.pins.store import PinsMdNotWritten, PinStore
from limn.platform.files import BadPath, FileIdentity, ManuscriptFile, NotAFile, OutsideTree, file_in_tree
from limn.runtime.documents import Doc, PairDecl

# Whether a stored line pin's anchor stands on its stored lines in lines (a file's lines as the alignment read
# them): bound by the pins assembly to limn.pins.location.mapping.anchor_stands on the pin's anchor, lo and hi.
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
class PairView:
    """GET /api/pair's two values, both of one remembered alignment: the document entry's pair facts (brief) and the
    bundle counts by level."""

    brief: dict[str, object]
    blocks: BlockCounts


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

    def rev(self, pair: PairDocs, value: LinkValue | None = None, entry: _Kept | None = None) -> str:
        """pair_rev: 12 hexadecimal characters that change when the pair's link, its link error or the identities of
        the files its remembered result is about change (spec §8). value is the link already read for this answer;
        None reads it now. entry is the remembered entry the answer is about; None takes the one remembered now."""
        value = value if value is not None else self.link(pair)
        kept = entry
        if kept is None:
            with self._guard:
                kept = self._memory.get(pair.decl.key)
        files = "-" if kept is None else ";".join(_identity_text(i) for i in kept.files)
        text = "%s|%s|%s" % (value.linked, value.error or "-", files)
        return hashlib.blake2s(text.encode("utf-8", errors="replace"), digest_size=6).hexdigest()

    def brief(
        self, doc_key: str, links: LinkFile | None = None, entry: _Kept | None = None
    ) -> dict[str, object] | None:
        """The pair facts a document entry of /api/docs and /api/meta carries (spec §8), or None when the document
        keyed doc_key is in no pair: the other document's key, this one's role, whether the pair is linked, then -
        only when they exist - link_error, at and by, then pair_rev. Reads pairs.json once - or takes links, a link
        file already read for this answer - and the run's memory (or entry, the remembered entry the answer is
        about); never aligns and never reads a manuscript file, so a poll can carry it."""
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
        out["pair_rev"] = self.rev(pair, value, entry)
        return out

    def pair_view(self, doc_key: str) -> PairView | None:
        """GET /api/pair's values for the document keyed doc_key, or None when it is in no pair: the pair is aligned
        now when no remembered alignment is about today's files, and the bundle counts and the brief's pair_rev are
        both of that one entry - another ask that aligns the pair meanwhile lends neither. Counts are all zero for a
        pair that cannot be aligned (too large, unreadable)."""
        pair = self.pair_for(doc_key)
        if pair is None:
            return None
        entry = self._aligned_entry(pair)
        match entry.result:
            case Aligned() as now:
                counts = blocks_by_level(now.alignment)
            case TooLarge() | Unreadable():
                counts = BlockCounts(Count(0), Count(0), Count(0))
        brief = self.brief(doc_key, entry=entry)
        if brief is None:
            raise RuntimeError("the document %s is in no pair" % doc_key)
        return PairView(brief, counts)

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
        draws pins.md under the pin lock before it writes. Only remembered alignments are used (remembered): a
        linked pair without one about today's files says its places are pending and places no pin; one too large to
        align places none. A pin gets a place when it is open, a line pin of one of a linked pair's documents, its
        file was read by the alignment and its anchor stands (stands) on the lines the alignment read. Never reads a
        manuscript file and never computes."""
        declared = self._pairs()
        if not declared:
            return None
        file = links if links is not None else self._read_links()
        lines: list[PairLine] = []
        places: dict[PinId, PinPlace] = {}
        for pair in declared:
            value = link_value(file, PairKey(pair.decl.key))
            pending = False
            if value.linked:
                match self.remembered(pair):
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
                    "none",
                )
            )
        return PairsMd(tuple(lines), places)

    def refresh(self) -> None:
        """Bring every linked pair's alignment up to today's files (aligned): the maintenance run calls this before
        it takes the pin lock, so the pins.md it draws has today's places."""
        for pair in self._pairs():
            if self.link(pair).linked:
                self.aligned(pair)

    def watched(self) -> set[Path]:
        """Every file whose change may change a pair's places: both main files of every pair, every file the
        remembered alignments read and the name each was reached by, and the names TeX would have read first that
        were no file."""
        out: set[Path] = set()
        for pair in self._pairs():
            out.update((pair.source.main, pair.translation.main))
            with self._guard:
                kept = self._memory.get(pair.decl.key)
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

    def pin_place(self, pin: Pin, stands: AnchorStands) -> PinPlace | None:
        """Where pin stands in the other document of its document's pair, or None (placer): one pin's ask."""
        place = self.placer(self._doc_of(pin), stands)
        return None if place is None else place(pin)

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
        blocks = overlapping(read.blocks, Span(rel, LineNo(span.lo), LineNo(span.hi)))
        place = place_of(now.alignment, side, blocks)
        return None if place is None else PinPlace(DocKey(other), place)

    def _rel(self, pin: Pin, span: LineSpan) -> FileRel | None:
        """A line pin's file below the manuscript root: its stored file_rel, else its stored path (span.file) made
        relative to the root, else None."""
        if pin.core.file_rel:
            return FileRel(pin.core.file_rel)
        try:
            return FileRel(Path(span.file).relative_to(self._root()).as_posix())
        except ValueError:
            return None

    def _read_links(self) -> LinkFile:
        """pairs.json as read_links reads it now, its last parse reused while an lstat of the file gives the same
        device, inode, size, modification time (ns), mode and change time (ns): a poll then costs a stat, not a read.
        The pin store replaces the file whole (a new inode), so a write is never missed; a change of mode alone moves
        the mode and the change time, so a file that can no longer be opened is read again at once. A file that cannot be stat'ed is read each time (missing, unreadable), and so is one that
        could not be opened: a change of mode alone keeps all four, so a failed read is never kept."""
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

    def _entry(self, pair: PairDocs) -> _Kept | None:
        """The remembered entry of pair when it is about today's files, else None."""
        with self._guard:
            kept = self._memory.get(pair.decl.key)
        if kept is None:
            return None
        if kept.failed_at is not None and self._clock() - kept.failed_at >= FAILED_FOR:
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
        """Read both documents and align them; a document too large or unreadable is the pair's result."""
        root, state, floats = self._root(), self._state(), self._floats()
        read: list[ReadDoc] = []
        for doc in (pair.source, pair.translation):
            match read_document(doc.main, root, state, floats, self._parser):
                case ReadDoc() as got:
                    read.append(got)
                case TooLarge() | Unreadable() as failed:
                    reached = self._mains(pair)
                    return _Kept(failed, tuple(way.identity for way in reached), reached, (), self._clock())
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
    blocks = overlapping(read.blocks, Span(request.file, request.lo, request.hi))
    return blocks if blocks else "no_text_here"


def _clamped(value: float) -> float:
    """value within a page, 0..1."""
    return min(max(value, 0.0), 1.0)


def _point_blocks(
    read: ReadDoc, doc: Doc, point: PointRequest, placing: PairPlacing
) -> tuple[BlockIndex, ...] | NoPlace:
    """The blocks of the document read that a point traces to: each probe point (PROBES, a point already asked is not
    asked again) is traced in turn (placing.locate) and the first whose lines overlap a block wins - lines in no block,
    or in a file the read did not reach, are passed over. A build that is gone ends the probing (pdf_build_gone);
    otherwise, with no win, the first of PROBE_FAILURES a probe met (a file past the limit of a partial read counts as
    pair_too_large), else no_text_here."""
    met: set[NoPlace] = set()
    asked: set[tuple[float, float]] = set()
    for dx, dy in PROBES:
        at = (_clamped(point.x + dx), _clamped(point.y + dy))
        if at in asked:
            continue
        asked.add(at)
        match placing.locate(doc, PointRequest(point.page, at[0], at[1], point.pdf_build)):
            case BuildGone():
                return "pdf_build_gone"
            case Located(file=file, lo=lo, hi=hi):
                if file not in read.lines:
                    if read.partial:
                        met.add("pair_too_large")
                    continue
                blocks = overlapping(read.blocks, Span(file, lo, hi))
                if blocks:
                    return blocks
            case NoTextHere():
                pass
            case NoSourceHere():
                met.add("no_source_here")
            case SourceUnreadable():
                met.add("source_unreadable")
    for why in PROBE_FAILURES:
        if why in met:
            return why
    return "no_text_here"


def _printed(placing: PairPlacing, doc: Doc, spans: Sequence[Span], read: ReadDoc) -> PrintResult:
    """Where spans (a place's ranges, not empty) print on doc's build on screen, measured on the lines read has of
    each file (the alignment's): page and top are where the first span's first line prints (spec §4) - the first span
    itself when it prints, else its first line alone, as for a span too long to be marked - and the boxes are the
    pieces of every span that prints on that build. No build is no_build; a first line that does not print is
    not_in_build, whatever the later spans do."""
    head = spans[0]
    match placing.printed(doc, head, read.lines.get(head.file, ())):
        case Printed() as first:
            boxes: list[Piece] = list(first.boxes)
        case NotPrinted(error="no_build") as missing:
            return missing
        case NotPrinted():
            match _at_edge(placing, doc, Edge(head.file, head.lo), read):
                case Printed() as first:
                    boxes = []
                case NotPrinted() as missing:
                    return missing
    for span in spans[1:]:
        match placing.printed(doc, span, read.lines.get(span.file, ())):
            case Printed() as got:
                if got.pdf_build == first.pdf_build:
                    boxes.extend(got.boxes)
            case NotPrinted():
                pass
    return Printed(first.page, first.y, first.pdf_build, tuple(boxes))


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
