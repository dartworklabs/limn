"""This run's translation pairs: the declared pairs with their documents, each pair's link read now, and one
alignment per pair kept in memory (spec §3 기억, §11).

An alignment is kept with the identity of every file both documents read and the names TeX would have read first
that were no file. It is about today's files while a stat of each of those files gives the same identity and none
of those names is a file now - a stat per file, never a read. A pair keeps one result: a new one replaces the old.
Asks of the same pair at once wait for one computation (a lock per pair, the memory looked at again inside it).
A document that cannot be aligned (too large, unreadable) is remembered too, by its two main files, for at most
FAILED_FOR seconds, so a run of asks reads it once and a file that comes back is noticed. Nothing is written.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.pins.pairing.align_rules import align
from limn.pins.pairing.link_parse import link_value
from limn.pins.pairing.link_queries import read_links
from limn.pins.pairing.model import Alignment, EnvName, LinkValue, PairKey, TooLarge
from limn.pins.pairing.reading_service import LatexParser, ReadDoc, Unreadable, read_document
from limn.platform.files import BadPath, FileIdentity, ManuscriptFile, NotAFile, OutsideTree, file_in_tree
from limn.runtime.documents import Doc, PairDecl

FAILED_FOR = 15.0  # seconds a pair that could not be aligned is answered from memory while its main files stay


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
    """One pair's remembered result: the files it is about (their identities, and names that were no file), and, for
    a result that is no alignment, when it was computed."""

    result: AlignedNow
    files: tuple[FileIdentity, ...]
    absent: tuple[Path, ...]
    failed_at: float | None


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
    ) -> None:
        """A service over the declared pairs, the link state file, the manuscript tree root and the state folder, the
        floating environments, the LaTeX parser and a monotonic clock; nothing remembered yet."""
        self._pairs: Callable[[], Sequence[PairDocs]] = pairs
        self._links_file: Callable[[], Path] = links_file
        self._root: Callable[[], Path] = root
        self._state: Callable[[], Path] = state
        self._floats: Callable[[], frozenset[EnvName]] = floats
        self._parser: LatexParser = parser
        self._clock: Callable[[], float] = clock
        self._memory: dict[str, _Kept] = {}
        self._guard: threading.Lock = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def declared(self) -> Sequence[PairDocs]:
        """The declared pairs, in declared order."""
        return self._pairs()

    def pair_for(self, doc_key: str) -> PairDocs | None:
        """The pair the document keyed doc_key is a side of, or None."""
        return next((p for p in self._pairs() if doc_key in (p.decl.source, p.decl.translation)), None)

    def link(self, pair: PairDocs) -> LinkValue:
        """The pair's link as pairs.json says it now (read at this call; never written here)."""
        return link_value(read_links(self._links_file()), PairKey(pair.decl.key))

    def aligned(self, pair: PairDocs) -> AlignedNow:
        """The pair's alignment about today's files: the remembered one when a stat says it still is, else computed
        now - once for every ask that comes while it is computed - and remembered in place of the pair's last one."""
        kept = self._kept(pair)
        if kept is not None:
            return kept
        with self._lock_of(pair.decl.key):
            kept = self._kept(pair)
            if kept is not None:
                return kept
            fresh = self._compute(pair)
            with self._guard:
                self._memory[pair.decl.key] = fresh
            return fresh.result

    def remembered(self, pair: PairDocs) -> AlignedNow | None:
        """The remembered result when a stat says it is about today's files, else None. Never reads a manuscript
        file and never computes."""
        return self._kept(pair)

    def rev(self, pair: PairDocs) -> str:
        """pair_rev: 12 hexadecimal characters that change when the pair's link, its link error or the identities of
        the files its remembered result is about change (spec §8)."""
        value = self.link(pair)
        with self._guard:
            kept = self._memory.get(pair.decl.key)
        files = "-" if kept is None else ";".join(_identity_text(i) for i in kept.files)
        text = "%s|%s|%s" % (value.linked, value.error or "-", files)
        return hashlib.blake2s(text.encode("utf-8", errors="replace"), digest_size=6).hexdigest()

    def _lock_of(self, key: str) -> threading.Lock:
        """The lock one computation of the pair key holds."""
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def _kept(self, pair: PairDocs) -> AlignedNow | None:
        """The remembered result of pair when it is about today's files, else None."""
        with self._guard:
            kept = self._memory.get(pair.decl.key)
        if kept is None:
            return None
        if kept.failed_at is not None and self._clock() - kept.failed_at >= FAILED_FOR:
            return None
        root, state = self._root(), self._state()
        for identity in kept.files:
            match file_in_tree(identity.path, root, state):
                case ManuscriptFile() as file:
                    if file.identity() != identity:
                        return None
                case BadPath() | OutsideTree() | NotAFile():
                    return None
        for path in kept.absent:
            match file_in_tree(str(path), root, state):
                case ManuscriptFile():
                    return None
                case BadPath() | OutsideTree() | NotAFile():
                    pass
        return kept.result

    def _compute(self, pair: PairDocs) -> _Kept:
        """Read both documents and align them; a document too large or unreadable is the pair's result."""
        root, state, floats = self._root(), self._state(), self._floats()
        read: list[ReadDoc] = []
        for doc in (pair.source, pair.translation):
            match read_document(doc.main, root, state, floats, self._parser):
                case ReadDoc() as got:
                    read.append(got)
                case TooLarge() | Unreadable() as failed:
                    return _Kept(failed, self._mains(pair), (), self._clock())
        source, translation = read
        alignment = align(source.blocks, translation.blocks, source.partial or translation.partial)
        return _Kept(
            Aligned(alignment, source, translation),
            source.files + translation.files,
            source.absent + translation.absent,
            None,
        )

    def _mains(self, pair: PairDocs) -> tuple[FileIdentity, ...]:
        """The identities of the pair's two main files now (those that are files)."""
        out: list[FileIdentity] = []
        for doc in (pair.source, pair.translation):
            match file_in_tree(str(doc.main), self._root(), self._state()):
                case ManuscriptFile() as file:
                    identity = file.identity()
                    if identity is not None:
                        out.append(identity)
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
