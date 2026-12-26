"""Public build reads, commands, and capability assembly."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from limn.builds import document_store, run
from limn.builds.answer import build_failure_log
from limn.builds.cold_recipe import asked_engine
from limn.builds.contracts import (
    DocumentBuildQueries,
    EntryMarkComputation,
    MarkBoxes,
    MarkComputation,
    PinBuildQueries,
    RevisionBuildQueries,
)
from limn.builds.document_store import BuildStateHolder
from limn.builds.engine_ask_parse import EngineName
from limn.builds.figure import LocalPublication
from limn.builds.mark_store import RangeBoxCache
from limn.builds.page_folder_store import PageFolderCache
from limn.builds.page_publication_service import Checkout
from limn.builds.page_validity import outdated
from limn.builds.published_maps import BuildMapCache
from limn.builds.queries import BuildQueries, no_entry_marks, no_marks
from limn.builds.service import BuildRequests
from limn.builds.values import (
    BuildBusy,
    BuildSkipped,
    BuildStarted,
    Describe,
    FailedBuild,
    FinishedBuild,
    ViewOnlyNoRebuild,
)
from limn.runtime.config import RunConfig
from limn.runtime.documents import Doc
from limn.runtime.startup import StartupRefused
from limn.security.access import AuthorityScope, PostAuthority

if TYPE_CHECKING:
    from limn.web.routes import RouteBundle

Json = dict[str, Any]


@dataclass(frozen=True)
class BuildInitialization:
    """Startup facts without compiler failures or artifact internals crossing into composition."""

    started: bool
    refusal: StartupRefused | None = None


@dataclass(frozen=True)
class BuildCommands:
    """Mutation and lifecycle operations owned by the builds capability."""

    _requests: BuildRequests

    @property
    def authority_scope(self) -> AuthorityScope:
        """Return the authority scope bound by the underlying build service."""
        return self._requests.authority_scope

    def rebuild(
        self, doc: Doc, authority: PostAuthority, force: bool = False
    ) -> FinishedBuild | BuildBusy | ViewOnlyNoRebuild:
        """Run a synchronous authorized rebuild; force builds cold and never answers unchanged."""
        return self._requests.rebuild(doc, authority, force)

    def rebuild_async(
        self, doc: Doc, authority: PostAuthority, force: bool = False
    ) -> BuildStarted | BuildBusy | ViewOnlyNoRebuild:
        """Start an asynchronous authorized rebuild; force as in rebuild."""
        return self._requests.rebuild_async(doc, authority, force)

    def build_async(self, doc: Doc) -> BuildStarted | BuildBusy:
        """Start an internal asynchronous build."""
        return self._requests.build_async(doc)

    def command_due(self, doc: Doc) -> bool:
        """Whether doc is a figure document whose build command is due (BuildRequests.command_due)."""
        return self._requests.command_due(doc)

    def worth_building(self, doc: Doc) -> bool:
        """Whether a build of doc that nobody asked for may find anything new (BuildRequests.worth_building)."""
        return self._requests.worth_building(doc)

    def initialize(self, doc: Doc, no_build: bool, wait: bool) -> BuildInitialization:
        """Restore and, when needed, build one document during startup. A failed build refuses the start only when
        the document has no pages to show; beside its last pages the failure is a build state (GET /api/build), and its
        log goes to standard error for whoever started the server in a terminal. Pages in the unversioned folder of the
        oldest layout name no manuscript (page_validity.check_startup_publication), so they are no reason to start. Only
        a waited-for build fails here."""
        result = self._requests.init_doc(doc, no_build, wait)
        refusal = None
        if isinstance(result, FailedBuild):
            log = build_failure_log(result)
            named = document_store.cur_pages(doc).name != "pages"
            if named and run.has_pages(doc, self._requests.settings().dpi):
                print("warning: the startup build failed; showing the pages of the last build\n" + log, file=sys.stderr)
            else:
                refusal = StartupRefused("Build failed:\n" + log)
        return BuildInitialization(not isinstance(result, BuildSkipped), refusal)

    def watch(self, stop: threading.Event, every: float = 3.0) -> None:
        """Watch file-backed documents until ``stop`` is set."""
        self._requests.watch_pdf_docs(stop, every)

    def watch_sources(self, stop: threading.Event) -> None:
        """Measure the manuscripts the document summaries ask about until ``stop`` is set (BuildRequests.
        watch_sources). It only reads."""
        self._requests.watch_sources(stop)

    def refresh_now(self, doc: Doc, wait: float) -> LocalPublication | None:
        """Refresh within the close's remaining budget and report local publication for figures only."""
        return self._requests.refresh_for_close(doc, wait)


@dataclass(frozen=True)
class BuildSubsystem:
    """The build capability values used by composition."""

    documents: DocumentBuildQueries
    pins: PinBuildQueries
    revisions: RevisionBuildQueries
    last_failed: Callable[[BuildStateHolder], bool]
    published_head: Callable[[Doc], str]
    commands: BuildCommands
    routes: RouteBundle
    startup: Callable[[Doc, bool, bool], BuildInitialization]
    # Where a line range of one document prints on the build it has on screen, behind this run's mark cache; None for
    # a document nothing could print a mark for (BuildQueries.boxes). The composition root hands it to the pin
    # consumer, which declares its shape as limn.pins.needs.DocumentBoxes.
    # The second argument is the time.monotonic() after which it measures nothing more, None for as long as it takes.
    boxes: Callable[[Doc, float | None], MarkBoxes | None] = lambda doc, by: None
    # How often the marks some list went without were all measured since (MarkBacklog.rounds). The composition root
    # hands it to the pin consumer, whose polled token changes with it.
    mark_rounds: Callable[[], int] = lambda: 0
    # The manuscript files the build a document has on screen is known to have read, as POSIX paths below its build
    # root (BuildQueries.source_reads). The composition root hands it to the document selector, which tells LaTeX
    # documents on one folder apart by it (limn.runtime.documents.BuildReads).
    source_reads: Callable[[Doc], frozenset[str]] = lambda doc: frozenset()
    # Which TeX engine a manuscript asks for by the text of its main file and of its latexmkrc
    # (cold_recipe.asked_engine). The composition root hands it to the comparison of two commits, which declares its
    # shape as AskedEngine.
    asked_engine: Callable[[str, str], EngineName | None] = asked_engine


def assemble_builds(
    settings: Callable[[], RunConfig],
    pull: Checkout,
    docs: Callable[[], Sequence[Doc]],
    now: Callable[[], str],
    describe: Describe = build_failure_log,
    header_text: Callable[[object], str] = str,
    requests: BuildRequests | None = None,
    *,
    maps: BuildMapCache | Callable[[], BuildMapCache] | None = None,
    pages: PageFolderCache | Callable[[], PageFolderCache] | None = None,
    figure_shown: Callable[[], None] = lambda: None,
    marks: MarkComputation = no_marks,
    entry_marks: EntryMarkComputation = no_entry_marks,
    remember_geometry: Callable[[Path, bytes], None] | None = None,
    rebuild_asked: Callable[[], None] = lambda: None,
) -> BuildSubsystem:
    """Assemble build reads, commands, routes, and startup without import-time adapters.

    marks is the forward SyncTeX pass itself, which the pin consumer owns and the composition root injects
    (limn.pins.location.resolve.range_boxes, the same binding POST /api/pick and GET /api/snippet use, so the three
    paths cannot draw different boxes for the same lines). Without it no answer carries a mark. entry_marks is the same
    for an entry of a .bib, whose lines SyncTeX does not know (limn.pins.location.resolve.entry_marks). The cache the
    answers are kept in is this run's and is made here, beside the parsed maps. pages is what the run keeps of the page
    folders on screen (PageFolderCache): the composition root hands in the run's own, as it does maps; without it
    the queries keep one of their own. rebuild_asked is told of every rebuild somebody asks for (BuildRequests)."""
    from limn.builds.routes import HOLD_PATH, POST_PATH, get, post, post_hold
    from limn.web.routes import PostDocRoute, RouteBundle

    commands = BuildCommands(
        requests or BuildRequests(settings, pull, docs, now, describe, figure_shown, remember_geometry, rebuild_asked)
    )
    routes = RouteBundle(
        get=(lambda request: get(request.path, request.query, request.doc, header_text),),
        post_documents=(
            PostDocRoute(
                POST_PATH,
                lambda request: post(request.query, request.body, request.doc, commands._requests, request.actor),
            ),
            PostDocRoute(
                HOLD_PATH,
                lambda request: post_hold(
                    request.query, request.body, request.doc, commands._requests, request.actor, header_text
                ),
            ),
        ),
    )
    owned_maps = maps or BuildMapCache()
    owned_marks = RangeBoxCache()
    owned_pages = pages or PageFolderCache()
    queries = BuildQueries(
        lambda: owned_maps() if callable(owned_maps) else owned_maps,
        lambda: owned_marks,
        marks,
        lambda: owned_pages() if callable(owned_pages) else owned_pages,
        compute_entry_marks=entry_marks,
        judge=outdated,
    )
    return BuildSubsystem(
        queries.documents(),
        queries.pins(),
        queries.revisions(lambda: settings().dpi),
        document_store.last_build_failed,
        queries.published_head,
        commands,
        routes,
        commands.initialize,
        lambda doc, by: queries.boxes(doc, settings().dpi, by),
        queries.backlog.rounds,
        queries.source_reads,
    )
