"""Shared build outcome values without artifact, clock, or persistence dependencies."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeAlias, TypedDict, get_args

# The build state's "state" (GET /api/build, builds.json `last.state`): no build yet, a build running, or how the last
# one finished. The viewer's chip and error panel read the same names.
BuildState: TypeAlias = Literal["idle", "running", "ok", "ok_errors", "fail"]
BUILD_STATES: tuple[BuildState, ...] = get_args(BuildState)
FinishedState: TypeAlias = Literal["ok", "ok_errors", "fail"]
Json: TypeAlias = dict[str, object]

INCH_M = 0.0254  # metres in an inch: a PNG's pHYs chunk says how many of its pixels lie in a metre


class LatexError(TypedDict):
    """One error of a LaTeX or Typst manuscript: the line to change and the tool's words, which begin with "<file>: "
    when the line is not the main file's (limn.builds.mistake_parse)."""

    line: int | None
    msg: str


# ---------------------------------------------------------------- Build outcomes
#
# A build ends in one of these values; nothing here writes their JSON or their failure texts. The HTTP answer of POST
# /api/rebuild is written once, at the build feature edge (limn.builds.answer.rebuild_answer), and a failure's log text comes from
# the web layer's table (limn.web.errors.BUILD_FAILURES) through the `describe` function the composition root passes
# to the calls that record a finished build. Where a field is "None: no key", the answer leaves that key out - the
# answer has always carried only what the build got as far as.

# Why a build failed; each kind has one text in limn.web.errors.BUILD_FAILURES. The narrower kinds are what each
# failure type can carry (tests pin that together they are every kind but "copy", which is CopyFailed's own).
BuildFailureKind: TypeAlias = Literal[
    "copy",
    "timeout",
    "no_pdf",
    "no_synctex",
    "render",
    "pdf_copy",
    "pdf_missing",
    "figure_unready",
    "typst",
    "hwp",
    "word",
    "figure_build",
    "crashed",
    "worker_crashed",
]
# The compilers that write a line map name their build phase and their failure alike.
LineMapPhase: TypeAlias = Literal["typst", "hwp", "word"]
RenderFailureKind: TypeAlias = Literal["render", "pdf_copy"]
# figure_unready is also an AbortKind: a figure document's build command can run and still leave a map and a PDF that
# do not agree, a failure that carries the command's output; an import asked for outside the watch aborts with it.
OutputFailureKind: TypeAlias = Literal[
    "timeout", "no_pdf", "no_synctex", "render", "pdf_copy", "typst", "hwp", "word", "figure_build", "figure_unready"
]
AbortKind: TypeAlias = Literal["pdf_missing", "figure_unready", "crashed", "worker_crashed"]


@dataclass(frozen=True)
class BuildOk:
    """A build that made new page images with no LaTeX error.

    log is latexmk's last lines ("" for a view-only render); pull is the --git-pull record (None: no pull ran, no key);
    src_mtime the manuscript mtime it compiled (None for a view-only document, no key); src_hash the fingerprint of
    what it compiled (None when it could not be read); head the short commit, build the new page directory's name,
    pages how many page images it holds."""

    log: str
    elapsed_s: float
    pull: Json | None
    src_mtime: float | None
    src_hash: str | None
    head: str
    build: str
    pages: int


@dataclass(frozen=True)
class BuildOkWithErrors:
    """A LaTeX build that made new page images although TeX or the bibliography's tool found errors (at most five).
    The other fields are BuildOk's."""

    errors: list[LatexError]
    log: str
    elapsed_s: float
    pull: Json | None
    src_mtime: float
    src_hash: str | None
    head: str
    build: str
    pages: int


@dataclass(frozen=True)
class BuildUnchanged:
    """A LaTeX rebuild whose manuscript copy has the fingerprint and recipe of the build on screen, after an ok build:
    it ran neither latexmk nor a render, made no page directory and is not counted (no new seq). Its state is "ok".
    A rebuild whose latexmk found nothing to do for this document, though a file beside it changed, ends the same way.
    A figure document's build command that left the map and PDF of the build on screen ends the same way (no render).
    pull and src_mtime as in BuildOk (src_mtime becomes the kept build's baseline); src_hash the copy's
    fingerprint, which the kept build shares unless only files it does not read changed; head the commit now checked out; build the page directory kept on screen; pages its
    page images."""

    elapsed_s: float
    pull: Json | None
    src_mtime: float
    src_hash: str
    head: str
    build: str
    pages: int


STRAYS = "원고 폴더가 다른 곳을 가리키는 링크로 바뀌어 빌드하지 않았습니다."


@dataclass(frozen=True)
class CopyFailed:
    """The manuscript copy could not be trusted (limn.builds.manuscript_copy_service.ManuscriptCopyError, its text in
    error), so nothing was compiled. pull and src_mtime as in BuildOk; no fingerprint was taken."""

    error: str
    elapsed_s: float
    pull: Json | None
    src_mtime: float


@dataclass(frozen=True)
class BuildFailed:
    """The build ran but left no new page images: latexmk timed out, made no fresh PDF or no SyncTeX file, or the
    pages could not be rendered or stored; or a figure document's build command failed (figure_build: it exited
    non-zero, could not start or is no longer a runnable file of the tree), ran out of time (timeout) or left a map and
    a PDF that do not agree (figure_unready). detail fills the kind's text (the OSError of pdf_copy, the exit status of
    figure_build, the deferral of figure_unready, else ""); output is latexmk's or the build command's last lines,
    appended after the text (None for a render that ran neither). errors, pull, src_mtime and src_hash as in BuildOk and
    BuildOkWithErrors."""

    kind: OutputFailureKind
    detail: str
    output: str | None
    errors: list[LatexError]
    elapsed_s: float
    pull: Json | None
    src_mtime: float | None
    src_hash: str | None


@dataclass(frozen=True)
class BuildAborted:
    """The build stopped before it measured anything: a view-only document's PDF is missing (detail: its path), a
    figure document's map and PDF do not agree when a tracked build is asked to import them (figure_unready; detail:
    the reason and its detail - the watch never gets here, it waits instead), or the build died of an unexpected
    exception (detail: its repr) - in the tracked build (crashed) or in the background worker around it
    (worker_crashed). Reported with elapsed_s 0.0."""

    kind: AbortKind
    detail: str


FailedBuild: TypeAlias = CopyFailed | BuildFailed | BuildAborted
FinishedBuild: TypeAlias = BuildOk | BuildOkWithErrors | BuildUnchanged | FailedBuild
# The text of a failed build's log (limn.web.errors.build_failure_log), passed in by the composition root.
Describe: TypeAlias = Callable[[FailedBuild], str]


@dataclass(frozen=True)
class BuildBusy:
    """The document is already building (its build lock is held); nothing was started."""


@dataclass(frozen=True)
class BuildStarted:
    """A background build of the document was started; its state is running."""


# The kinds of document a rebuild request can be refused for: what the viewer shows of them follows their files by itself.
FollowsItsFiles: TypeAlias = Literal["pdf", "figure", "markdown", "text"]


@dataclass(frozen=True)
class ViewOnlyNoRebuild:
    """A rebuild asked of a document that is not rebuildable (request_rebuild) - a view-only PDF, a figure document
    without a build command, or a document the browser draws from its source: there is nothing to run, and what the
    viewer shows follows the document's files by itself. key and kind name the document for the refusal."""

    key: str
    kind: FollowsItsFiles


@dataclass(frozen=True)
class BuildSkipped:
    """Startup found the document's page images current, so it did not build."""


@dataclass(frozen=True)
class PagesDrawn:
    """How far a render has got: done page images written of the total pages pdfinfo counted in the PDF.

    The one measure of a build's progress (docs/handbook/build-sync.md §진행 폴링): pages finish in any order on the
    parallel pdftoppm pool, and done counts finished pages, so it only grows. Made only with plain integers (not bool)
    where total > 0 and 0 <= done <= total; anything else raises ValueError, so no answer carries a share outside 0..1."""

    done: int
    total: int

    def __post_init__(self) -> None:
        """Refuse a count that is not a share of a PDF with pages."""
        if (
            type(self.done) is not int
            or type(self.total) is not int
            or not (self.total > 0 and 0 <= self.done <= self.total)
        ):
            raise ValueError("not a page count: %r of %r" % (self.done, self.total))


@dataclass(frozen=True)
class PagesNotRendered:
    """render_pages made no page directory: pdftoppm failed (render), or the PDF and its companions could not be
    copied next to the pages (pdf_copy; detail is the OSError)."""

    kind: RenderFailureKind
    detail: str
