"""Revision capability assembly."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from limn.platform.images import ASSET_POLICY, ASSET_RESOURCE_POLICY
from limn.revisions.answer import revision_failure_text
from limn.revisions.context import RevisionContext, RevisionJobs, ScopeCache, no_history_apart
from limn.revisions.engine_service import AskedEngine, no_engine_asked
from limn.revisions.needs import PinQuery
from limn.revisions.service import RevisionRequests
from limn.revisions.window_service import WindowCache
from limn.runtime.documents import Doc
from limn.web.routes import PathPolicy, PostDocRequest, PostDocRoute, RouteBundle


@dataclass(frozen=True)
class RevisionSubsystem:
    """Revision requests and their bound HTTP routes."""

    requests: RevisionRequests
    routes: RouteBundle


def assemble_revisions(
    *,
    timeout: Callable[[], int],
    pins: PinQuery,
    cache: Callable[[], ScopeCache],
    jobs: Callable[[], RevisionJobs],
    history_files: Callable[[Doc], tuple[Path, ...] | None],
    overlay: Callable[[Doc], Mapping[str, object] | None],
    history_apart: Callable[[Doc], tuple[Path, ...]] = no_history_apart,
    asked_engine: AskedEngine = no_engine_asked,
) -> RevisionSubsystem:
    """Bind revision resources and adapters while keeping failure rendering at its owner; the history windows are cached
    per assembly (one server run). history_files and overlay
    are the build owner's answers for a figure document - the files whose history its changes are, and the two builds
    the viewer lays one over the other - that the composition root injects (None for any other document).
    history_apart is the build owner's answer for a LaTeX document: the files in its folder that are another LaTeX
    document's alone, which its history leaves out; without it no file is left out. asked_engine is its answer
    for which TeX engine a manuscript asks for. pins is the
    pin owner's read for one pin of a document (limn.revisions.needs.PinQuery), injected the same way."""
    from limn.revisions.routes import POST_PATH, get, post

    windows = WindowCache()  # this run's history windows, read once per HEAD
    requests = RevisionRequests(
        lambda: RevisionContext(
            timeout(),
            pins,
            cache(),
            jobs(),
            revision_failure_text,
            history_files,
            overlay,
            windows,
            history_apart,
            asked_engine,
        )
    )

    def start(request: PostDocRequest) -> tuple[dict[str, object], int]:
        """Start a comparison PDF for the guarded request."""
        return post(request.query, request.body, request.doc, requests, request.actor)

    routes = RouteBundle(
        policies={"/api/revision-asset": PathPolicy(ASSET_POLICY, ASSET_RESOURCE_POLICY)},
        get=(lambda request: get(request.path, request.query, request.doc, requests),),
        post_documents=(PostDocRoute(POST_PATH, start),),
    )
    return RevisionSubsystem(requests, routes)
