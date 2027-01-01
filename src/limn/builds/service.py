"""Per-instance build execution, startup initialization and view-only PDF watch."""

import hashlib
import sys
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path

from limn.builds import (
    build_history_store,
    document_store,
    figure,
    file_identity_queries,
    freshness_queries,
    hold_store,
    latex_build,
    manuscript_copy_service,
    mapped_build,
    page_folder_store,
    page_publication_service,
    page_validity,
    pdf_document_service,
    run,
    source_list_queries,
    source_mtime_store,
)
from limn.builds.compiler_run import CompilerRun
from limn.builds.document_store import BuildConfig
from limn.builds.failed_input_service import Attempt, FailedInputs
from limn.builds.office_build_service import draw_office
from limn.builds.office_container_service import tools_signature
from limn.builds.source_scan_queries import ScannedSource
from limn.builds.values import (
    STRAYS,
    BuildAborted,
    BuildBusy,
    BuildOk,
    BuildSkipped,
    BuildStarted,
    CopyFailed,
    Describe,
    FinishedBuild,
    ViewOnlyNoRebuild,
)
from limn.platform.build_turns import no_turns
from limn.platform.diagnostics import BoundedDiagnostics, diagnostics
from limn.platform.effects import changed
from limn.runtime.config import RunConfig
from limn.runtime.documents import Doc, document_authority_target
from limn.security.access import AuthorityScope, PostAuthority, require_authority


def _signed(doc: Doc, files: bytes) -> bytes:
    """The commit checked out now and the signature of doc's files, as one."""
    return hashlib.sha256(page_publication_service.checked_out_head(doc).encode() + b"\0" + files).digest()


def _tools(doc: Doc, outside: frozenset[str]) -> bytes:
    """A signature of what builds doc on this machine now, the outside files a failed run read included."""
    match doc.kind:
        case "hwp" | "word" as kind:
            return tools_signature(kind)
        case "typst":
            return file_identity_queries.tool_token("limn-typst")
        case "tex" | "pdf" | "figure" | "markdown" | "text":
            return page_validity.latex_tools(doc, outside)


class BuildRequests:
    """Run and watch document builds with the current run settings and shared document locks."""

    def __init__(
        self,
        settings: Callable[[], RunConfig],
        pull: page_publication_service.Checkout,
        docs: Callable[[], Sequence[Doc]],
        now: Callable[[], str],
        describe: Describe,
        figure_shown: Callable[[], None] = lambda: None,
        remember_geometry: Callable[[Path, bytes], None] | None = None,
        rebuild_asked: Callable[[], None] = lambda: None,
        turn: Callable[[], AbstractContextManager[None]] = no_turns,
        sealed: bool = False,
    ) -> None:
        """Bind run facts as call-time lookups so a new setting or runtime is seen on the next build, and start this
        run's memo of figure maps. figure_shown is the composition root's hook, called once each time an import puts a
        new build of a figure document on screen (see announce_figure_shown); by default it does nothing. rebuild_asked is
        told of every rebuild somebody asks for, before it starts: its pull must then be one that begins from now on,
        not one an earlier build made (limn.sync.run.PullShare.ask); by default it does nothing. turn is what each build
        holds while it runs (tracked), on a server whose papers share their builds. sealed is BuildConfig's, and such a
        run has no build command either, since that is a program of the repository that runs on this machine."""
        self.watched_attempts: dict[str, bytes] = {}
        self.watched_folders: source_list_queries.KeptFolders = source_list_queries.KeptFolders()
        self.settings: Callable[[], RunConfig] = settings
        self.failures: FailedInputs = FailedInputs(
            self._taken, _tools
        )  # the inputs no build nobody asked for tries again
        self.pull: page_publication_service.Checkout = pull
        self.docs: Callable[[], Sequence[Doc]] = docs
        self.now: Callable[[], str] = now
        self.describe: Describe = describe
        self.figure_shown: Callable[[], None] = figure_shown
        self.rebuild_asked: Callable[[], None] = rebuild_asked
        self.remember_geometry: Callable[[Path, bytes], None] | None = remember_geometry
        self.turn: Callable[[], AbstractContextManager[None]] = turn
        self.sealed: bool = sealed
        # this run's memo of each figure document's map parse
        self.figure_looks: figure.MapLooks = figure.MapLooks()
        self.diagnostics: BoundedDiagnostics = (
            diagnostics  # where the manuscript watch reports a failure, once per cause
        )

    @property
    def authority_scope(self) -> AuthorityScope:
        """Snapshot this service and the current storage namespace before authorizing a build."""
        return AuthorityScope(self, str(self.settings().state.resolve()))

    def config(self) -> BuildConfig:
        """Current state folder, dpi and timeout for one build."""
        c = self.settings()
        return BuildConfig(c.state, c.dpi, c.timeout, self.remember_geometry, self.sealed)

    def _taken(self, doc: Doc) -> bytes:
        """The signature of what a build of doc, a document built from source, would take now."""
        state = self.settings().state
        return _signed(
            doc,
            mapped_build.mapped_signature(doc, state)
            if doc.has_line_map
            else manuscript_copy_service.copied_signature(doc, state),
        )

    def compile(self, doc: Doc, force: bool = False) -> FinishedBuild:
        """Compile one manuscript, pulling first when configured, and keep its input when it fails (FailedInputs). A
        build that writes a line map (Typst, HWP, Word) always uses a fresh snapshot."""
        attempt = Attempt()
        try:
            result = self._compile(doc, force, attempt)
        except Exception as error:
            self.failures.finished(doc, attempt, BuildAborted("crashed", repr(error)))
            raise
        self.failures.finished(doc, attempt, result)
        return result

    def _compile(self, doc: Doc, force: bool, attempt: Attempt) -> FinishedBuild:
        """compile's own step, which tells attempt what it took and read."""
        pull = self.pull if self.settings().git_pull else None

        def took(signature: bytes) -> None:
            """The files as this build takes them, inside its hold on the checkout: the commit is the one it builds."""
            attempt.taken = _signed(doc, signature)

        def read_outside(files: frozenset[str]) -> None:
            """What the failed run had read outside the manuscript."""
            attempt.outside = files

        if doc.has_line_map:

            def attempted(signature: bytes) -> None:
                """A snapshot is about to be taken: the manuscript watch goes on from it."""
                self.watched_attempts[doc.key] = signature
                took(signature)

            match doc.kind:
                case "hwp" | "word" as kind:
                    config = self.config()

                    def draw(out: Path, root: Path, _scan: dict[str, ScannedSource]) -> CompilerRun:
                        """Draw the snapshot with the tools for its kind."""
                        name = doc.main_rel.as_posix()
                        return draw_office(kind, name, doc.dir, out, root, config.timeout, sealed=config.sealed)

                    return mapped_build.compile_mapped(doc, config, pull, attempted, kind, draw)
                case "tex" | "typst" | "pdf" | "figure" | "markdown" | "text":
                    return mapped_build.compile_typst(doc, self.config(), pull, attempted)
        return latex_build.compile_tex(doc, self.config(), pull, force, took, read_outside)

    def tracked(self, doc: Doc, ready: figure.FigureImport | None = None, force: bool = False) -> FinishedBuild:
        """Run one build of doc (build_step) and commit its status and page history (run.run_tracked). ready is a
        figure document's verified pair (figure.pending_import); without it such a document reads and checks its files
        itself. force is a LaTeX document's forced cold build. The build waits for its turn first and holds it for
        build_step alone; the document says that it is building meanwhile, and only its own build lock is held."""

        def step() -> FinishedBuild:
            """The build, once it has its turn."""
            with self.turn():
                if self.sealed and doc.strays():  # a pull of the build itself is looked at again before the copy
                    return CopyFailed(STRAYS, 0.0, None, 0.0)
                return self.build_step(doc, ready, force)

        return run.run_tracked(doc, self.settings().state, step, self.now(), self.describe)

    def build_step(self, doc: Doc, ready: figure.FigureImport | None = None, force: bool = False) -> FinishedBuild:
        """One untracked build of doc, chosen by capability: latexmk for a document built from source (force: cold, no
        skip); for a document with an element map, its build command and then the import of what it left when the
        instance owner gave it one and no verified pair was handed in (figure.command_build; force: import even an
        unchanged pair), else the import of its map and PDF (figure.import_now, with ready when given); otherwise the
        render of its view-only PDF. force also has every page drawn again. A sealed run only ever imports."""
        if force:
            doc.drawn.forget()
        if doc.builds_from_source:
            return self.compile(doc, force)
        if doc.has_element_map:
            command = doc.build_command if ready is None and not self.sealed else None
            imported = (
                figure.import_now(doc, self.config(), ready)
                if command is None
                else figure.command_build(doc, self.config(), command, doc.paths.src, self.figure_looks, force)
            )
            if isinstance(imported, BuildOk):
                self.announce_figure_shown()
            return imported
        return pdf_document_service.render_pdf_doc(doc, self.config())

    def announce_figure_shown(self) -> None:
        """Tell the composition root (figure_shown) that pages.cur of a figure document now names a new build. The one
        place this is said: every import - startup, the watch, a rebuild call - is a tracked build_step, and no LaTeX
        build or view-only render comes through here. Called after the pages moved and before the build is recorded,
        so a reader that sees the build ok finds the files that follow it already refreshed. The hook only refreshes a
        file for readers, so its failure is printed to stderr and does not fail the import: the pages are on screen
        already."""
        try:
            self.figure_shown()
        except Exception:  # noqa: BLE001 — the import has landed; a failed refresh must not turn it into a failed build
            traceback.print_exc(file=sys.stderr)

    def watch_read(self, doc: Doc, *, first: bool, wait: float = 0.0) -> figure.FigureImport | None:
        """The verified pair the watch - or startup, first - should import for figure document doc, read under doc's
        build lock (figure.pending_import), or None: when its files did not change (figure.files_changed, which only
        reads and takes no lock), or when the lock is not free within `wait` seconds - a build is running, and it
        settles what it leaves itself. The settled signature is only ever written under that lock (an import, a
        deferral, a failed build command's rejection), so a deferral settled here never overwrites a rejection a build
        recorded while the files were being read (docs/adr/0059-figure-document-builds.md D6)."""
        dpi = self.settings().dpi
        if not figure.files_changed(doc, self.figure_looks, dpi, first=first):
            return None
        if not doc.lock.acquire(timeout=wait):
            return None
        try:
            return figure.pending_import(doc, self.figure_looks, dpi, first=first)
        finally:
            doc.lock.release()

    def import_figure(
        self, doc: Doc, ready: figure.FigureImport, wait: bool
    ) -> FinishedBuild | BuildStarted | BuildBusy:
        """Import a verified figure pair (watch_read) through the tracked build: now when wait, else on a daemon thread.
        BuildBusy when doc is already building; nothing was settled then, so the watch tries again on its next tick.
        The lock was let go between the read and now, so once it is held again figure.still_pending is asked, and the
        answer is BuildBusy without importing when the files moved since they were read or the settled signature is no
        longer the one read with them - an import, or a build command that failed and rejected what it left, ran in
        between (docs/adr/0059-figure-document-builds.md D6)."""

        def still() -> bool:
            """Whether ready is still the pair to import (figure.still_pending), asked once the lock is held."""
            return figure.still_pending(doc, ready, self.figure_looks)

        if wait:
            return run.build_now(doc, lambda: self.tracked(doc, ready), still)
        return run.build_in_background(doc, lambda: self.tracked(doc, ready), self.now(), self.describe, still)

    def command_due(self, doc: Doc) -> bool:
        """Whether doc is a figure document whose build command is due (figure.command_due against the commit checked
        out now, page_publication_service.checked_out_head, and the command configured now): what synchronization asks
        wherever it may see a new HEAD, and startup (docs/adr/0059-figure-document-builds.md D4). False for every other
        document, and in a sealed run."""
        command = doc.build_command
        if self.sealed or not doc.runs_build_command or command is None:
            return False
        return figure.command_due(doc, page_publication_service.checked_out_head(doc), command)

    def worth_building(self, doc: Doc) -> bool:
        """Whether a build of doc that nobody asked for may find anything new (FailedInputs.worth_building): what a
        round of the remote-main watch asks of a document built from source whose pages are behind the commit."""
        return self.failures.worth_building(doc)

    def build_all(self, doc: Doc, force: bool = False) -> FinishedBuild | BuildBusy:
        """Build now, or return busy when this document's build lock is held. force builds cold, never skipping."""
        return run.build_now(doc, lambda: self.tracked(doc, force=force))

    def build_async(self, doc: Doc, force: bool = False) -> BuildStarted | BuildBusy:
        """Start a tracked build on a daemon thread, or return busy. force builds cold, never skipping."""
        return run.build_in_background(doc, lambda: self.tracked(doc, force=force), self.now(), self.describe)

    def rebuild(
        self, doc: Doc, authority: PostAuthority, force: bool = False
    ) -> FinishedBuild | BuildBusy | ViewOnlyNoRebuild:
        """Refuse manual rebuild of a document that is not rebuildable; otherwise build now (force: POST
        /api/rebuild?force=1)."""
        require_authority(authority, self.authority_scope, "rebuild", document_authority_target(doc))
        self.rebuild_asked()
        return run.request_rebuild(doc, lambda d: self.build_all(d, force))

    def rebuild_async(
        self, doc: Doc, authority: PostAuthority, force: bool = False
    ) -> BuildStarted | BuildBusy | ViewOnlyNoRebuild:
        """Refuse manual rebuild of a document that is not rebuildable; otherwise start in the background (force as in
        rebuild)."""
        require_authority(authority, self.authority_scope, "rebuild", document_authority_target(doc))
        self.rebuild_asked()
        return run.request_rebuild(doc, lambda d: self.build_async(d, force))

    def hold(
        self, doc: Doc, authority: PostAuthority, name: str, days: float, holder: str = hold_store.ANONYMOUS
    ) -> datetime | None:
        """Hold build `name` of doc for `days` days on behalf of `holder` (0 releases that holder's share) and answer
        until when the build is held, None once no share is left (POST /api/hold, limn.builds.hold_store.set_hold). The
        caller has checked the name, the length and the holder; hold_store.HoldBuildGone when the build directory is not
        there under the holds lock. The hold records the requester's login, and the request counts as a real change."""
        require_authority(authority, self.authority_scope, "hold", document_authority_target(doc))
        by = authority.get("login")
        until = hold_store.set_hold(doc, name, days, by if isinstance(by, str) else "", holder=holder)
        changed()  # a real change: the handler records the requester, as after a rebuild
        return until

    def init_doc(self, doc: Doc, no_build: bool, wait: bool) -> FinishedBuild | BuildStarted | BuildBusy | BuildSkipped:
        """Check the publication before restoring history and starting a needed build, waiting only when requested.
        A manuscript, PDF or figure cannot inherit a different registration's pages under the same key. Its own pages
        stay on screen while it builds and when that build fails. A LaTeX document whose rc files or tools changed, or
        that an older Limn built with other switches, or a Typst one whose text did, is built with no_build too
        (page_validity.OutdatedPages).
        So is any document whose cropped pages an older Limn drew whole (page_validity.shows_whole_papers): what was
        recorded of them is forgotten, and this start's build, import or command draws them once more.
        A document with an element map first has what a build command's run cut short by the server stopping left rejected
        (figure.reject_interrupted_run, under its build lock when that is free; with no command configured now, its mark
        is dropped too). One with a build command then runs that command (and imports what it leaves) when
        run.command_due_at_startup says so - always without no_build, and with it when nothing is imported yet, the last
        build failed, or the command is due (command_due: a new commit, another command, or that cut-short run);
        otherwise it is imported only when watch_read (startup rules) finds its map and PDF changed or its page images
        missing, and the two agree - --no-build does not apply to that, as to a view-only PDF."""
        doc.dir.mkdir(parents=True, exist_ok=True)
        if doc.root:
            page_folder_store.migrate_pages(doc)
        shown: page_validity.StartupPages = page_validity.RegisteredPages()
        if doc.builds_from_source or doc.watches_files:
            shown = page_validity.check_startup_publication(
                doc, self.settings().state, figure_matches=figure.matches_registration
            )
        build_history_store.seed_builds(doc, self.settings().state)
        page_validity.restate_publication(doc, shown)
        redraw = (doc.builds_from_source or doc.watches_files) and page_validity.shows_whole_papers(doc, self.config())
        if redraw and not doc.has_element_map:
            page_validity.forget_drawing(doc)
        if redraw:
            doc.drawn.forget()
        # a lock held now is a build of doc already running, which rewrites the mark itself
        if doc.has_element_map and doc.lock.acquire(blocking=False):
            try:
                figure.reject_interrupted_run(doc, self.figure_looks, rerun=doc.runs_build_command)
                if redraw:
                    figure.forget_import(doc)
            finally:
                doc.lock.release()
        if doc.runs_build_command and run.command_due_at_startup(
            doc, no_build, self.settings().dpi, lambda: self.command_due(doc)
        ):
            return self.build_all(doc) if wait else self.build_async(doc)
        if doc.has_element_map:
            ready = self.watch_read(doc, first=True)
            return BuildSkipped() if ready is None else self.import_figure(doc, ready, wait)
        if not run.needs_build(
            doc, no_build and not redraw and not page_validity.must_build(shown), self.settings().dpi
        ):
            return BuildSkipped()
        return self.build_all(doc) if wait else self.build_async(doc)

    def watch_pdf_docs(self, stop: threading.Event, every: float = 3.0) -> None:
        """Every `every` seconds until this run's stop event is set, give each document whose files are watched one
        refresh_watched tick. An exception is printed and the watch goes on."""
        while not stop.wait(every):
            for doc in list(self.docs()):
                if doc.watches_files:
                    try:
                        self.refresh_watched(doc)
                    except Exception:  # noqa: BLE001 — the watch thread must never die
                        traceback.print_exc(file=sys.stderr)

    def watch_sources(
        self,
        stop: threading.Event,
        every: float = source_mtime_store.SRC_WATCH_EVERY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """The manuscript watch: until this run's stop event is set, give every document of the run a turn
        (watch_sources_round), a round starting `every` seconds after the one before it started - or at once when
        that round took longer - and the first one `every` seconds from now. clock times the rounds; it never goes
        back. The summaries of a poll read what the rounds measured instead of walking the manuscripts themselves
        (limn.builds.source_mtime_store.shown_src_mtime)."""
        wait = every
        while not stop.wait(wait):
            began = clock()
            self.watch_sources_round(stop)
            wait = max(0.0, every - (clock() - began))

    def watch_sources_round(self, stop: threading.Event) -> None:
        """One round of the manuscript watch: each document of the run gets its turn (limn.builds.source_mtime_store.
        watch_src_mtime), which measures the manuscript of a document a summary asked about lately and nothing else.
        The round ends early, between two documents, once stop is set. Nothing a round raises ends the watch: a turn
        that raises costs that document its turn, the run's settings or document list failing costs the round, and
        either is reported once per cause (a round comes every second; limn.platform.diagnostics). A document with a line
        map (Typst, HWP, Word) is also built when a file its pages were made from changed, or when its failed build is due again
        (FailedInputs.due). No lock is held between documents."""
        try:
            state, docs = self.settings().state, list(self.docs())
        except Exception as error:  # noqa: BLE001 — the watch thread must never die
            self._report_watch_failure("the run", error)
            return
        watch = source_mtime_store.WatchRound(self.watched_folders)
        for doc in docs:
            if stop.is_set():
                return
            try:
                if doc.has_line_map and not doc.lock.locked() and self._may_need_building(doc):
                    seen = mapped_build.mapped_signature(doc, state, watch.folders)
                    changed = self.watched_attempts.setdefault(doc.key, seen) != seen
                    if changed and not self._reaches_the_pages(doc):
                        self.watched_attempts[doc.key], changed = seen, False
                    if changed or self.failures.due(doc):
                        self.build_async(doc)
                if source_mtime_store.watch_src_mtime(doc, state, watch):
                    freshness_queries.watch_outdated(doc, page_validity.outdated)
            except Exception as error:  # noqa: BLE001 — the watch thread must never die
                self._report_watch_failure("document %s" % doc.key, error)

    def _may_need_building(self, doc: Doc) -> bool:
        """Whether the folder of a document with a line map has to be walked for a change this round. Not when the pages
        of a Typst document are made from files that are as they were: whatever else the walk found, nothing would be
        built. Its answer costs a look at those files, a walk one at every file there is, each second and for as long as
        the server runs. A HWP or Word document has no folder to walk."""
        return doc.numbers_paragraphs or doc.key not in self.watched_attempts or self._reaches_the_pages(doc)

    def _reaches_the_pages(self, doc: Doc) -> bool:
        """Can a change in the folder of a document with a line map have changed its pages? Not when all they were made
        from is as it was. What a failed build would have read is not known, so after one every change counts."""
        return (
            document_store.last_build_failed(doc)
            or page_validity.outdated(doc, document_store.cur_pages(doc)) is not False
        )

    def _report_watch_failure(self, what: str, error: Exception) -> None:
        """Say on standard error, once per kind of failure, that the manuscript watch could not measure `what`. The
        summaries then measure for themselves, as they do without a watch (limn.builds.source_mtime_store.shown_src_mtime)."""
        self.diagnostics.emit(
            "manuscript watch:%s:%s" % (what, type(error).__name__),
            lambda: "warning: manuscript watch failed for %s: %s: %s" % (what, type(error).__name__, error),
        )

    def refresh_for_close(self, doc: Doc, wait: float) -> figure.LocalPublication | None:
        """Run the waiting watch tick and verify a figure's local publication within the same budget.

        A tick may have had nothing to start or lost the start to the regular watch. Wait for the build lock again
        before reading the publication in either case. A view-only PDF still gets its redraw but no figure answer.
        """
        if doc.has_element_map and wait <= 0:
            return "unknown"
        deadline = time.monotonic() + wait
        self.refresh_watched_now(doc, wait)
        if not doc.has_element_map:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not doc.lock.acquire(timeout=remaining):
            return "unknown"
        try:
            if time.monotonic() >= deadline:
                return "unknown"
            return figure.local_publication(doc, self.figure_looks, deadline)
        finally:
            doc.lock.release()

    def refresh_watched_now(self, doc: Doc, wait: float) -> bool:
        """The watch tick for doc, waited for within `wait` seconds: first doc's build lock (an import or redraw the
        watch thread already started finishes first), then, when doc's files changed, the watch's own background
        import of its map and PDF (watch_read, import_figure) or redraw of its view-only PDF
        (pdf_document_service.refresh_pdf_doc), until it is done. True when an import or redraw this call started
        finished within `wait`; False when doc's files are not watched, nothing changed, or a build of doc is still
        running when the wait is over - that build goes on by itself and nothing is cancelled. An agent's close calls
        this through the sync service so the author's notice comes after the new pages (docs/handbook/api.md §닫을 때 사유
        남기기)."""
        deadline = time.monotonic() + wait

        def free() -> bool:
            """Whether doc's build lock came free before the deadline (it is not kept)."""
            if not doc.lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                return False
            doc.lock.release()
            return True

        if not doc.watches_files or not free():
            return False
        if doc.has_element_map:
            ready = self.watch_read(doc, first=False, wait=max(0.0, deadline - time.monotonic()))
            started = ready is not None and not isinstance(self.import_figure(doc, ready, wait=False), BuildBusy)
        else:
            started = pdf_document_service.refresh_pdf_doc(doc, self.build_async)
        return started and free()

    def refresh_watched(self, doc: Doc) -> bool:
        """One watch tick for doc. A document with an element map imports its map and PDF once they agree
        (watch_read) and otherwise builds nothing and records no failure; while it is building (its lock held) the tick
        looks at nothing - the running build settles its signature before it lets go of the lock, so the next free tick
        sees exactly what it left, and no file is read or hashed meanwhile. When its files changed, the tick reads them
        and settles a deferral under the lock (watch_read), so a build cannot start, write and fail in the middle of
        that read; the import then checks again under the lock that the pair is still the one to import (import_figure):
        what a failed command left is never imported. A view-only PDF re-renders when its file changed
        (pdf_document_service.refresh_pdf_doc). True when a build started; False for a document whose files are not
        watched, or a figure document that is building."""
        if not doc.watches_files:
            return False
        if doc.has_element_map:
            if doc.lock.locked():
                return False
            ready = self.watch_read(doc, first=False)
            return ready is not None and isinstance(self.import_figure(doc, ready, wait=False), BuildStarted)
        return pdf_document_service.refresh_pdf_doc(doc, self.build_async)
