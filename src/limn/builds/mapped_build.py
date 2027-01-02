"""The build of a document whose compiler writes a line map, and limn-typst as such a compiler."""

import contextlib
import hashlib
import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeAlias

from limn.builds import (
    built_source,
    document_store,
    source_list_queries,
    source_mtime_store,
    source_scan_queries,
    typst_parse,
)
from limn.builds.compiler_run import CompilerFailed, CompilerLate, CompilerRun, Produced
from limn.builds.page_publication_service import Checkout, checked_out_head, commit_pages, render_pages
from limn.builds.values import (
    STRAYS,
    BuildFailed,
    BuildOk,
    CopyFailed,
    FinishedBuild,
    LineMapPhase,
    PagesNotRendered,
)
from limn.platform.files import read_below
from limn.platform.process import run_logged
from limn.runtime.documents import Doc as Manuscript

# Builds that write a line map
SNAPSHOT_LIMIT = 256 * 1024 * 1024
PDF_LIMIT = 256 * 1024 * 1024
TYPST_WORK = ".typst-"  # how the name of a build's working folder in the document's state folder begins
INSTALL = "Install the matching limn-typst on PATH with cargo install --locked --path typst"


def mapped_signature(doc: Manuscript, state: Path, kept: source_list_queries.KeptFolders | None = None) -> bytes:
    """Names and stat signatures detect edits, replacements, additions and removals without hashing contents. kept is
    what the manuscript watch knows of the folders (source_list_queries.snapshot_stats)."""
    digest = hashlib.sha256()
    for name, st in sorted(source_list_queries.snapshot_stats(doc, state, kept).items()):
        digest.update(repr((name, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)).encode())
    return digest.digest()


def _mapped_snapshot(doc: Manuscript, state: Path, dest: Path) -> dict[str, source_scan_queries.ScannedSource]:
    """Read through the registered root, refusing symlinks even if a parent changed after startup."""
    if doc.registered_manuscript.resolve() != doc.registered_manuscript or doc.src.resolve() != doc.registered_src:
        raise ValueError("The source root changed")
    scan: dict[str, source_scan_queries.ScannedSource] = {}
    remaining = SNAPSHOT_LIMIT
    for name, entry in source_list_queries.iter_sources(doc, doc.src, state, keep_apart=True):
        rel = (doc.registered_src / name).relative_to(doc.registered_manuscript)
        when = entry.stat(follow_symlinks=False).st_mtime
        raw = read_below(doc.registered_manuscript, rel.as_posix(), remaining)
        if raw is None:
            raise ValueError(f"Unreadable or oversized input: {name}")
        remaining -= len(raw)
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        scan[name] = source_scan_queries.ScannedSource(hashlib.sha256(raw).digest(), when)
    return scan


def _typst_companions(out: Path, root: Path, scan: dict[str, source_scan_queries.ScannedSource], main: str) -> Produced:
    """Check the helper protocol, source coordinates and PDF identity before rendering."""
    raw = read_below(out, typst_parse.MAP_NAME, typst_parse.MAP_LIMIT)
    pdf = read_below(out, "document.pdf", PDF_LIMIT)
    if raw is None or not pdf or not pdf.startswith(b"%PDF-"):
        raise ValueError("Missing or oversized Typst output. " + INSTALL)
    data = typst_parse.decode(raw)
    if data.get("pdf_sha256") != hashlib.sha256(pdf).hexdigest():
        raise ValueError("Typst map and PDF do not match")
    inputs = typst_parse.inputs(data.get("inputs"))
    if main not in inputs or not inputs.issubset(scan):
        raise ValueError("Invalid Typst input list")
    names = {n for n in inputs if n.lower().endswith(".typ")}
    files = built_source.collect(root, (), names)
    if names != files.keys():
        raise ValueError("Typst sources exceed the source record limit")
    ours = typst_parse.in_source_lines(data, files)
    pages, _ = typst_parse.parse(ours, files)
    return Produced(
        raw.decode() if ours is data else json.dumps(ours, ensure_ascii=False), files, pages, frozenset(inputs)
    )


# Compile the snapshot in folder `root` into `out`, whose files outlive the call: (out, root, scan) -> the run.
MapCompiler: TypeAlias = Callable[[Path, Path, dict[str, source_scan_queries.ScannedSource]], CompilerRun]


def compile_typst(
    doc: Manuscript, cfg: document_store.BuildConfig, pull: Checkout | None, attempted: Callable[[bytes], None]
) -> FinishedBuild:
    """Build a Typst document with the limn-typst helper (compile_mapped)."""

    def helper_run(out: Path, root: Path, scan: dict[str, source_scan_queries.ScannedSource]) -> CompilerRun:
        """Run the helper on the snapshot and check what it wrote."""
        tail = ""
        try:
            helper = shutil.which("limn-typst")
            if not helper or not Path(helper).is_absolute():
                raise ValueError(INSTALL)
            main = doc.main_rel.as_posix()
            rc, log, timed_out = run_logged(
                [helper, "--protocol=1", main, str(out)], root, cfg.timeout, stdin=subprocess.DEVNULL
            )
            tail = log[-8000:]
            if timed_out:
                return CompilerRun(tail, CompilerLate())
            if rc != 0:
                if rc is None or "usage: limn-typst" in log:
                    raise ValueError(INSTALL)
                named = built_source.lines_of(root, sorted(scan.keys() & typst_parse.error_files(log)))
                return CompilerRun(tail, CompilerFailed(f"exit {rc}", typst_parse.errors(log, named, main)))
            return CompilerRun(tail, _typst_companions(out, root, scan, main))
        except (OSError, ValueError, OverflowError, RecursionError) as exc:
            return CompilerRun(tail, CompilerFailed(str(exc)))

    return compile_mapped(doc, cfg, pull, attempted, "typst", helper_run)


def compile_mapped(
    doc: Manuscript,
    cfg: document_store.BuildConfig,
    pull: Checkout | None,
    attempted: Callable[[bytes], None],
    phase: LineMapPhase,
    compiler: MapCompiler,
) -> FinishedBuild:
    """The build of a document whose compiler writes a line map: snapshot, compile, check, draw, publish at once.

    Called under the normal document build lock, so a working folder found here is what a killed server left; it is
    removed first. Only the snapshot step holds the checkout. A failure keeps the pages on screen and carries the kind
    `phase`."""
    start = time.monotonic()
    doc.dir.mkdir(parents=True, exist_ok=True)
    for left in doc.dir.glob(TYPST_WORK + "*"):
        shutil.rmtree(left, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=TYPST_WORK, dir=doc.dir) as folder:
        out = Path(folder)
        root = out / "src"
        root.mkdir()
        if pull:
            document_store.state_update(doc, phase="pull")
        with pull() if pull else contextlib.nullcontext(None) as pulled:
            document_store.state_update(doc, phase="copy")
            if cfg.sealed and doc.strays():  # the pull may have put a link there
                return CopyFailed(STRAYS, round(time.monotonic() - start, 1), pulled, 0.0)
            head = checked_out_head(doc)
            try:
                # Sample after pulling, before reading. An edit during the copy must trigger another build.
                attempted(mapped_signature(doc, cfg.state))
                scan = _mapped_snapshot(doc, cfg.state, root)
            except (OSError, ValueError) as exc:
                return BuildFailed(phase, str(exc), None, [], round(time.monotonic() - start, 1), pulled, None, None)
        when = max((f.mtime for f in scan.values()), default=0.0)
        src_hash = source_scan_queries.fingerprint_of(scan, mapped=doc)
        document_store.state_update(doc, phase=phase)
        ran = compiler(out, root, scan)
        tail = ran.log
        match ran.made:
            case Produced(pages=count, reads=reads) as produced:
                notes = {
                    typst_parse.MAP_NAME: produced.lines,
                    built_source.SOURCE_NAME: built_source.encode(produced.sources),
                    typst_parse.INPUT_NAME: json.dumps(sorted(reads)),
                }
            case CompilerLate():
                return BuildFailed("timeout", "", tail, [], round(time.monotonic() - start, 1), pulled, when, src_hash)
            case CompilerFailed(why=why, errors=errors):
                return BuildFailed(
                    phase, why, tail, [*errors], round(time.monotonic() - start, 1), pulled, when, src_hash
                )
        if len(notes[built_source.SOURCE_NAME].encode()) > built_source.RECORD_MAX_BYTES:
            late = round(time.monotonic() - start, 1)
            return BuildFailed(phase, "Oversized source record", tail, [], late, pulled, when, src_hash)
        kept = source_scan_queries.without_apart(doc, scan, reads)
        src_hash = source_scan_queries.fingerprint_of(kept, mapped=doc)
        when = max((f.mtime for f in kept.values()), default=0.0)
        new = render_pages(doc, out / "document.pdf", [], cfg.dpi, notes=notes, remember_geometry=cfg.remember_geometry)
        elapsed = round(time.monotonic() - start, 1)
        match new:
            case Path():
                pass
            case PagesNotRendered(kind, detail):
                return BuildFailed(kind, detail, tail, [], elapsed, pulled, when, src_hash)
        if len(list(new.glob("page-*.png"))) != count:
            shutil.rmtree(new)
            return BuildFailed(phase, "PDF page count mismatch", tail, [], elapsed, pulled, when, src_hash)
        made_from = scan if doc.numbers_paragraphs else {name: scan[name] for name in reads}
        doc.freshness.keep_made_from(new.name, {name: file.digest for name, file in made_from.items()})
        short = commit_pages(doc, new, lambda: source_mtime_store.expire_src_mtime(doc), head=head)
        return BuildOk(tail, elapsed, pulled, when, src_hash, short, new.name, count)
