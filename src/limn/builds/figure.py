"""The import build of a figure document: its element map and the PDF the map names become a page directory.

A figure repository renders a PDF and writes an element map (limn.builds.figure_map). Limn runs none of its code unless
the instance owner gave the document a build command (--doc-build, docs/adr/0059-figure-document-builds.md): then a
rebuild runs that one executable first (command_build) and imports what it leaves by the same rules. The watch
looks at the two files - the map's bytes and the PDF's stat - and imports them only when the map describes exactly that
PDF (pdf_sha256). The pages are then rendered from the bytes that were checked, through the same tracked build a
view-only PDF uses (run_tracked), and the map is published next to the PDF copy in the new page directory, so a drag on
an older build is traced with that build's map (limn.builds.published_maps.load_build_map). Files that do not agree yet are
left alone - no build, no failure - and looked at again when either changes. The watch and its signature file are the
view-only PDF's (docs/handbook/build-sync.md §보기 전용 PDF 문서).

The decisions (import_due, accept_pdf, figure_src_hash) take values. The readers, the log line and the render at the
edge take the document and the build settings as arguments and read no server global (coding rules R1, R5).
"""

import contextlib
import dataclasses
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeAlias

from limn.builds import (
    build_history_store,
    built_source,
    document_store,
    file_identity_queries,
    page_folder_store,
    page_publication_service,
    published_maps,
    source_mtime_store,
    source_parse,
    warm,
)
from limn.builds.document_store import BuildConfig, BuildDoc
from limn.builds.figure_map import DETAIL_TEXT_MAX, MAP_MAX_BYTES, FigureMap, MapRejected, parse_map
from limn.builds.values import BuildAborted, BuildFailed, BuildOk, BuildUnchanged, OutputFailureKind, PagesNotRendered
from limn.platform.files import atomic_write, executable_in_tree, read_below, tree_part
from limn.platform.git import git_env
from limn.platform.process import run_logged

SIG_FILE = "pdf_sig.txt"  # the watch's signature file, shared with view-only PDFs (pdf_document_service.render_pdf_doc)
# The second line of a figure document's SIG_FILE when the settled signature is a rejection (reject_pair_on_disk): the
# files a failed, cut-short or superseded build command left. Any later settle replaces the file and drops it.
REJECTED_MARK = "rejected"
STAGE_DIR = "figure-import"  # private staging folder in the document's state folder; never a page directory name
NO_FILE = "-"  # the PDF half of a signature when there is no PDF to look at
MAP_DIGEST_HEX = 32  # hex digits of the map's SHA-256 kept in its signature, as long as every build fingerprint
# The most a figure's PDF is ever read into memory, capped like its map (limn.builds.figure_map.MAP_MAX_BYTES): the map names
# the file, so any non-dot file in the folder could otherwise be read whole before its hash is even checked. Read at
# most PDF_MAX_BYTES + 1 bytes (read_figure_import); a PDF over the cap is deferred pdf_too_large, never hashed.
PDF_MAX_BYTES = 64 * 1024 * 1024

# The build state's phase while a figure document's build command runs (GET /api/build `phase`); the import after it is
# the render's phase, as for every page render.
COMMAND_PHASE = "figure_build"
# What a build command's output keeps in the build history: its last lines, cut like latexmk's (latex_build._compile).
OUTPUT_TAIL_LINES = 40
OUTPUT_TAIL_CHARS = 4000
# The last finished run of the document's build command: the commit the manuscript had checked out when it started,
# then on the next line the command path it ran (as configured), written when the run was over, whatever came of it
# (docs/adr/0059-figure-document-builds.md D4). The command is due again only once HEAD is another commit or the
# configured command another path (command_due). Kept apart from head.txt, which names the commit of the pages on
# screen and does not move when the command fails, so a command that failed for a commit is not run again every round.
COMMAND_HEAD_FILE = "command_head.txt"
# There while the document's build command runs: written, holding the commit it runs for, just before the command starts
# and removed once the run is over, right after COMMAND_HEAD_FILE is written. Found at startup, it is a run the server
# stopped in the middle of: what that run left is rejected and the command is due (command_run_unfinished).
COMMAND_RUNNING_FILE = "command_running.txt"

DeferReason: TypeAlias = Literal[
    "map_missing", "map_rejected", "pdf_outside", "pdf_missing", "pdf_too_large", "pdf_mismatch"
]
LocalPublication: TypeAlias = Literal["current", "pending", "unknown"]


@dataclass(frozen=True)
class FileRead:
    """One read of a file: its bytes and its stat signature "<mtime_ns>:<size>:<inode>"
    (file_identity_queries.stat_signature) taken from the same open descriptor, so both describe the same version even
    while a producer replaces the file. The signature of a map as read is map_signature, which adds the digest of these
    bytes."""

    raw: bytes
    signature: str


@dataclass(frozen=True)
class FigureImport:
    """A figure document's map and PDF read together and verified: the map's bytes and parse, the PDF's bytes (their
    SHA-256 is the map's pdf_sha256), and the watch signature of the two files as read. For a pair the watch read
    (pending_import), settled_at_read is what was settled when it was read (settled_record), which the import compares
    again under the build lock (still_pending); None for a pair read any other way."""

    map_raw: bytes
    figure_map: FigureMap
    pdf_raw: bytes
    signature: str
    settled_at_read: str | None = None


@dataclass(frozen=True)
class ImportDeferred:
    """Why a figure document's files are not imported now, a detail for the log (one line: text the map provides is
    quoted and cut, by _map_text or by limn.builds.figure_map for a rejection), and the watch signature of what was seen, built
    by watch_signature's own rule (_pair_signature) - None when the map could not be read. The watch
    settles that signature, so the next tick computes the same value and only a change is looked at."""

    reason: DeferReason
    detail: str
    signature: str | None


@dataclass
class MapLooks:
    """What the watch last learned from each figure document's map: the map's signature (map_signature: its stat and the
    digest of its bytes) and the PDF its parse names (FigureMap.pdf; None when the map is rejected), kept per map path.
    Only that name is kept, not the parse: a map may be up to MAP_MAX_BYTES and a parse holds a few times its bytes, so
    a parse kept per document would add up across documents, while the watch needs nothing else from it. The parse is
    a function of the map's bytes alone (limn.builds.figure_map.parse_map judges no path against a folder), so two
    documents registering one map share one entry, and the memo can never hold a verdict the filesystem has since
    changed.

    Both readers keep it current: watch_signature when a tick finds the map's signature changed, and read_figure_import
    with the parse it has just checked. A deferral's settled signature is built from that same parse by the watch's own
    rule (_pair_signature), so the next tick computes exactly the settled value (pending_import). Only the map's verdict
    is memoised - the PDF it names is resolved fresh (published_maps.figure_pdf_named) on every tick, per document, even when the
    map is unchanged, because it can name a symlink inside the folder: the same map can be made to point at a different
    target, or start pointing at one that did not exist before, without the map's own bytes (and so its signature) ever
    changing. Caching the once-resolved path would miss both. One per run (limn.builds.service.BuildRequests): a tick
    reads the map (at most MAP_MAX_BYTES + 1 bytes) to sign it and parses it again only when its signature changed.
    Startup and the watch thread never look at one document at the same time, and the watch skips a document while it
    builds; a lost update would only cost one extra read."""

    seen: dict[Path, tuple[str, str | None]] = field(default_factory=dict)

    @staticmethod
    def key(D: BuildDoc) -> Path:
        """D's entry: its map's path, the one thing a parse depends on (through the bytes it holds)."""
        return D.main

    def recall(self, D: BuildDoc, signature: str) -> tuple[str | None] | None:
        """The PDF name D's map at this signature was remembered to give, as a 1-tuple; None when D's map at that
        signature was never parsed (the tuple tells a remembered rejection, (None,), from nothing known)."""
        known = self.seen.get(self.key(D))
        return (known[1],) if known is not None and known[0] == signature else None

    def remember(self, D: BuildDoc, signature: str, pdf: str | None) -> None:
        """Keep pdf, the name D's map at signature gives its PDF (FigureMap.pdf; None: the map was rejected)."""
        self.seen[self.key(D)] = (signature, pdf)


def _map_text(text: str) -> str:
    """Text a map provides (the PDF it names), as a deferral's detail puts it into a log line and a build's failure
    detail: its first DETAIL_TEXT_MAX characters as a Python literal (repr), so a newline or another control character
    cannot start a forged line and a long value cannot flood the log (limn.builds.figure_map quotes the map's text in a
    rejection's detail the same way)."""
    return repr(text[:DETAIL_TEXT_MAX])


def _file_signature(path: Path | None) -> str:
    """The stat signature (file_identity_queries.stat_signature) of the regular file at path, not following a symlink in
    its last part; NO_FILE when there is no path or no such regular file."""
    if path is None:
        return NO_FILE
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return NO_FILE
    return file_identity_queries.stat_signature(st) if stat.S_ISREG(st.st_mode) else NO_FILE


def _read_file(path: Path, limit: int | None) -> FileRead | None:
    """One read of the regular file at path, not following a symlink in its last part: all its bytes, or at most
    limit + 1 when limit is given (the caller refuses an oversized file without holding it), and the signature from the
    same descriptor. None when it is missing, a symlink, not a regular file, or unreadable. Opened non-blocking, so a
    FIFO in its place cannot stall the watch."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as fh:
            raw = fh.read() if limit is None else fh.read(limit + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return FileRead(raw, file_identity_queries.stat_signature(st))


def _parsed_map(raw: bytes) -> FigureMap | None:
    """The map bytes raw hold (limn.builds.figure_map.parse_map): the map when it is one, else None when it is rejected.
    Does not resolve the PDF the map names - watch_signature does that itself, every time, since the target can change
    (a repointed symlink) without these bytes changing."""
    parsed = parse_map(raw)
    return parsed if isinstance(parsed, FigureMap) else None


def map_signature(map_read: FileRead) -> str:
    """The signature of a map as read: its stat signature (map_read.signature), a colon, then the first MAP_DIGEST_HEX
    hex digits of the SHA-256 of the bytes read. The map is read on every tick (it is capped at MAP_MAX_BYTES), so the
    digest tells apart two versions the stat cannot: an overwrite in place that keeps mtime_ns, size and inode - the
    producer fixing pdf_sha256 right after it wrote the map, say. Pure."""
    return "%s:%s" % (map_read.signature, hashlib.sha256(map_read.raw).hexdigest()[:MAP_DIGEST_HEX])


def _pair_signature(map_sig: str, pdf: Path | None) -> str:
    """The watch signature of a figure document from its map's signature (map_signature) and the path of the PDF that
    map resolves to (published_maps.figure_pdf; None when the map is rejected or names a PDF outside the folder): the map's
    signature, a bar, then the PDF's (_file_signature: NO_FILE when there is no path, or no regular file there). The one
    rule watch_signature and every deferral of read_figure_import follow, so what a deferral settles is what the next
    tick computes."""
    return map_sig + "|" + _file_signature(pdf)


def watch_signature(D: BuildDoc, looks: MapLooks) -> str | None:
    """ "<map mtime_ns>:<size>:<inode>:<digest>|<pdf mtime_ns>:<size>:<inode>" of figure document D now
    (_pair_signature), or None when its map is missing (or not a regular file, or unreadable). The PDF half is NO_FILE
    when the map is rejected, names a PDF outside D's folder, or that PDF is missing or not a regular file.

    The map is read on every call - at most MAP_MAX_BYTES + 1 bytes - and parsed again only when its signature differs
    from the one looks remembers for D. The PDF is only stat'ed: its path is resolved from the (possibly memoised)
    name the map gives on every call (published_maps.figure_pdf_named) rather than memoised itself - the map may name a symlink inside the
    folder, and it can be repointed, or start existing, without the map's own signature moving; only a fresh resolve
    sees that. An atomic replacement of either file in the previous version's timestamp tick with the same size moves
    the signature (the inode, and for the map the digest too); an overwrite in place of the PDF in such a tick does
    not."""
    got = _read_file(D.main, MAP_MAX_BYTES)
    if got is None:
        return None
    map_sig = map_signature(got)
    known = looks.recall(D, map_sig)
    if known is not None:
        (named,) = known
    else:
        fm = _parsed_map(got.raw)
        named = fm.pdf if fm is not None else None
        looks.remember(D, map_sig, named)
    return _pair_signature(map_sig, published_maps.figure_pdf_named(D, named) if named is not None else None)


def import_due(now: str | None, settled: str | None, missing_pages: bool, rejected: bool = False) -> bool:
    """Whether figure files must be read and checked: never without a map (now is None); when their signature differs
    from the one last settled; and when nothing changed but the document has no page images at startup
    (missing_pages) - unless that settled signature is a rejection (rejected): what a failed or cut-short run left is
    never imported, even into an empty document, until a file changes."""
    return now is not None and (now != settled or (missing_pages and not rejected))


def accept_pdf(map_read: FileRead, figure_map: FigureMap, pdf_read: FileRead) -> FigureImport | ImportDeferred:
    """The pair as read: a FigureImport when the SHA-256 of the PDF bytes is figure_map.pdf_sha256, else pdf_mismatch -
    the producer has written one file and not yet the other. Either way the signature is the map's (map_signature) and
    the PDF's, as watch_signature builds it."""
    signature = map_signature(map_read) + "|" + pdf_read.signature
    if hashlib.sha256(pdf_read.raw).hexdigest() != figure_map.pdf_sha256:
        return ImportDeferred("pdf_mismatch", _map_text(figure_map.pdf), signature)
    return FigureImport(map_read.raw, figure_map, pdf_read.raw, signature)


def read_figure_import(D: BuildDoc, looks: MapLooks | None = None) -> FigureImport | ImportDeferred:
    """Read figure document D's map and the PDF it names once each, and check them in this order: the map is a
    readable regular file (map_missing); it parses (map_rejected: the parser's reason and detail - a map's shape,
    never where a script it names leads); it names a PDF inside D.src (pdf_outside); that PDF is a readable regular
    file (pdf_missing); it is at most PDF_MAX_BYTES (pdf_too_large - the map chooses the file, so it is never read
    whole before this check: at most PDF_MAX_BYTES + 1 bytes are read); its SHA-256 is the map's pdf_sha256
    (pdf_mismatch, accept_pdf).

    Every deferral but map_missing carries the signature watch_signature's rule (_pair_signature) gives for what was
    read: the map's signature (map_signature) from its read, then NO_FILE for a rejected map or a PDF outside; for a
    PDF that could not be read, its stat taken just before the attempt (a PDF that can be stat'ed but not opened keeps
    a real signature); for a PDF that was read, the signature of that read - so pdf_too_large settles its real size and
    an unchanged oversized file is not re-read. When looks is given, the map's signature and the PDF name this parse gives
    (None when rejected) are remembered there for D, so the next tick judges the map exactly as this read did."""
    got = _read_file(D.main, MAP_MAX_BYTES)
    if got is None:
        return ImportDeferred("map_missing", str(D.main), None)
    parsed = parse_map(got.raw)
    map_sig = map_signature(got)
    if looks is not None:
        looks.remember(D, map_sig, parsed.pdf if isinstance(parsed, FigureMap) else None)
    if isinstance(parsed, MapRejected):
        detail = "%s: %s" % (parsed.reason, parsed.detail)
        return ImportDeferred("map_rejected", detail, _pair_signature(map_sig, None))
    pdf = published_maps.figure_pdf(D, parsed)
    if pdf is None:
        return ImportDeferred("pdf_outside", _map_text(parsed.pdf), _pair_signature(map_sig, None))
    seen = _pair_signature(map_sig, pdf)  # stat before the open, so a change after it is looked at again
    pdf_read = _read_file(pdf, PDF_MAX_BYTES)
    if pdf_read is None:
        return ImportDeferred("pdf_missing", _map_text(parsed.pdf), seen)
    if len(pdf_read.raw) > PDF_MAX_BYTES:
        return ImportDeferred(
            "pdf_too_large",
            "%d bytes > %d" % (len(pdf_read.raw), PDF_MAX_BYTES),
            map_sig + "|" + pdf_read.signature,
        )
    return accept_pdf(got, parsed, pdf_read)


def settled_record(D: BuildDoc) -> str | None:
    """What the watch last settled for D as written (SIG_FILE in D's state folder): the signature, then REJECTED_MARK on
    a second line when it is a rejection. None when the record is absent or unreadable. The import compares it whole
    (still_pending)."""
    try:
        return (D.dir / SIG_FILE).read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError):
        return None


# A signature as _pair_signature writes it: the map's stat signature (file_identity_queries.stat_signature) and digest,
# a bar, then the PDF's stat signature or NO_FILE.
_STAT_SIGNATURE = r"-?[0-9]+:[0-9]+:[0-9]+"
_SIGNATURE_SHAPE = re.compile(
    "%s:[0-9a-f]{%d}\\|(?:%s|%s)" % (_STAT_SIGNATURE, MAP_DIGEST_HEX, _STAT_SIGNATURE, re.escape(NO_FILE))
)


def unreadable_record_signature(D: BuildDoc) -> str | None:
    """For a settled record (SIG_FILE) that is there but cannot be decoded, the signature on its first line when that
    line is intact and has a signature's shape (_pair_signature), else ""; None when the record is absent, unreadable as
    a file, or decodes. Whether the record was a rejection is lost either way (pending_import)."""
    try:
        raw = (D.dir / SIG_FILE).read_bytes()
    except OSError:
        return None
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        first = raw.partition(b"\n")[0].decode("utf-8", errors="replace").strip()
        return first if _SIGNATURE_SHAPE.fullmatch(first) else ""
    return None


def settled_signature(D: BuildDoc) -> str | None:
    """The signature the watch last settled for D (the first line of settled_record), or None before any."""
    record = settled_record(D)
    return None if record is None else record.partition("\n")[0].strip() or None


def settled_rejected(D: BuildDoc) -> bool:
    """Whether the signature settled for D is a rejection (reject_pair_on_disk): the files a failed, cut-short or
    superseded build command left, which are not imported even at startup without page images (import_due)."""
    record = settled_record(D)
    return record is not None and record.partition("\n")[2].strip() == REJECTED_MARK


def settle(D: BuildDoc, signature: str, rejected: bool = False) -> None:
    """Record signature as settled for D - after a render, a failed render or a deferral, or as a rejection
    (rejected) - so the watch looks again only when a file changes. A failed write is ignored: the next tick then
    looks again."""
    with contextlib.suppress(OSError):
        D.dir.mkdir(parents=True, exist_ok=True)
        atomic_write(D.dir / SIG_FILE, "%s\n%s" % (signature, REJECTED_MARK) if rejected else signature)


def forget_import(D: BuildDoc) -> None:
    """Make D's files, with D's build lock held, count as never looked at: the next look imports the pair and draws it
    although no file changed (import_due), and so does a build command that leaves the same pair (_import_built). A
    rejection is kept: what a failed run left is not to be imported."""
    if not settled_rejected(D):
        with contextlib.suppress(OSError):
            (D.dir / SIG_FILE).unlink(missing_ok=True)


def reject_pair_on_disk(D: BuildDoc, looks: MapLooks) -> None:
    """Settle the signature of the files of figure document D as they are now (watch_signature) as a rejection, after
    its build command ran and failed or ran out of time, was cut short by the server stopping, or was overtaken by a
    pull (docs/adr/0059-figure-document-builds.md D6): whatever that run left - a map and a PDF that agree, say,
    written before a later step failed - is never imported by the watch or at startup, not even into a document with
    no page images; they look again only once either file changes (a later run, an export by hand). Nothing is settled
    when there is no map."""
    signature = watch_signature(D, looks)
    if signature is not None:
        settle(D, signature, rejected=True)


def still_pending(D: BuildDoc, ready: FigureImport, looks: MapLooks) -> bool:
    """Whether the pair the watch verified (ready, from pending_import) is still the one to import, asked once D's build
    lock is held again: its files still have the signature they were read with (watch_signature), and what is settled -
    the signature and whether it is a rejection - is still what was read with them (FigureImport.settled_at_read). The
    watch lets go of the lock between the read and the import, so a build can run in between; whatever it settled - an
    import that brought the pair in, a build command that failed and rejected what it left (reject_pair_on_disk) - drops
    the import."""
    return watch_signature(D, looks) == ready.signature and settled_record(D) == ready.settled_at_read


def command_record(D: BuildDoc) -> tuple[str, str | None] | None:
    """The last finished run of figure document D's build command as recorded (COMMAND_HEAD_FILE): the short commit it
    ran for - checked out when it started; '-' outside git - and the command path it ran, as configured (None in a
    record written before the path was kept). None when the record is absent or unreadable."""
    try:
        text = (D.dir / COMMAND_HEAD_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    head, newline, path = text.partition("\n")
    head = head.strip()
    if not head:
        return None
    return head, path if newline else None


def command_head(D: BuildDoc) -> str | None:
    """The short commit figure document D's build command last ran for (command_record), or None before any run
    finished."""
    record = command_record(D)
    return None if record is None else record[0]


def start_command_run(D: BuildDoc, head: str) -> None:
    """Mark a run of D's build command for head as begun (COMMAND_RUNNING_FILE), just before the command starts. A
    failed write is ignored: a run cut short is then not told from a finished one."""
    with contextlib.suppress(OSError):
        D.dir.mkdir(parents=True, exist_ok=True)
        atomic_write(D.dir / COMMAND_RUNNING_FILE, head)


def finish_command_run(D: BuildDoc, head: str, command: Path) -> None:
    """Record that a run of D's build command for head, as the path command, is over (COMMAND_HEAD_FILE), whatever came
    of it, and only then drop the mark that it was running (COMMAND_RUNNING_FILE): a stop between the two leaves the
    run counted as cut short, never the other way round. A failed write is ignored: the command is then due again at
    the next round, as before its first run."""
    with contextlib.suppress(OSError):
        D.dir.mkdir(parents=True, exist_ok=True)
        atomic_write(D.dir / COMMAND_HEAD_FILE, "%s\n%s" % (head, command.as_posix()))
    with contextlib.suppress(OSError):
        (D.dir / COMMAND_RUNNING_FILE).unlink(missing_ok=True)


def command_run_unfinished(D: BuildDoc) -> bool:
    """Whether a run of D's build command began and is not over (COMMAND_RUNNING_FILE): one in progress - it holds D's
    build lock - or, when nothing holds the lock, one cut short by the server stopping."""
    return os.path.lexists(D.dir / COMMAND_RUNNING_FILE)


def reject_interrupted_run(D: BuildDoc, looks: MapLooks, rerun: bool) -> bool:
    """At startup, with D's build lock held, for every figure document whether or not it has a build command now: when
    a run of a build command was cut short (command_run_unfinished), the files it may have half written are rejected
    like a failed run's (reject_pair_on_disk) - the startup import and the watch never take them, until a file changes.
    With a command configured (rerun) the mark stays, so the command stays due until a run of it finishes
    (command_due); without one (the command was cleared meanwhile) nothing will run it again, so the mark goes and a
    later export by hand is imported as usual. True when there was such a run."""
    if not command_run_unfinished(D):
        return False
    reject_pair_on_disk(D, looks)
    if not rerun:
        with contextlib.suppress(OSError):
            (D.dir / COMMAND_RUNNING_FILE).unlink(missing_ok=True)
    return True


def command_due(D: BuildDoc, checked_out: str, command: Path) -> bool:
    """Whether figure document D's build command is due (docs/adr/0059-figure-document-builds.md D4): no run of it has
    finished, or the last one ran for another commit than checked_out (the short commit checked out now) or another
    command path than command (the one configured now; a record that predates the path makes it due once), or a run
    began and is not over (command_run_unfinished: cut short by the server stopping; one in progress holds D's build
    lock, which turns a second start away). A run that failed counts as a run: it is not due again until HEAD or the
    command moves."""
    if command_run_unfinished(D):
        return True
    return command_record(D) != (checked_out, command.as_posix())


def files_changed(D: BuildDoc, looks: MapLooks, dpi: int, *, first: bool) -> bool:
    """Whether figure document D's files are to be read and checked now (import_due): its map is there and their
    signature (watch_signature) differs from the one settled, or, at startup (first), D has no page images at dpi and
    the settled signature is not a rejection. It only reads, so the watch asks it without the build lock and takes the
    lock for pending_import only when it is True."""
    missing_pages = first and not page_folder_store.has_images_at(document_store.cur_pages(D), dpi)
    return import_due(watch_signature(D, looks), settled_signature(D), missing_pages, settled_rejected(D))


def pending_import(D: BuildDoc, looks: MapLooks, dpi: int, *, first: bool) -> FigureImport | None:
    """The verified pair figure document D should import now, or None. first is startup: D is then also imported when
    its files did not change but it has no page images at dpi. None when the map is missing, when nothing changed since
    the settled signature, or when the files do not agree - then the deferral's signature is settled and one line
    naming the reason goes to stderr, so no build and no failure is recorded and the next change is looked at. None
    also when the settled record cannot be decoded and its first line does not show that the files changed since:
    whether they are a failed run's is then unknown, so they are rejected like one (reject_pair_on_disk) until a file
    changes. The read refreshes looks with the name the parse it checked gives, and the deferral's signature follows watch_signature's rule
    (read_figure_import), so right after a deferral watch_signature(D, looks) is the settled signature: the next tick
    reads the map to sign it, but parses nothing, opens no PDF and logs nothing until one of the two files changes.

    The caller holds D's build lock (limn.builds.service.BuildRequests.watch_read), as every writer of the settled
    signature does - an import, a deferral, a failed build command's rejection (reject_pair_on_disk) - so a deferral
    settled here never overwrites what a build settled while the files were read (docs/adr/
    0059-figure-document-builds.md D6). The pair returned carries the settled signature it was read against
    (FigureImport.settled_at_read)."""
    if not files_changed(D, looks, dpi, first=first):
        return None
    lost = unreadable_record_signature(D)
    if lost is not None and lost in ("", watch_signature(D, looks)):
        # The record that said whether these files are a failed run's is lost, and nothing shows they changed since it
        # was written. Importing them could publish that run's output; reject them instead, as a failed run's
        # (reject_pair_on_disk), until a file changes. Files whose signature moved past an intact first line are new.
        reject_pair_on_disk(D, looks)
        print(
            "figure %s: not imported (settled record unreadable) - waiting for the next change" % D.main,
            file=sys.stderr,
        )
        return None
    settled = settled_record(D)
    found = read_figure_import(D, looks)
    if isinstance(found, FigureImport):
        return dataclasses.replace(found, settled_at_read=settled)
    if found.signature is not None:
        settle(D, found.signature)
        print(
            "figure %s: not imported (%s: %s) - waiting for the next change" % (D.main, found.reason, found.detail),
            file=sys.stderr,
        )
    return None


def figure_src_hash(pdf_raw: bytes, map_raw: bytes) -> str:
    """The content fingerprint of an imported pair, also the entire src_hash of a legacy figure build.

    Hash each file separately so the boundary between the PDF and the map is significant."""
    pair = hashlib.sha256(pdf_raw).digest() + hashlib.sha256(map_raw).digest()
    return hashlib.sha256(pair).hexdigest()[:32]


def registered_figure_hash(D: BuildDoc, pair_hash: str) -> str:
    """Bind a pair's content fingerprint to the registered script root and map path, without storing either path."""
    registration = b"\0figure\0" + os.fsencode(D.src) + b"\0" + os.fsencode(D.main) + b"\0"
    return hashlib.sha256(registration + pair_hash.encode("ascii")).hexdigest()[:32]


def matches_registration(D: BuildDoc, pages: Path) -> bool:
    """Check the published pair against its own history entry, independent of later failures and watch signatures.

    A path-bound match proves this registration's last good import even during a partial export. A legacy hash
    proves only the contents, so both live files must still form that exact pair. Never settle the live files here.
    """
    published_map = read_below(pages, published_maps.FIGMAP_NAME, MAP_MAX_BYTES)
    if published_map is None:
        return False
    published_pdf = read_below(pages, D.pdf_name, PDF_MAX_BYTES)
    if published_pdf is None:
        return False
    pair_hash = figure_src_hash(published_pdf, published_map)
    history = build_history_store.load_builds(D)
    if source_parse.publication_matches(history, pages.name, registered_figure_hash(D, pair_hash)):
        return True
    if not source_parse.publication_matches(history, pages.name, pair_hash):
        return False
    match read_figure_import(D):
        case FigureImport() as pair:
            return pair.map_raw == published_map and pair.pdf_raw == published_pdf
        case ImportDeferred():
            return False


def local_publication(D: BuildDoc, looks: MapLooks, deadline: float) -> LocalPublication:
    """Compare the local pair to both copies on screen under D's build lock, without settling or importing anything.

    A settled signature can belong to a deferral or failure, and the PDF's stat can survive an overwrite. Recheck
    the producer's digest and compare the actual bytes in the current page directory. A missing published copy
    means the pair is pending. A failed build, unreadable file or expired deadline leaves publication unknown.
    """
    match read_figure_import(D, looks):
        case ImportDeferred(reason="pdf_mismatch"):
            return "pending"
        case ImportDeferred():
            return "unknown"
        case FigureImport() as pair:
            if document_store.last_build_failed(D) or settled_rejected(D):
                return "unknown"
            pages = document_store.cur_pages(D)
            if not page_folder_store.count_folder_pages(pages):
                return "pending"
            for name, expected in ((published_maps.FIGMAP_NAME, pair.map_raw), (D.pdf_name, pair.pdf_raw)):
                if time.monotonic() >= deadline:
                    return "unknown"
                path = pages / name
                copy = _read_file(path, len(expected))
                if copy is None:
                    try:
                        path.lstat()
                    except FileNotFoundError:
                        return "pending"
                    except OSError:
                        return "unknown"
                    return "unknown"
                if copy.raw != expected:
                    return "pending"
            # The build lock protects publication, but an external producer can still replace either input.
            if time.monotonic() >= deadline:
                return "unknown"
            return "current" if watch_signature(D, looks) == pair.signature else "unknown"


def map_scripts(D: BuildDoc, state: Path, figure_map: FigureMap) -> list[str]:
    """The drawing scripts figure_map names as an element's src.file, as 'src/a.py' below figure document D's folder
    with symlinks resolved - the name a pick knows the script by (built_source.source_key) - each once, in map order.
    Only a script a pick would read lines from is named: one inside D.src once links are resolved, under no dot-named
    part and not in the state folder `state` (limn.platform.files.tree_part, the rule of
    limn.pins.location.figure.read_source). impl.file is data nothing opens, so it is never named. Reads file metadata
    only."""
    spelled: dict[str, None] = {}  # each path once as the map spells it: a map names one script for many elements
    for page in figure_map.pages:
        for el in page.elements:
            if el.src is not None:
                spelled.setdefault(el.src.file, None)
    named: dict[str, None] = {}
    for file in spelled:
        rel = tree_part(D.src / file, D.src, state)
        if rel is not None and rel.parts:
            named.setdefault(rel.as_posix(), None)
    return list(named)


def source_record(D: BuildDoc, state: Path, figure_map: FigureMap) -> str | None:
    """The text of the source record of an import of figure_map (limn.builds.built_source): the lines, read now, of
    the scripts the map names (map_scripts), each opened below D's folder through descriptors that follow no link and
    kept within the record's size limits. A map numbers the lines of the script as it was rendered; these are the
    lines of the script as it is when the pair is imported, which is that script unless it was edited between the
    render and the import. None when D's folder cannot be resolved: the build then has no record."""
    try:
        root = D.src.resolve()
    except (OSError, RuntimeError):
        return None
    return built_source.encode(built_source.collect(root, (), map_scripts(D, state, figure_map)))


def superseded_run(D: BuildDoc, head: str) -> str | None:
    """None while D's manuscript still has head checked out, the commit a build command's run started from; otherwise
    the detail of a run a pull overtook (a LaTeX rebuild's pull does not wait for a figure's build lock): its output
    came from head's inputs while the scripts a pin reads lines from are another commit's, so it is not published and
    the command stays due for the commit checked out now (docs/adr/0059-figure-document-builds.md D4)."""
    now = page_publication_service.checked_out_head(D)
    if now == head:
        return None
    detail = "superseded: the checkout moved from %s to %s during the run; the command runs again for %s"
    return detail % (head, now, now)


def render_figure_doc(
    D: BuildDoc, cfg: BuildConfig, ready: FigureImport, head: str | None = None
) -> BuildOk | BuildFailed:
    """The 'build' of figure document D from a verified pair, the figure counterpart of
    pdf_document_service.render_pdf_doc. The PDF and map bytes are staged in D's state folder (STAGE_DIR), the pages are
    rendered from the staged PDF at cfg.dpi (page_publication_service.render_pages), and the new page directory holds
    the PDF copy (D.pdf_name), the map copy (limn.builds.published_maps.FIGMAP_NAME) and the source record
    (limn.builds.built_source.SOURCE_NAME: the lines of the scripts the map names, source_record); then pages.cur moves
    to it (page_publication_service.commit_pages). The signature is settled after the commit, or after a failed render,
    so a pair that cannot be rendered is retried only when a file changes. src_hash binds the pair to this registration.
    head is the commit head.txt names (a build command's start, _import_built); None reads the commit checked out now.
    With head given, the checkout is looked at again once the source record is read: when it is no longer head
    (superseded_run), nothing is rendered, the pair is settled as a rejection and the answer is BuildFailed
    figure_build, so a pin's lines never come from another commit than the pages. A staging failure is BuildFailed
    pdf_copy; the staging folder never survives."""
    t0 = time.time()
    src_hash = registered_figure_hash(D, figure_src_hash(ready.pdf_raw, ready.map_raw))
    stage = D.dir / STAGE_DIR
    shutil.rmtree(stage, ignore_errors=True)
    newdir: Path | PagesNotRendered | None = None
    moved: str | None = None
    try:
        stage.mkdir(parents=True)
        (stage / D.pdf_name).write_bytes(ready.pdf_raw)
        (stage / published_maps.FIGMAP_NAME).write_bytes(ready.map_raw)
        companions = [stage / published_maps.FIGMAP_NAME]
        record = source_record(D, cfg.state, ready.figure_map)
        if record is not None:
            (stage / built_source.SOURCE_NAME).write_text(record, encoding="utf-8")
            companions.append(stage / built_source.SOURCE_NAME)
        moved = None if head is None else superseded_run(D, head)
        if moved is None:
            newdir = page_publication_service.render_pages(
                D, stage / D.pdf_name, companions, cfg.dpi, remember_geometry=cfg.remember_geometry
            )
    except OSError as e:
        newdir = PagesNotRendered("pdf_copy", str(e))
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    if newdir is None:
        settle(D, ready.signature, rejected=True)
        return BuildFailed("figure_build", moved or "", None, [], round(time.time() - t0, 1), None, None, src_hash)
    if isinstance(newdir, PagesNotRendered):
        settle(D, ready.signature)
        return BuildFailed(newdir.kind, newdir.detail, None, [], round(time.time() - t0, 1), None, None, src_hash)
    published = page_publication_service.commit_pages(D, newdir, head=head)
    settle(D, ready.signature)
    pages = len(list(newdir.glob("page-*.png")))
    return BuildOk("", round(time.time() - t0, 1), None, None, src_hash, published, newdir.name, pages)


def import_now(D: BuildDoc, cfg: BuildConfig, ready: FigureImport | None) -> BuildOk | BuildFailed | BuildAborted:
    """The tracked build step of figure document D (features.builds.service.BuildRequests.build_step): render ready,
    the pair the watch or startup verified, or - when none was given - read and check D's files now and render them.
    Files that do not agree end as BuildAborted figure_unready naming the reason; nothing is settled, so the watch
    still looks at them."""
    found = ready if ready is not None else read_figure_import(D)
    if isinstance(found, ImportDeferred):
        return BuildAborted("figure_unready", "%s: %s" % (found.reason, found.detail))
    return render_figure_doc(D, cfg, found)


def output_tail(out: str) -> str:
    """The last OUTPUT_TAIL_LINES lines of a command's output, at most OUTPUT_TAIL_CHARS characters of them - what the
    build history keeps of it (latexmk's tail is cut the same way). Pure."""
    return "\n".join(out.splitlines()[-OUTPUT_TAIL_LINES:])[-OUTPUT_TAIL_CHARS:]


def _kept_build(D: BuildDoc, dpi: int, pair_hash: str) -> tuple[str, int, str] | None:
    """Keep a successful on-screen build of images at dpi for an identical verified pair, returning its name, count and
    saved hash.

    Startup already withheld other registrations. A legacy fingerprint still identifies the pair for an unchanged
    command run, so retaining it avoids a needless reimport and a change of the pins' estimation basis."""
    cur = document_store.cur_pages(D)
    if not page_folder_store.has_images_at(cur, dpi):
        return None
    history = build_history_store.load_builds(D)
    for fingerprint in (registered_figure_hash(D, pair_hash), pair_hash):
        if warm.keeps_pages(history, cur.name, fingerprint):
            return cur.name, len(page_folder_store.page_list(cur, dpi)), fingerprint
    return None


def _import_built(
    D: BuildDoc, cfg: BuildConfig, ready: FigureImport, tail: str, t0: float, force: bool, head: str
) -> BuildOk | BuildUnchanged | BuildFailed:
    """The import after a build command that succeeded, published as the commit head the run started from: when the
    pair it left is the one on screen (_kept_build), the rebuild is not forced and the pages are not to be drawn again
    (forget_import: nothing is settled), an unchanged rebuild - the signature
    is settled and head.txt names head, nothing is rendered and nothing counted; otherwise the import of the pair
    (render_figure_doc), whose log becomes the command's tail and whose time the command's and the import's together.
    command_build has checked that the checkout is still head, and render_figure_doc checks again once it has read the
    scripts' lines: a run a LaTeX rebuild's pull overtook is never published (superseded_run)."""
    redraw = force or settled_record(D) is None
    kept = None if redraw else _kept_build(D, cfg.dpi, figure_src_hash(ready.pdf_raw, ready.map_raw))
    if kept is not None:
        settle(D, ready.signature)
        name, pages, src_hash = kept
        kept_head = page_publication_service.keep_head(D, head)
        mtime = source_mtime_store.src_mtime(D, cfg.state, force=True)
        return BuildUnchanged(round(time.time() - t0, 1), None, mtime, src_hash, kept_head, name, pages)
    result = render_figure_doc(D, cfg, ready, head)
    elapsed = round(time.time() - t0, 1)
    match result:
        case BuildOk():
            return dataclasses.replace(result, log=tail, elapsed_s=elapsed)
        case BuildFailed():
            return dataclasses.replace(result, output=tail, elapsed_s=elapsed)


def command_build(
    D: BuildDoc,
    cfg: BuildConfig,
    command: Path,
    manuscript: Path,
    looks: MapLooks | None = None,
    force: bool = False,
) -> BuildOk | BuildUnchanged | BuildFailed:
    """The tracked build step of figure document D whose instance owner set a build command (limn.builds.service.
    BuildRequests.build_step; docs/adr/0059-figure-document-builds.md): run the command, then import what it left.

    command is the path relative to the manuscript tree `manuscript` it was configured as; it is checked again here
    (limn.platform.files.executable_in_tree: inside the tree once links are resolved, not under a dot-named part or in
    the state folder, an executable regular file) and run as the one argument [its resolved path] - no shell, no
    arguments - in D's folder (D.src), with standard input closed, the server's environment without its GIT_*
    variables (limn.platform.git.git_env, as every git call gets it; PATH and HOME stay), for at most cfg.timeout
    seconds, after which its whole process group is killed (run_logged). It runs in the checkout the server
    serves, under D's build lock, which its caller holds.

    The commit checked out when the run starts, with the command path, is recorded once the run is over
    (finish_command_run) - it exited, ran out of time, or could not start, whatever came of it - so the command is not
    due again until HEAD or the command moves (command_due). A run a pull overtook - the checkout is another commit
    once the command exits, or once the import has read the scripts' lines (render_figure_doc) - publishes nothing:
    BuildFailed figure_build (superseded_run), what it left rejected, and the command due for the new commit. While the
    command runs a mark says so (start_command_run): a run cut short by the server stopping leaves it behind, and
    startup then rejects what that run left and runs the command again (reject_interrupted_run).

    Outcomes: BuildFailed figure_build when the command is not a runnable file of the tree, could not start, exited
    non-zero, or was overtaken (the detail says which); BuildFailed timeout when it ran out of time; BuildFailed
    figure_unready when it succeeded but the map and the PDF do not agree (read_figure_import; nothing is settled, so
    the watch still looks at them) - each with the command's last lines (output_tail) and the page images on screen
    left as they are. A command that ran and exited non-zero, ran out of time or was overtaken also has the files it
    left rejected (reject_pair_on_disk), so the watch never imports them. Otherwise _import_built: BuildUnchanged when
    the pair is the one on screen, else the import's BuildOk (its log the command's last lines) or BuildFailed. The
    build state's phase is COMMAND_PHASE while the command runs. Limn compares nothing before it runs the command: a
    command with nothing to do is expected to finish at once."""
    t0 = time.time()

    def failed(kind: OutputFailureKind, detail: str, output: str | None) -> BuildFailed:
        """This build's failure of `kind`, with what the command printed (None when it never ran)."""
        return BuildFailed(kind, detail, output, [], round(time.time() - t0, 1), None, None, None)

    head = page_publication_service.checked_out_head(D)
    document_store.state_update(D, phase=COMMAND_PHASE)
    exe = executable_in_tree(command, manuscript, cfg.state)
    if exe is None:
        finish_command_run(D, head, command)
        return failed("figure_build", "not an executable file of the manuscript tree: %s" % command, None)
    start_command_run(D, head)
    try:
        rc, out, timed_out = run_logged([str(exe)], D.src, cfg.timeout, env=git_env(), stdin=subprocess.DEVNULL)
    except OSError as e:
        finish_command_run(D, head, command)
        return failed("figure_build", "could not start %s: %s" % (command, e), None)
    tail = output_tail(out)
    moved = None if timed_out or rc != 0 else superseded_run(D, head)
    if timed_out or (rc is not None and rc != 0) or moved is not None:
        reject_pair_on_disk(D, looks or MapLooks())
    finish_command_run(D, head, command)
    if timed_out:
        return failed("timeout", "", tail)
    if rc is None:
        return failed("figure_build", "could not start %s" % command, tail)
    if rc != 0:
        return failed("figure_build", "exit %d" % rc, tail)
    if moved is not None:
        return failed("figure_build", moved, tail)
    match read_figure_import(D, looks):
        case ImportDeferred(reason=reason, detail=detail):
            return failed("figure_unready", "%s: %s" % (reason, detail), tail)
        case FigureImport() as ready:
            return _import_built(D, cfg, ready, tail, t0, force, head)
