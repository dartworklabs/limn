"""Per-instance revision requests using the established comparison jobs and cache."""

from collections.abc import Callable
from typing import Any

from limn.revisions import core as revisions, jobs
from limn.revisions.core import (
    CommitNotRecent,
    DiffRefusal,
    HistoryPage,
    PdfRefusal,
    RangeRefusal,
    StartRefusal,
    StatusRefusal,
)
from limn.revisions.image_service import ImageRead
from limn.runtime.documents import Doc, document_authority_target
from limn.security.access import AuthorityScope, PostAuthority, require_authority


class RevisionRequests:
    """Connect revision operations to this server's live request context."""

    def __init__(self, context: Callable[[], revisions.RevisionContext]) -> None:
        """Read the current instance settings and caches for each request."""
        self.context = context

    @property
    def authority_scope(self) -> AuthorityScope:
        """Bind comparison requests to this service's current job and cache resources."""
        context = self.context()
        return AuthorityScope(self, "", (context.jobs, context.cache))

    def history(
        self, doc: Doc, page: HistoryPage | None = None, images: bool = False
    ) -> revisions.Json | CommitNotRecent:
        """List this document's commits: the recent ones, or one page of its history window (page; CommitNotRecent for
        a before outside it). A figure document's list covers the files its current build's map names
        (RevisionBuildQueries.history_files), and its answer adds `overlay`, the two builds the viewer lays one over
        the other - present even when the folder has no Git history. Any other document's unpaged answer keeps its two
        keys. A LaTeX document's list leaves out the commits that changed only another LaTeX document's main file
        (RevisionContext.history_apart)."""
        context = self.context()
        window = revisions.ImageWindow(context.windows, doc) if images and doc.kind == "markdown" else None
        out = revisions.revision_history(
            doc, context.history_files(doc), page, window or context.windows, context.history_apart(doc)
        )
        if isinstance(out, CommitNotRecent):
            return out
        if window is not None and window.images.limited:
            out["images_limited"] = True
        overlay = context.overlay(doc)
        if overlay is not None:
            out["overlay"] = overlay
        return out

    def diff(
        self, doc: Doc, commit: str, pin: int | None = None, base: str | None = None, images: bool = False
    ) -> dict[str, Any] | DiffRefusal | RangeRefusal:
        """Read the source changes between a commit and its parent, or from base to the commit (a range), scoped like
        history()."""
        context = self.context()
        return revisions.revision_diff(
            doc,
            commit,
            pin,
            context,
            context.history_files(doc),
            base,
            context.history_apart(doc),
            revisions.ImageWindow(context.windows, doc) if images and doc.kind == "markdown" else None,
        )

    def pin_diff(self, doc: Doc, pin: int, images: bool = False) -> revisions.Json | DiffRefusal | RangeRefusal:
        """Read the source changes of the commit the pin's close reference names, scoped like history() and to the pin."""
        context = self.context()
        return revisions.pin_diff(
            doc,
            pin,
            context,
            context.history_files(doc),
            context.history_apart(doc),
            revisions.ImageWindow(context.windows, doc) if images and doc.kind == "markdown" else None,
        )

    def sources(
        self, doc: Doc, commit: str, base: str | None = None, images: bool = False
    ) -> revisions.Json | DiffRefusal | RangeRefusal:
        """The file of a document the browser draws (a Markdown or a text document) on the two sides of a commit, or of
        the range from base. Any other document has no such sides: it answers as a document without them, as a figure
        document's comparison PDF routes do (CommitNotRecent)."""
        context = self.context()
        files = context.history_files(doc)
        if not doc.renders_in_browser or not files:
            return CommitNotRecent()
        window = revisions.ImageWindow(context.windows, doc) if images and doc.kind == "markdown" else None
        return revisions.revision_sources(doc, commit, base, files, window or context.windows)

    def asset(
        self, doc: Doc, commit: str, base: str | None, side: str, ref: int
    ) -> ImageRead | DiffRefusal | RangeRefusal:
        """Only a registered Markdown document can authorize a Git picture by ordinal."""
        context = self.context()
        files = context.history_files(doc)
        if doc.kind != "markdown" or not files:
            return CommitNotRecent()
        return revisions.revision_asset(
            doc, commit, base, files, revisions.ImageWindow(context.windows, doc), side, ref
        )

    def status(
        self, doc: Doc, commit: str, pin: int | None = None, base: str | None = None
    ) -> dict[str, Any] | StatusRefusal | RangeRefusal:
        """Read a comparison job or cached PDF state (of the range from base when given)."""
        context = self.context()
        return jobs.revision_status(doc, commit, pin, context, base, context.history_apart(doc))

    def start(
        self, doc: Doc, commit: str, pin: int | None = None, *, authority: PostAuthority, base: str | None = None
    ) -> dict[str, Any] | StartRefusal | RangeRefusal:
        """Start a comparison PDF job (of the range from base when given) using this instance's slots and cache."""
        context = self.context()
        require_authority(
            authority,
            AuthorityScope(self, "", (context.jobs, context.cache)),
            "revision-build",
            document_authority_target(doc),
        )
        return jobs.revision_start(doc, commit, pin, context, base, context.history_apart(doc))

    def pdf(
        self, doc: Doc, commit: str, pin: int | None = None, base: str | None = None
    ) -> bytes | PdfRefusal | RangeRefusal:
        """Read the comparison PDF (of the range from base when given), or return the existing refusal outcome."""
        context = self.context()
        return jobs.revision_pdf(doc, commit, pin, context, base, context.history_apart(doc))
