"""Comparison cache and worker lifecycle for revision requests."""

import contextlib
import fcntl
import json
import re
import shutil
import threading
import time
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias

from limn.platform.effects import changed, require_writer
from limn.platform.files import atomic_write
from limn.revisions import comparison_spec, execution
from limn.revisions.comparison import (
    RANGED_MARK,
    REVISION_CACHE_KEEP,
    REVISION_CACHE_TTL,
    REVISION_PDF_MAX,
    REVISION_RANGED_KEEP,
    REVISION_SCOPED_KEEP,
    SCOPED_MARK,
    BuildFailure,
    ComparisonBuilt,
    RevisionSpec,
)
from limn.revisions.context import RevisionContext
from limn.revisions.history_parse import Json
from limn.revisions.pathspec_service import RevisionDoc
from limn.revisions.refusal_values import (
    AllSlotsBusy,
    DocumentBusy,
    PdfRefusal,
    RangeRefusal,
    RevisionNotReady,
    RevisionPdfMissing,
    StartRefusal,
    StatusRefusal,
    UnsafeCache,
)
from limn.revisions.status_parse import (
    CachedComparison,
    FailedComparison,
    IdleComparison,
    ReadyComparison,
    parse_stored_status,
)

# The name prefix of a comparison's worker thread (followed by its cache key): it names the job in a thread dump, and lets
# tests wait for the worker itself instead of polling its status against a clock.
WORKER_THREAD = "limn-revision-"


def revision_cache_root(D: RevisionDoc, *, create: bool = False) -> Path | UnsafeCache:
    """The document's comparison cache folder (<state>/revisions for it), read without creating it; POST alone passes create=True. UnsafeCache when it is a
    symlink."""
    root = D.dir / "revisions"
    if root.is_symlink():
        return UnsafeCache()
    if create:
        require_writer()
        root.mkdir(parents=True, exist_ok=True)
    return root


# ---------------------------------------------------------------- the status of one comparison


@dataclass(frozen=True)
class RunningComparison:
    """A comparison this process is building; RevisionJobs.active holds it until the worker finishes."""


ComparisonStatus: TypeAlias = CachedComparison | RunningComparison

# What a build that ended in an exception, not in a failure it names, is recorded as.
UNEXPECTED_FAILURE = FailedComparison("비교 PDF를 만들지 못했습니다.", "build_failed")
# Failures a pin subset meets again on every build of it (two SHA-1s and a fixed pipeline): answered from the cache.
DETERMINISTIC_FAILURES = ("compile_failed", "diff_failed", "scope_failed")


def answered_from_cache(cached: CachedComparison, scoped: bool) -> bool:
    """Whether POST /api/revision-build answers with the cached comparison instead of building it (scoped: the spec
    applies a pin's blocks only). A finished PDF is answered. A pin subset that failed deterministically
    (DETERMINISTIC_FAILURES) would fail the same way again, so its failure is answered too and the viewer falls back at
    once instead of spending a build slot; any other failure - a whole commit's included - builds again, and so does a
    miss. Pure."""
    match cached:
        case ReadyComparison():
            return True
        case FailedComparison():
            return scoped and cached.reason in DETERMINISTIC_FAILURES
        case IdleComparison():
            return False


def _state_fields(status: ComparisonStatus) -> Json:
    """The fields that say how a comparison stands - state, warnings, error and reason - in the order every status has
    them. Pure."""
    match status:
        case RunningComparison():
            return {"state": "running", "warnings": [], "error": None, "reason": None}
        case ReadyComparison(warnings=warnings):
            return {"state": "ready", "warnings": list(warnings), "error": None, "reason": None}
        case FailedComparison(message=message, reason=reason):
            return {"state": "error", "warnings": [], "error": message, "reason": reason}
        case IdleComparison():
            return {"state": "idle", "warnings": [], "error": None, "reason": None}


def _identity(status: ComparisonStatus, spec: RevisionSpec) -> Json:
    """Which comparison a status is of: job_id, base, head, and engine - what set a finished PDF, else pdflatex. Pure."""
    match status:
        case ReadyComparison(engine=engine):
            pass
        case RunningComparison() | FailedComparison() | IdleComparison():
            engine = "pdflatex"
    return {"job_id": spec.key, "base": spec.base, "head": spec.head, "engine": engine}


def stored_status(status: ReadyComparison | FailedComparison, spec: RevisionSpec) -> Json:
    """What status.json keeps of spec's finished comparison. Nothing of the request that asked for it: several pins and
    pin-less requests share one comparison. Pure."""
    return {**_identity(status, spec), **_state_fields(status)}


def status_body(status: ComparisonStatus, spec: RevisionSpec) -> Json:
    """The JSON a revision-build route answers with for spec in status: what stored_status keeps, and spec's per-request
    fields - a pin request's (spec.meta), and merge_base for a range compared from the merge base (issue #188). They come
    last, except in an "idle" status, where they stand before its state. Pure."""
    asked: Json = dict(spec.meta or {})
    if spec.merge_base is not None:
        asked["merge_base"] = spec.merge_base
    match status:
        case IdleComparison():
            return {**_identity(status, spec), **asked, **_state_fields(status)}
        case RunningComparison() | ReadyComparison() | FailedComparison():
            return {**_identity(status, spec), **_state_fields(status), **asked}


def revision_cached(spec: RevisionSpec, root: Path) -> CachedComparison:
    """The finished comparison of spec in its cache folder under root: ReadyComparison only with a PDF of sane size,
    FailedComparison for a stored failure, else IdleComparison. Reads files only; a corrupt, oversized, symlinked or
    expired entry is a miss."""
    path = root / spec.key
    status = path / "status.json"
    try:
        if path.is_symlink() or status.is_symlink() or status.stat().st_size > 32768:
            return IdleComparison()
        text = status.read_text(encoding="utf-8")
        if time.time() - status.stat().st_mtime > REVISION_CACHE_TTL:
            return IdleComparison()
        stored = parse_stored_status(text)
        if isinstance(stored, ReadyComparison):
            pdf = path / "revision.pdf"
            if pdf.is_symlink() or not 0 < pdf.stat().st_size <= REVISION_PDF_MAX:
                return IdleComparison()
        return stored
    except (OSError, UnicodeError):
        return IdleComparison()


CacheClass: TypeAlias = Literal["whole", "scoped", "ranged"]
CACHE_LIMITS: dict[CacheClass, int] = {
    "whole": REVISION_CACHE_KEEP,
    "scoped": REVISION_SCOPED_KEEP,
    "ranged": REVISION_RANGED_KEEP,
}


def cache_class(path: Path) -> CacheClass:
    """Which count a cached comparison folder belongs to: pin-scoped (SCOPED_MARK), ranged (RANGED_MARK) or whole."""
    if (path / SCOPED_MARK).is_file():
        return "scoped"
    return "ranged" if (path / RANGED_MARK).is_file() else "whole"


def spec_class(spec: RevisionSpec) -> CacheClass:
    """Which count the comparison of spec belongs to: what cache_class answers of its folder once it is built."""
    if spec.scope:
        return "scoped"
    return "ranged" if spec.ranged else "whole"


def revision_prune(
    root: Path, keep_key: str, running: Mapping[str, RunningComparison], keep_class: CacheClass = "whole"
) -> None:
    """Removes expired comparisons and, newest first, those beyond the limits - REVISION_CACHE_KEEP whole-commit,
    REVISION_SCOPED_KEEP pin-scoped (SCOPED_MARK) and REVISION_RANGED_KEEP ranged ones (RANGED_MARK), each counted
    apart so pins and ranges never push out whole-commit PDFs. The entry about to be built (keep_key, counted as one
    slot of keep_class: spec_class) and running jobs are kept."""
    entries = [p for p in root.iterdir() if re.fullmatch(r"[0-9a-f]{64}", p.name) and p.is_dir() and not p.is_symlink()]
    entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    kept: dict[CacheClass, int] = {"whole": 0, "scoped": 0, "ranged": 0}
    kept[keep_class] += 1
    for path in entries:
        if path.name == keep_key or str(path) in running:
            continue
        kind = cache_class(path)
        if kept[kind] >= CACHE_LIMITS[kind] or time.time() - path.stat().st_mtime > REVISION_CACHE_TTL:
            shutil.rmtree(path)
        else:
            kept[kind] += 1


def revision_status(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    base: str | None = None,
    apart: Sequence[Path] = (),
) -> Json | StatusRefusal | RangeRefusal:
    """GET /api/revision-build: the running job's status or the cached one, re-authorising the commit (and pin, or a
    range's base) on every poll. apart are the files the document's history leaves out (core.revision_spec), here
    and in revision_start and revision_pdf."""
    # Reauthorize cache hits and poll requests too.
    spec = comparison_spec.revision_spec(D, commit, pin, ctx, base, apart)
    if not isinstance(spec, RevisionSpec):
        return spec
    with ctx.jobs.lock:
        root = revision_cache_root(D)
        if isinstance(root, UnsafeCache):
            return root
        running = ctx.jobs.active.get(str(root / spec.key))
        return status_body(running if running is not None else revision_cached(spec, root), spec)


def revision_start(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    base: str | None = None,
    apart: Sequence[Path] = (),
) -> Json | StartRefusal | RangeRefusal:
    """POST /api/revision-build: returns the running job's status, or the cached one when answered_from_cache says so,
    or starts a worker thread and returns "running". Refused when both build slots or this document's lock are taken,
    for an unsafe cache folder, and for what revision_spec refuses (a range's refusals with base)."""
    spec = comparison_spec.revision_spec(D, commit, pin, ctx, base, apart)
    if not isinstance(spec, RevisionSpec):
        return spec
    with ctx.jobs.lock:
        root = revision_cache_root(D, create=True)
        if isinstance(root, UnsafeCache):
            return root
        running = ctx.jobs.active.get(str(root / spec.key))
        if running is not None:
            return status_body(running, spec)
        cached = revision_cached(spec, root)
        if answered_from_cache(cached, bool(spec.scope)):
            return status_body(cached, spec)
        started = _start_job(spec, root, ctx)
        return status_body(started, spec) if isinstance(started, RunningComparison) else started


def _start_job(
    spec: RevisionSpec, root: Path, ctx: RevisionContext
) -> RunningComparison | AllSlotsBusy | DocumentBusy | UnsafeCache:
    """Claims one of the process's build slots and the document's build lock, prunes the cache, makes spec's empty job
    folder and starts the worker thread, which owns the claims from then on (_run_job frees them). Every return or
    exception before the thread starts frees what was claimed so far, in reverse order (ExitStack). The caller holds
    ctx.jobs.lock."""
    require_writer()
    jobs, jobdir = ctx.jobs, root / spec.key
    with contextlib.ExitStack() as claimed:
        if not jobs.slots.acquire(blocking=False):
            return AllSlotsBusy()
        claimed.callback(jobs.slots.release)
        # A second server sharing a state directory must not prune or replace this job.
        lock = claimed.enter_context((root / "build.lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return DocumentBusy()
        revision_prune(root, spec.key, jobs.active, spec_class(spec))
        if jobdir.is_symlink():
            return UnsafeCache()
        if jobdir.exists():
            shutil.rmtree(jobdir)
        jobdir.mkdir()
        if spec.scope:
            (jobdir / SCOPED_MARK).write_text("")
        if spec.ranged:
            (jobdir / RANGED_MARK).write_text("")
        running = RunningComparison()
        jobs.active[str(jobdir)] = running
        claimed.callback(jobs.active.pop, str(jobdir), None)
        timeout = min(180, max(1, ctx.timeout))
        owned = claimed.pop_all()  # from here the worker frees the slot, the lock and the active entry
    try:
        threading.Thread(
            target=_run_job,
            args=(spec, jobdir, timeout, ctx, owned),
            name=WORKER_THREAD + spec.key,
            daemon=True,
        ).start()
    except BaseException:
        owned.close()
        raise
    changed()
    return running


def _finished(built: ComparisonBuilt | BuildFailure, ctx: RevisionContext) -> ReadyComparison | FailedComparison:
    """How a comparison whose build returned ended: ready with the build's warnings and engine, or failed with the text
    and API reason ctx.describe gives the failure."""
    if isinstance(built, ComparisonBuilt):
        return ReadyComparison(tuple(built.warnings), built.engine)
    return FailedComparison(*ctx.describe(built))


def _run_job(
    spec: RevisionSpec,
    jobdir: Path,
    timeout: int,
    ctx: RevisionContext,
    owned: contextlib.ExitStack,
) -> None:
    """The worker thread of one comparison: runs the build, stores its final status in jobdir/status.json, and frees
    what _start_job claimed for it (owned: the active entry, the document's build lock, the slot) under ctx.jobs.lock.
    An expected failure becomes an "error" status with the text ctx.describe gives it; anything else is build_failed.
    A status that cannot be written leaves the entry uncached (the next request builds again)."""
    try:
        try:
            result = _finished(execution.revision_compile(spec, jobdir, timeout), ctx)
        except Exception:
            traceback.print_exc()
            result = UNEXPECTED_FAILURE
        with contextlib.suppress(OSError):
            atomic_write(jobdir / "status.json", json.dumps(stored_status(result, spec), ensure_ascii=False))
    finally:
        with ctx.jobs.lock:
            owned.close()


def revision_pdf(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    base: str | None = None,
    apart: Sequence[Path] = (),
) -> bytes | PdfRefusal | RangeRefusal:
    """GET /api/revision-pdf: the finished comparison PDF of the commit (or of the pin's part of it, or of the range
    from base). Refused when it is not ready, has expired or cannot be read, and for what revision_spec refuses."""
    spec = comparison_spec.revision_spec(D, commit, pin, ctx, base, apart)
    if not isinstance(spec, RevisionSpec):
        return spec
    with ctx.jobs.lock:
        root = revision_cache_root(D)
        if isinstance(root, UnsafeCache):
            return root
        if not isinstance(revision_cached(spec, root), ReadyComparison):
            return RevisionNotReady()
        try:
            return (root / spec.key / "revision.pdf").read_bytes()
        except OSError:
            return RevisionPdfMissing()
