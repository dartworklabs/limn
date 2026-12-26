"""The fingerprint of a manuscript - the paths and contents of its files - and the scan of a build's copy that both the
fingerprint and the mtime of what was compiled are chosen from."""

import hashlib
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from limn.builds import source_parse
from limn.builds.build_inputs_queries import NO_INPUTS, build_inputs
from limn.builds.document_store import BuildDoc
from limn.builds.source_list_queries import iter_sources, set_apart
from limn.platform.files import opened_below


def doc_fingerprint(D: BuildDoc, state_dir: Path) -> str:
    """The document's manuscript fingerprint: its source tree's (source_fingerprint) for a document built from source,
    else the hash of its main file's contents (a view-only PDF). A document built from source is fingerprinted as the
    build on screen saw it (build_inputs): the files another document owns that this build read are part of it."""
    if not D.builds_from_source:  # one file, hashed whole
        h = hashlib.sha256()
        with (
            opened_below(D.registered_manuscript, D.registered_main) as opened,
            os.fdopen(opened, "rb", closefd=False) as fh,
        ):
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return source_parse.bind_registration(registration(D), h.hexdigest()[:32])
    return source_fingerprint(D, D.src, state_dir, build_inputs(D))


class ScannedSource(NamedTuple):
    """One file of a scan of the manuscript: the SHA-256 of its content and its mtime, the mtime taken before the content
    was read, so a file written in between reads as newer than what was hashed - never older."""

    digest: bytes
    mtime: float


def source_mtime_of(path: Path, copied: float) -> float:
    """The mtime of the plain file at `path` (in the source tree) when `copied`, the mtime of its copy, is that mtime cut
    to a whole second; else `copied`. Some copy tools (the rsync of macOS) keep mtimes in whole seconds, so a copy
    can be up to a second older than its source, and a baseline taken from the copy would leave the source newer than the
    build that compiled it. A file with any other mtime has been written since the copy, however soon after it, and a
    missing file or a link is not the copied file: the copy's mtime, the one that belongs to the bytes hashed, stands."""
    try:
        st = os.lstat(path)
    except OSError:
        return copied
    if stat.S_ISREG(st.st_mode) and copied == st.st_mtime // 1:
        return st.st_mtime
    return copied


def scan_sources(
    D: BuildDoc,
    root: Path,
    state_dir: Path,
    reads: frozenset[str] = frozenset(),
    keep_apart: bool = False,
    mtimes_from: Path | None = None,
) -> dict[str, ScannedSource]:
    """Every file iter_sources yields (same arguments) as {relative path: ScannedSource}, in list order; a file that cannot
    be read is left out. The build scans its copy once with keep_apart=True before latexmk runs: that scan is both the
    fingerprint's input and the record of which files, with which mtimes, existed before latexmk could make any.

    The bytes are hashed from root. mtimes_from, a tree laid out like root (the build passes D.src when it scans the copy),
    gives each file the mtime of the same path there (source_mtime_of) so the mtimes do not depend on what the copy
    tool keeps; without it the mtime is root's own."""
    out: dict[str, ScannedSource] = {}
    for rel, e in iter_sources(D, root, state_dir, reads, keep_apart):
        try:
            mtime = e.stat(follow_symlinks=False).st_mtime
            if mtimes_from is not None:
                mtime = source_mtime_of(mtimes_from / rel, mtime)
            with open(e.path, "rb") as fh:
                out[rel] = ScannedSource(hashlib.sha256(fh.read()).digest(), mtime)
        except OSError:
            continue
    return out


def registration(D: BuildDoc) -> bytes:
    """The registered build root and main file as given, for source_parse.bind_registration: what a publication is
    bound to, so a restart can tell the same document from another one put under its key."""
    return os.fsencode(D.src) + b"\0" + os.fsencode(D.main)


def fingerprint_of(scan: Mapping[str, ScannedSource], *, mapped: BuildDoc | None = None) -> str:
    """Manuscript fingerprint - a hash of (relative path, content digest) in the order scan lists them. mtime is not
    included: a file whose content is unchanged but timestamp changed (e.g. via git checkout) should not change the
    layout. A build with a line map (mapped: its document) records the main alongside all included files, with no
    separate recipe. Bind its fingerprint to the registered root and entry point so a former include cannot stand in
    for the main on restart."""
    digest = _scan_digest(scan)
    return digest if mapped is None else source_parse.bind_registration(registration(mapped), digest)


def _scan_digest(scan: Mapping[str, ScannedSource], prefix: bytes = b"") -> str:
    """32 hex digits over prefix and scan's (relative path, content digest) pairs, in the order it lists them."""
    h = hashlib.sha256(prefix)
    for rel, f in scan.items():
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0" + f.digest)
    return h.hexdigest()[:32]


def mixed_typst_fingerprint(D: BuildDoc, scan: Mapping[str, ScannedSource]) -> str:
    """The fingerprint of Typst document D's scanned manuscript as Limn 0.4.84 to 0.5.1 recorded it: the registration
    hashed into the content, so it can only be matched whole."""
    return _scan_digest(scan, b"\0typst\0" + registration(D) + b"\0")


def source_fingerprint(D: BuildDoc, root: Path, state_dir: Path, reads: frozenset[str] = frozenset()) -> str:
    """Manuscript fingerprint over the files iter_sources yields (same arguments): fingerprint_of their scan."""
    return fingerprint_of(scan_sources(D, root, state_dir, reads), mapped=D if D.has_line_map else None)


def without_apart(D: BuildDoc, scan: Mapping[str, ScannedSource], reads: frozenset[str]) -> dict[str, ScannedSource]:
    """scan - made with keep_apart=True - narrowed to the list iter_sources gives with the same `reads`: the files
    another document owns drop out, except those the build read. The fingerprint of that equals source_fingerprint over
    the same tree, so a build can hash its copy before latexmk runs and choose after it has said what it read."""
    return {rel: f for rel, f in scan.items() if not set_apart(D.apart, tuple(rel.split("/")), reads)}


def read_in_scan(scan: Mapping[str, ScannedSource], recorded: frozenset[str]) -> frozenset[str]:
    """Of the files a recorder file lists, those the scan made before latexmk ran has: a file latexmk made itself (an
    epstopdf conversion, a generated figure) was not in the manuscript the build compiled, so it is not one of the
    build's sources however the recorder file lists it."""
    return frozenset(rel for rel in recorded if rel in scan)


def newest_copied(D: BuildDoc, scan: Mapping[str, ScannedSource], state_dir: Path, measured: float) -> float:
    """The mtime of the manuscript a build's copy holds: `measured`, taken right before the copy, or the newest mtime in
    `scan` (the copy's, made with keep_apart=True and mtimes_from) when a file was saved between the two. A second file
    may have been written in that moment after its own copy, with an mtime not newer than that one; raising the
    baseline would hide its edit, so then `measured` stands and the document reads as modified. The files another
    document owns are left out: newest_read_apart counts those the build read."""
    own = without_apart(D, scan, NO_INPUTS)
    newest = max((f.mtime for f in own.values()), default=0.0)
    if newest <= measured:
        return measured
    for rel, e in iter_sources(D, D.src, state_dir, NO_INPUTS):
        try:
            saved = e.stat().st_mtime
        except OSError:
            continue
        if measured < saved <= newest and (rel not in own or own[rel].mtime != saved):
            return measured
    return newest


def newest_read_apart(D: BuildDoc, scan: Mapping[str, ScannedSource], reads: frozenset[str]) -> float:
    """The newest mtime, as the scan made before latexmk ran recorded it, among the files of `reads` that D sets apart;
    0.0 when there is none: what a build that read them compiled. The mtimes come from before latexmk so that a file the
    run touches cannot move the baseline past an edit made while it ran, and (the build scans with mtimes_from) from the
    source tree so that a copy that keeps whole seconds cannot pull it below the source's mtime."""
    return max((scan[rel].mtime for rel in reads if rel in scan and D.apart.covers(tuple(rel.split("/")))), default=0.0)
