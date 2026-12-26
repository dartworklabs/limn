"""One build per document: request gate, lock, worker, state and history lifecycle."""

import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol, TypeVar

from limn.builds import build_history_store, document_store, page_folder_store, pdf_document_service, source_mtime_store
from limn.builds.completion import compiled_mtime, kept_publication, project_completion
from limn.builds.document_store import BuildDoc
from limn.builds.values import (
    BuildAborted,
    BuildBusy,
    BuildOk,
    BuildOkWithErrors,
    BuildStarted,
    BuildUnchanged,
    Describe,
    FinishedBuild,
    ViewOnlyNoRebuild,
)
from limn.platform.effects import changed, require_writer
from limn.runtime.documents import DocKind


class Rebuildable(Protocol):
    """What request_rebuild reads of a document: its key and whether it is rebuilt on request."""

    @property
    def key(self) -> str:
        """The document key (?doc=), which the view-only refusal names."""
        ...

    @property
    def kind(self) -> DocKind:
        """The document's kind, which the refusal's sentence goes by."""
        ...

    @property
    def rebuildable(self) -> bool:
        """latexmk builds it, or it is a figure document with a build command (limn.runtime.documents.Doc.rebuildable);
        only such a document is rebuilt on request."""
        ...


R = TypeVar("R")
Target = TypeVar("Target", bound=Rebuildable)


def request_rebuild(D: Target, run: Callable[[Target], R]) -> R | ViewOnlyNoRebuild:
    """POST /api/rebuild's rule: a rebuildable document - built from source, or a figure document with a build command
    - is built by run (the composition root's synchronous or background build) and its outcome returned; any other (a
    view-only PDF, a figure document without a command, a Markdown or text document) is never rebuilt on request
    (ViewOnlyNoRebuild) - what is shown of it follows its files (refresh_pdf_doc, the figure watch)."""
    match D.kind:
        case "pdf" | "figure" | "markdown" | "text" as kind if not D.rebuildable:
            return ViewOnlyNoRebuild(D.key, kind)
        case str():
            return run(D)


def needs_build(D: BuildDoc, no_build: bool, dpi: int) -> bool:
    """Whether startup builds D: never a document the browser draws (D.renders_in_browser - a Markdown or text document), which
    has no PDF and no page images to make; a watched document (D.watches_files - a view-only PDF) when its file changed
    since its pages were rendered or it has no page images at dpi (--no-build does not apply to it). Withholding
    a different PDF's pages does not invalidate an unchanged failed attempt. Build a LaTeX or Typst document
    unless no_build (--no-build), and even then when its PDF or its page images are missing. Reads the page directory
    on screen and, for a watched document, its file's signature; reads nothing for a document the browser draws."""
    if D.renders_in_browser:
        return False
    if D.watches_files:
        if pdf_document_service.pdf_changed(D):
            return True
        if D.withheld_pages is not None and document_store.last_build_failed(D):
            return False
        return not page_folder_store.has_images_at(document_store.cur_pages(D), dpi)
    return not no_build or not has_pages(D, dpi)


def has_pages(D: BuildDoc, dpi: int) -> bool:
    """Whether D has a PDF and page images to show now; pages withheld at startup are not."""
    return document_store.cur_pdf(D).exists() and bool(page_folder_store.page_list(document_store.cur_pages(D), dpi))


def command_due_at_startup(D: BuildDoc, no_build: bool, dpi: int, due: Callable[[], bool]) -> bool:
    """Whether startup runs the build command of figure document D (docs/adr/0059-figure-document-builds.md D9):
    always without --no-build. With it, when nothing is imported yet (no map on disk, or no page images at dpi), when
    the last build failed (a restart is when an owner who fixed a toolchain expects a retry), or when the command is
    due (due(): no run finished, or the last ran for another commit than the one checked out now - the rule the rounds
    use, limn.builds.figure.command_due) - as a LaTeX document is rebuilt at startup when its PDF lags the checkout.
    Otherwise --no-build skips the command and the startup import rules apply. Reads the map's presence, the page
    directory on screen and the restored build state, and asks due only when it gets that far."""
    if not no_build or not D.main.is_file() or not page_folder_store.page_list(document_store.cur_pages(D), dpi):
        return True
    return document_store.last_build_failed(D) or due()


def build_now(
    D: BuildDoc, run: Callable[[], FinishedBuild], still_wanted: Callable[[], bool] | None = None
) -> FinishedBuild | BuildBusy:
    """Run one build of D synchronously. If D is already building, returns BuildBusy without waiting.

    run is the tracked build (see run_tracked) bound to D by the caller. One lock per document - different
    documents build concurrently (each has its own build folder). A successful new publication marks a real
    request change for human registration; busy, unchanged and failed outcomes do not. still_wanted, when given, is
    asked once D's lock is held; False lets the lock go and answers BuildBusy without running anything - the build that
    held the lock before already dealt with what this one was for (the watch's import, figure.still_pending)."""
    require_writer()
    lock = D.lock
    if not lock.acquire(blocking=False):
        return BuildBusy()
    try:
        if still_wanted is not None and not still_wanted():
            return BuildBusy()
        result = run()
        if isinstance(result, BuildOk | BuildOkWithErrors):
            changed()
        return result
    finally:
        lock.release()


def build_in_background(
    D: BuildDoc,
    run: Callable[[], FinishedBuild],
    started_at: str,
    describe: Describe,
    still_wanted: Callable[[], bool] | None = None,
) -> BuildStarted | BuildBusy:
    """POST /api/rebuild?async=1: if D's lock is free, runs the same tracked build on a daemon thread and returns
    BuildStarted at once; BuildBusy when D is already building. still_wanted is asked once the lock is held, as in
    build_now: False lets the lock go and answers BuildBusy, before the state turns running.

    The state turns running before the thread starts, so the next poll already sees it. Failure to prepare that
    state releases the lock. If the thread cannot start or run itself dies, the build is finished as a failure
    (BuildAborted worker_crashed, its log text from describe) and its lock is released - the chip must never stay
    at running."""
    require_writer()
    if not D.lock.acquire(blocking=False):
        return BuildBusy()
    try:
        wanted = still_wanted is None or still_wanted()
    except BaseException:
        D.lock.release()
        raise
    if not wanted:
        D.lock.release()
        return BuildBusy()
    try:
        _forget_unchanged(D)
        document_store.state_update(D, state="running", phase="copy", started_at=started_at, start_ts=time.time())
    except BaseException:
        try:
            with D.bstate_lock:
                D.bstate.update(state="fail", phase=None, start_ts=None)
        finally:
            D.lock.release()
        raise

    def finish_crash(error: Exception) -> None:
        """Record a failed worker, and clear running even when recording itself fails."""
        try:
            finish_build(D, BuildAborted("worker_crashed", repr(error)), None, describe)
        finally:
            with D.bstate_lock:
                D.bstate.update(state="fail", phase=None, start_ts=None)

    def worker() -> None:
        """Run the build, record an unexpected death as a failed build, and always release D's lock."""
        try:
            run()
        except Exception as e:  # noqa: BLE001 — must not stay stuck at running even if the tracked build itself dies
            finish_crash(e)
        finally:
            D.lock.release()

    try:
        threading.Thread(target=worker, daemon=True).start()
    except Exception as e:
        try:
            finish_crash(e)
        finally:
            D.lock.release()
        raise
    changed()
    return BuildStarted()


def run_tracked(
    D: BuildDoc, state_dir: Path, compile_step: Callable[[], FinishedBuild], started_at: str, describe: Describe
) -> FinishedBuild:
    """Wraps one build (compile_step) to fill in D's build state (progress chip / error panel) and the build history.

    compile_step is compile_tex for a LaTeX document or the view-only PDF render, bound to D by the caller.
    An unexpected source-mtime scan or compile error becomes BuildAborted crashed, so the build state does not stay
    running. An unexpected final persistence error propagates, marks the in-memory state fail, and does not roll back
    published pages. built_src_mtime is fixed to the mtime of
    "the manuscript this build actually compiled" - with --git-pull that's after the pull (fast-forward can bump
    the .tex mtime); otherwise compile_tex measures it right before the copy and returns it as the outcome's
    src_mtime (force=True, skipping the 2-second cache). Only when the outcome has no such value (a PDF document,
    or a build that stopped before measuring) does the build start time
    (src_mtime_at_start) stand in instead.
    It's only committed to file on a successful build - on failure the screen still shows the old PDF, so the
    "manuscript modified" badge must not turn off. describe gives a failure its log text (build state, history)."""
    with D.bstate_lock:
        last_s = D.bstate.get("last_s")
        D.bstate.pop("unchanged", None)
    document_store.state_update(
        D,
        state="running",
        phase="copy",
        started_at=started_at,
        start_ts=time.time(),
        last_s=last_s,
        errors=[],
        log_tail="",
    )
    src_mtime_at_start: float | None = None
    res: FinishedBuild
    try:
        src_mtime_at_start = source_mtime_store.src_mtime(D, state_dir, force=True)
        res = compile_step()
    except Exception as e:  # noqa: BLE001 — must not stay stuck at running even if the build dies
        res = BuildAborted("crashed", repr(e))
    compiled = compiled_mtime(res)
    # fallback for outcomes without one - a PDF document, or a build that stopped before measuring
    src_mtime_for_build = src_mtime_at_start if compiled is None else compiled
    try:
        if isinstance(res, BuildOk | BuildOkWithErrors | BuildUnchanged):
            source_mtime_store.write_built_src_mtime(D, state_dir, src_mtime_for_build)
        if isinstance(res, BuildUnchanged):
            keep_build(D, res)
        else:
            finish_build(D, res, src_mtime_for_build, describe)
    except BaseException:
        # Keep the original persistence error and published pages, but clear the in-memory running state.
        with D.bstate_lock:
            D.bstate.update(state="fail", phase=None, start_ts=None)
        raise
    return res


def _forget_unchanged(D: BuildDoc) -> None:
    """Drop the unchanged mark of the last rebuild from D's build state: a new build is starting."""
    with D.bstate_lock:
        D.bstate.pop("unchanged", None)


def keep_build(D: BuildDoc, res: BuildUnchanged) -> None:
    """An unchanged rebuild finished (docs/handbook/build-sync.md §따뜻한 LaTeX와 변경 없는 재빌드): the kept build's
    baseline moves to the mtime this rebuild compiled (build_history_store.confirm_build), and D's build state reads ok with
    unchanged true (completion.kept_publication). Nothing is counted: no history entry, no seq, no last."""
    build_history_store.confirm_build(D, res.build, res.src_mtime)
    finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
    document_store.state_update(D, **kept_publication(res, finished_at, document_store.read_built_at(D)))


def finish_build(D: BuildDoc, res: FinishedBuild, src_mtime_for_build: float | None, describe: Describe) -> None:
    """A build finished (success or failure either way) - record it in history, bump build_seq, then update D's build state.

    src_mtime_for_build is the mtime of "the manuscript this build actually compiled" (after the pull with
    --git-pull, otherwise measured right before the copy - see run_tracked()). Because build_ref_mtime()
    looks at this history entry before built_src_mtime.txt, the value recorded here is the effective baseline
    for the "manuscript modified" badge. A failure's log is describe's text for it.

    build_seq is "number of finished builds". The viewer notices a build it never saw by checking whether
    this value changed - even a build that starts and finishes inside a single 5-second polling gap (never
    observed as running) still bumps seq. seq and the final state are changed together (so there's never a
    visible moment where the state is final but seq is still the old value)."""
    log = (
        res.log
        if isinstance(res, BuildOk | BuildOkWithErrors)
        else ""
        if isinstance(res, BuildUnchanged)
        else describe(res)
    )
    finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
    with D.bstate_lock:
        started_at = D.bstate.get("started_at")
    completion = project_completion(res, finished_at, started_at, src_mtime_for_build, log)
    seq = build_history_store.record_build(D, completion.last, completion.entry)
    document_store.state_update(D, **completion.publication(seq, document_store.read_built_at(D)))
