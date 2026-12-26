"""Revision result types, scoped git history and source diff for one document.

Git reads use bounded subprocess calls; the comparison snapshot and PDF live in execution.py,
and the cache and worker lifecycle live in jobs.py. Request settings arrive through RevisionContext.
"""

import contextlib
import hashlib
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, Protocol, TypeAlias, final

from limn.platform.files import NO_STATE_NAMES, StateNames, state_names
from limn.platform.git import GIT_TIMEOUT, git, git_command, git_env, open_git, run_git
from limn.platform.line_diff import changed_stretches
from limn.platform.paragraph_parts import Unreadable
from limn.platform.text import same_name, split_lines, split_lines_with_ends
from limn.revisions.engine_service import AskedEngine, EngineName, engine_of_commit, no_engine_asked
from limn.revisions.image_service import ImageRead, ImageReads, MissingImage
from limn.revisions.needs import PinChange, PinProjection, PinQuery
from limn.revisions.paragraph_service import ParagraphsAt, Unread, paragraphs_at, unread_json
from limn.revisions.scope import (
    REVISION_DIFF_MAX as scope_REVISION_DIFF_MAX,
    Block as scope_Block,
    FileChange,
    PinNotInDoc,
    PinScope,
    RepoRange,
    ScopeItem,
    ScopeMeta,
    ScopeRefusal,
    git_lines,
    parse_raw_entries,
    parse_u0_blocks,
    pin_scope,
    scope_meta,
    scope_payload,
    scoped_patch,
)
from limn.revisions.side_service import FileAt, FileTooLarge, NotAFile, NotRead, NotThere, file_at
from limn.runtime.documents import Doc, RunPaths

if TYPE_CHECKING:
    from limn.revisions.jobs import RunningComparison

Record: TypeAlias = Mapping[str, Any]
Json: TypeAlias = dict[str, Any]

# A whole object id: 40 hexadecimal digits, or 64 in a repository made with --object-format=sha256.
REVISION_ID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
SCOPE_FILES_MAX = 60  # a commit touching more manuscript files than this stays a whole-commit view
SCOPE_BYTES_MAX = 16 * 1024 * 1024  # both sides of every changed file together
SCOPE_CACHE_KEEP = 32  # entries: counts, block key and the two patches, each cut at REVISION_DIFF_MAX + 1 bytes
SCOPE_SLOTS = 2  # scope computations (cache misses) reading git at once; more wait, then show whole
SCOPE_SECONDS_MAX = 60  # reading one commit's files for scoping, all git calls together
# v2: latexdiff marks inside the document's own text commands (issue #162). v3: a bibliography builds in the sandbox, and
# a cached failure of a pin's comparison, which a POST does not retry, goes with it. v4: a snapshot leaves out every file
# under a dot-named part (limn.revisions.execution.parse_ls_tree_row), so a PDF an older snapshot built is never served.
# v5: an \input latexdiff finds no file for is left to TeX, so a pin's cached diff_failed over one goes.
# v6: no mark is printed as text in a program listing, and a change without a mark is named.
# v7: a manuscript with errors or missing \include files of its own is compared, which a pin's cached failure would hide.
# v8: a manuscript that needs XeLaTeX is compared with it, which a pin's cached failure would hide.
REVISION_CACHE_VERSION = "latex-pdf-v8"
# The engines a comparison may be made with. LuaLaTeX is none: it runs the manuscript's Lua (docs/adr/0118).
ComparisonEngine: TypeAlias = Literal["pdflatex", "xelatex"]
REVISION_FILES_MAX = 4000
REVISION_TREE_MAX = 256 * 1024 * 1024
REVISION_FILE_MAX = 64 * 1024 * 1024
REVISION_PDF_MAX = 32 * 1024 * 1024
REVISION_CACHE_KEEP = 6
REVISION_SCOPED_KEEP = 6  # pin-scoped comparisons, counted apart so they never evict whole-commit ones
SCOPED_MARK = "scoped"  # empty file in a pin-scoped comparison's cache folder
REVISION_RANGED_KEEP = 4  # comparisons of a range (issue #188), counted apart so they never evict single-commit ones
RANGED_MARK = "ranged"  # empty file in a ranged comparison's cache folder
REVISION_CACHE_TTL = 24 * 3600
# per-request fields; never stored in a (shared) status. merge_base: a range whose base was on another line (#188)
SCOPE_META = ("scope", "pin", "source", "hunks", "other", "merge_base")
HISTORY_PATHS_MAX = 200  # files a figure document's history names one by one; a document with more has none
REVISION_ANSWERS_KEEP = 64  # answers about unlisted commits and close references kept with one history window
REVISION_RECENT = 12  # rows of GET /api/revisions without paging; a pin's close_ref is resolved among these
# Merges asked about for one close reference, the newest that hold its number: a tracker's number can be in the name of
# every branch, and each merge is up to five git calls. As many as the rows a number may find (REVISION_RECENT); the
# subject GitHub gives a pull request's own merge is asked about first and is hardly ever in a second one.
REVISION_MERGES_TRIED = 12
REVISION_HISTORY_MAX = 500  # the history window: the commits a request may name (issue #188, ADR-0014)
REVISION_PAGE_MAX = 50  # rows of one page of GET /api/revisions?limit=
HISTORY_ROWS_MAX = 16 * 1024 * 1024  # bytes of `git log` read for the rows of one history window
RANGE_FILES_MAX = 2 * 1024 * 1024  # bytes of `git diff --numstat -z` read for a range's file list
MERGE_SUBJECTS_MAX = 4 * 1024 * 1024  # bytes of `git log` read for the subjects of the newest merges
FOLDER_FILES_MAX = 2 * 1024 * 1024  # bytes of `git ls-tree` read for one side of a comparison, as for its snapshot
STATE_FOLDER_FILES_MAX = 16 * 1024 * 1024  # bytes of file names read for the names of a committed state folder
READABLE_FILES_MAX = 16 * 1024 * 1024  # bytes of object ids read for the folders of a whole history window
# What a TeX build reads only when something names it: finished PDFs and pictures. A build root past the limits has those no
# other file names stand as blank files (execution.revision_snapshot) - a manuscript folder that keeps its past comparison
# PDFs holds 350 MB of them beside 6 MB it builds from.
REVISION_NAMED_FILES = frozenset(
    (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps", ".mps", ".svg", ".gif", ".tif", ".tiff", ".webp")
)


class RevisionDoc(Protocol):
    """A document as the revision services read it (server.Doc)."""

    @property
    def key(self) -> str:
        """The document key; a pin belongs to one document."""
        ...

    @property
    def shows_revisions(self) -> bool:
        """Whether it has a manuscript history to show (limn.runtime.documents.Doc.shows_revisions); a view-only PDF has none."""
        ...

    @property
    def builds_from_source(self) -> bool:
        """Whether latexmk builds it (limn.runtime.documents.Doc.builds_from_source): only such a document has a
        comparison PDF; a figure document's changes are its pages overlaid in the viewer, a Markdown or text document's
        its source diff alone."""
        ...

    @property
    def numbers_paragraphs(self) -> bool:
        """Whether its lines are the paragraphs of a HWP or Word file (limn.runtime.documents.Doc.numbers_paragraphs): its
        changes are compared through them (paragraph_change), and it has no comparison PDF though a build draws it."""
        ...

    @property
    def src(self) -> Path:
        """The build root - the folder copied for a build, and the root of a comparison's snapshots."""
        ...

    @property
    def main(self) -> Path:
        """The main .tex; its folder scopes the history."""
        ...

    @property
    def registered_src(self) -> Path:
        """src as the run registered it (limn.runtime.documents.Doc.registered_src): resolved at startup, never again."""
        ...

    @property
    def registered_main(self) -> Path:
        """main as the run registered it (limn.runtime.documents.Doc.registered_main): resolved at startup, never
        again."""
        ...

    @property
    def registered_manuscript(self) -> Path:
        """The manuscript root as the run registered it (limn.runtime.documents.Doc.registered_manuscript): resolved at
        startup, never again; dot-named parts are judged below it (dot_named_document)."""
        ...

    @property
    def paths(self) -> RunPaths:
        """The instance's run paths; its state folder is never the manuscript, inside it either (state_folders)."""
        ...

    @property
    def dir(self) -> Path:
        """The document's state folder; comparisons are cached under its revisions/."""
        ...


# ---------------------------------------------------------------- outcomes


@dataclass(frozen=True)
class NoHistory:
    """The document has no manuscript history to show: a view-only PDF, a main file outside its build root, or a
    folder outside any git repository."""


@dataclass(frozen=True)
class TooManyFiles(NoHistory):
    """A document with more history files than HISTORY_PATHS_MAX (a figure document whose map names that many): it has
    no history, source diff or comparison, as one without history has none, and its answers say why. Its files are
    never named by their folder instead, which holds files that are not the document's (SECURITY.md)."""


@dataclass(frozen=True)
class HistoryUnread(NoHistory):
    """The document lies in a repository whose history git did not list, so nobody can say which commits it has: never
    answered as a history without commits. Each way it happens is a type of its own below, for the remedy differs."""


@dataclass(frozen=True)
class RepositoryUnreadable(HistoryUnread):
    """git does not open the repository at all: another account owns it, its configuration is broken, or git itself does
    not start."""


@dataclass(frozen=True)
class HistoryDamaged(HistoryUnread):
    """git opens the repository and fails over a commit or a folder of its history: an object is missing or damaged."""


@dataclass(frozen=True)
class HistoryNotFetched(HistoryUnread):
    """The repository is a partial clone without the folders of its past commits, and an HTTP read fetches nothing."""


@dataclass(frozen=True)
class HistoryTooSlow(HistoryUnread):
    """git did not list the history within GIT_TIMEOUT seconds."""


# The reason each answer about a history that was not read gives (api.md §변경 보기와 비교 PDF).
UNREAD_REASONS: Mapping[type[HistoryUnread], str] = {
    RepositoryUnreadable: "repository_unreadable",
    HistoryDamaged: "history_unreadable",
    HistoryNotFetched: "history_not_fetched",
    HistoryTooSlow: "history_timeout",
}


@dataclass(frozen=True)
class CommitNotRecent:
    """The commit (or a range's base) is not in the document's history window (revision_window) - arbitrary objects
    and other documents' history are never read."""


@dataclass(frozen=True)
class DiffFailed:
    """git could not show the commit (it exited with an error)."""


@dataclass(frozen=True)
class DiffUnavailable:
    """git could not be started, or did not finish showing the commit in time."""


@dataclass(frozen=True)
class NotInRepo:
    """The document's build root or main file does not lie inside the repository - or its build root not inside the
    manuscript root -, so no snapshot can be taken."""


@dataclass(frozen=True)
class NoParent:
    """The commit is the repository's first: there is no earlier manuscript to compare with."""


@dataclass(frozen=True)
class UnsafeCache:
    """The comparison cache folder (or a job's folder in it) is a symlink; it is never followed."""


@dataclass(frozen=True)
class AllSlotsBusy:
    """Both comparison build slots of the process are taken."""


@dataclass(frozen=True)
class DocumentBusy:
    """Another process sharing this state folder is building this document's comparison (its lock file is held)."""


@dataclass(frozen=True)
class RevisionNotReady:
    """No finished comparison PDF for this commit (and pin) is in the cache: never built, still running, failed or
    expired."""


@dataclass(frozen=True)
class RevisionPdfMissing:
    """The cache says the comparison is ready, but its PDF could not be read."""


@dataclass(frozen=True)
class BaseAfterHead:
    """The range's base is a descendant of its commit (newer than the head): the server never swaps the two ends."""


@dataclass(frozen=True)
class NoMergeBase:
    """The range's base is not an ancestor of its commit and the two have no common ancestor to compare from."""


@dataclass(frozen=True)
class BaseTooOld:
    """The range's base is this document's commit (it changed the manuscript and is an ancestor of HEAD) but older than
    the history window: it cannot be compared, yet it is not gone (CommitNotRecent says that)."""


@dataclass(frozen=True)
class EmptyRange:
    """The range's base is its commit: there is nothing to compare, so no comparison PDF is built (the source diff
    answers an empty diff instead)."""


# A range's own refusals (issue #188), answered from limn.revisions.answer.RANGE_REJECTIONS; the other refusals a range
# meets (CommitNotRecent, DiffFailed, ...) are the single commit's.
RangeRefusal: TypeAlias = BaseAfterHead | NoMergeBase | EmptyRange | BaseTooOld
HistoryRefusal: TypeAlias = RepositoryUnreadable | HistoryDamaged | HistoryNotFetched | HistoryTooSlow
DiffRefusal: TypeAlias = (
    NoHistory | TooManyFiles | HistoryRefusal | CommitNotRecent | DiffFailed | DiffUnavailable | PinNotInDoc
)
SpecRefusal: TypeAlias = CommitNotRecent | NotInRepo | NoParent | PinNotInDoc | DiffFailed
StatusRefusal: TypeAlias = SpecRefusal | UnsafeCache
StartRefusal: TypeAlias = SpecRefusal | UnsafeCache | AllSlotsBusy | DocumentBusy
PdfRefusal: TypeAlias = SpecRefusal | UnsafeCache | RevisionNotReady | RevisionPdfMissing
RevisionRefusal: TypeAlias = DiffRefusal | StartRefusal | PdfRefusal

FailureKind: TypeAlias = Literal[
    "tool_start",
    "timeout",
    "size",
    "snapshot_read",
    "unsafe_snapshot",
    "snapshot_size",
    "snapshot_timeout",
    "snapshot_blob",
    "missing_main",
    "sandbox_tools",
    "sandbox_system",
    "diff_failed",
    "compile_failed",
    "invalid_pdf",
]


@dataclass(frozen=True)
class StepFailed:
    """A step of a comparison build (or of reading a commit for it) failed. Every kind is handled the same way - the
    build records an "error" status - so one type carries the kind; limn.revisions.answer.REVISION_FAILURES gives each kind
    its text and API reason."""

    kind: FailureKind


@dataclass(frozen=True)
class FontsMissing:
    """The comparison lacks letters because the manuscript names fonts the sandbox has not (fonts, as it names them)."""

    fonts: tuple[str, ...]


@dataclass(frozen=True)
class LuaNeeded:
    """The manuscript is set with LuaLaTeX and no engine of a comparison (ComparisonEngine) can set it."""


BuildFailure: TypeAlias = StepFailed | FontsMissing | LuaNeeded | ScopeRefusal


@dataclass(frozen=True)
class ComparisonBuilt:
    """A comparison build succeeded: its PDF is jobdir/revision.pdf, and warnings are what its "ready" status shows
    (the fixed notes first, then the final engine log's warning lines). engine is what set it."""

    warnings: list[str]
    engine: ComparisonEngine = "pdflatex"


class ScopeCache:
    """Pin scopes already decided, keyed by (repo, base, head, pin facts) - commits are immutable, so an entry stays
    right until evicted (oldest first beyond keep). Holds only complete answers: a commit that could not be read
    (timeout, size) is not stored, so the next request tries again. slot() bounds how many cache misses read git at
    once; waiting longer than SCOPE_SECONDS_MAX gives up (the caller shows the whole commit, uncached). The composition
    root makes the process's one instance."""

    def __init__(self, keep: int = SCOPE_CACHE_KEEP, slots: int = SCOPE_SLOTS) -> None:
        """An empty cache of at most keep entries with `slots` git-reading slots."""
        self._rows: dict[tuple[str, ...], PinScope] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(slots)
        self.keep = keep

    def get(self, key: tuple[str, ...]) -> PinScope | None:
        """The stored scope for key, or None."""
        with self._lock:
            return self._rows.get(key)

    def put(self, key: tuple[str, ...], value: PinScope) -> None:
        """Stores value, evicting the oldest entry when full."""
        with self._lock:
            if key not in self._rows and len(self._rows) >= self.keep:
                self._rows.pop(next(iter(self._rows)))
            self._rows[key] = value

    @contextlib.contextmanager
    def slot(self) -> Iterator[bool]:
        """Yields True while holding one of the git-reading slots, or False after waiting SCOPE_SECONDS_MAX."""
        got = self._slots.acquire(timeout=SCOPE_SECONDS_MAX)
        try:
            yield got
        finally:
            if got:
                self._slots.release()

    def values(self) -> list[PinScope]:
        """The stored scopes (tests and diagnostics)."""
        with self._lock:
            return list(self._rows.values())

    def clear(self) -> None:
        """Forgets every stored scope."""
        with self._lock:
            self._rows.clear()


class RevisionJobs:
    """The process's comparison builds in progress: a lock, the running jobs' statuses by cache folder (finished ones
    live only in the bounded cache) and the build slots. The composition root makes the one instance."""

    def __init__(self, slots: int = 2) -> None:
        """No job running, `slots` builds allowed at once."""
        self.lock = threading.RLock()
        self.active: dict[str, RunningComparison] = {}
        self.slots = threading.BoundedSemaphore(slots)

    def busy(self) -> bool:
        """Report a pending comparison or a contended jobs registry without delaying the accepting loop."""
        if not self.lock.acquire(blocking=False):
            return True
        try:
            return bool(self.active)
        finally:
            self.lock.release()


class WindowCache:
    """History windows already read, keyed by (repository, pathspec) and valid for the HEAD they were read at - a
    comparison's status poll asks every second and HEAD rarely moves. Holds at most keep windows (oldest out first), each
    with the latest REVISION_ANSWERS_KEEP answers worked out from it (answer). The revision assembly makes one per server
    run (RevisionContext.windows)."""

    def __init__(self, keep: int = 8) -> None:
        """An empty cache of at most keep windows."""
        self._rows: dict[tuple[str, ...], tuple[str, list[Json], dict[tuple[str, ...], str]]] = {}
        self._lock = threading.Lock()
        self.keep = keep

    def rows(self, repo: Path, paths: Sequence[str], images: ImageReads | None = None) -> list[Json] | HistoryUnread:
        """The window of paths in repo (_log_rows of REVISION_HISTORY_MAX commits) at the current HEAD: read again only
        when HEAD moved or the window is not held. No rows for a repository without a commit; HistoryUnread when git
        cannot tell HEAD or list the history. Neither that nor the window of a shallow clone is stored."""
        rc, out, _ = git(["rev-parse", "--verify", "-q", "HEAD"], repo)
        head = out.strip()
        if rc != 0 or not REVISION_ID_RE.fullmatch(head):
            return [] if _without_commits(repo) else HistoryDamaged()
        key = (str(repo), *paths)
        if images is not None:
            key += ("images", str(images.doc.registered_manuscript), str(images.doc.paths.state))
        with self._lock:
            hit = self._rows.get(key)
        if hit is not None and hit[0] == head:
            return hit[1]
        match _log_rows(repo, paths, REVISION_HISTORY_MAX, head):
            case HistoryUnread() as why:
                return why
            case list() as rows:
                pass
        if images is not None:
            source = {_row_id(row) for row in rows}
            recent = images.recent(repo, head, paths, source)
            match _commit_rows(repo, [sha for sha, referenced in recent if referenced and sha not in source]):
                case HistoryUnread():
                    images.limited, pictures = True, []
                case list() as pictures:
                    pass
            rows = _with_pictures(rows, recent, {_row_id(row): row for row in pictures})
            if images.limited:
                return rows
        if _is_shallow(repo):  # git fetch --unshallow brings older commits and leaves HEAD where it is
            return rows
        with self._lock:
            self._rows.pop(key, None)
            if len(self._rows) >= self.keep:
                self._rows.pop(next(iter(self._rows)))
            self._rows[key] = (head, rows, {})
        return rows

    def answer(self, rows: Sequence[Json], question: tuple[str, ...], read: Callable[[str], str | None]) -> str | None:
        """What read(head) finds for question about the window rows, read again only when rows is no window held here
        (HEAD moved since) or the answer is not. head is the commit the window was read at - "HEAD" for rows not held -
        so an answer kept with the window never comes from another HEAD. One read() cannot give (None: git failed) is
        not stored."""
        with self._lock:
            unheld: tuple[str, Sequence[Json], dict[tuple[str, ...], str]] = ("HEAD", rows, {})
            head, _, answers = next((held for held in self._rows.values() if held[1] is rows), unheld)
            known = answers.get(question)
        if known is not None:
            return known
        found = read(head)
        if found is not None:
            with self._lock:
                if len(answers) >= REVISION_ANSWERS_KEEP:
                    answers.pop(next(iter(answers)))
                answers[question] = found
        return found


def _read_git(args: Sequence[str], repo: Path, timeout: float, limit: int) -> bytes | None:
    """What `git <args>` prints, through the bounded revision reader; None when it fails or passes a bound."""
    match git_exec(args, repo, timeout, limit):
        case (code, data, _):
            return data if code == 0 else None
        case StepFailed():
            return None


def _row_id(row: Mapping[str, object]) -> str:
    """Read the commit id already checked by parse_log_row."""
    return str(row["id"])


@final
class ImageWindow:
    """An opt-in view of the shared history cache, with request-local limits for Git pictures."""

    def __init__(self, cache: WindowCache, doc: Doc) -> None:
        """Use only the Markdown history file and keep the text and image cache keys distinct."""
        self.cache = cache
        self.images = ImageReads(doc, _read_git, REVISION_SOURCE_MAX)
        self.listed: list[Json] = []

    def rows(self, repo: Path, paths: Sequence[str]) -> list[Json] | HistoryUnread:
        """Remember the current window for range counts without issuing another discovery scan."""
        match self.cache.rows(repo, paths, self.images):
            case HistoryUnread() as why:
                self.listed = []
                return why
            case list() as rows:
                self.listed = rows
                return rows

    def answer(self, rows: Sequence[Json], question: tuple[str, ...], read: Callable[[str], str | None]) -> str | None:
        """The shared cache's answer about these rows (WindowCache.answer)."""
        return self.cache.answer(rows, question, read)

    def range_ids(self, repo: Path, span: str, ids: list[str]) -> tuple[list[str], int]:
        """Add just the authorized image-only ids in the range, keeping diff paths source-only."""
        pictures = {_row_id(row) for row in self.listed if row.get("images_only")}
        if not pictures:
            return ids, 0
        pictures.intersection_update(self.images.span(repo, span))
        selected = pictures.union(ids)
        ordered = [_row_id(row) for row in self.listed if row["id"] in selected]
        return (ordered + [sha for sha in ids if sha not in ordered])[:REVISION_HISTORY_MAX], len(pictures)


def _with_pictures(source: list[Json], recent: Sequence[tuple[str, bool]], pictures: Mapping[str, Json]) -> list[Json]:
    """Insert proved picture changes (ImageReads.recent), whose rows by commit id are pictures, in Git topology order
    and preserve all older source history."""
    remaining = {_row_id(row): row for row in source}
    rows: list[Json] = []
    for sha, referenced in recent:
        original = remaining.pop(sha, None)
        if original is not None:
            rows.append(original)
        elif referenced and sha in pictures:
            rows.append({**pictures[sha], "images_only": True})
    return [*rows, *remaining.values()]


def no_history_apart(_doc: Doc) -> tuple[Path, ...]:
    """The history_apart of a context whose maker knows no build: no file of any document's folder is another's."""
    return ()


@dataclass(frozen=True)
class RevisionContext:
    """What a revision service needs from the instance, made per request by the composition root."""

    timeout: int  # --build-timeout; a comparison is bounded by min(180, it)
    pins: PinQuery  # the pin owner's read for one pin of a document, injected by the composition root
    cache: ScopeCache
    jobs: RevisionJobs
    describe: Callable[[BuildFailure], tuple[str, str]]  # (message, API reason) a failed build records
    # The build owner's answers, injected by the composition root: which files' history a figure or Markdown document's
    # changes are (None for a LaTeX document), and the two builds a figure document's overlay lays one over the other
    # (None for any other document).
    history_files: Callable[[Doc], tuple[Path, ...] | None]
    overlay: Callable[[Doc], dict[str, Any] | None]
    windows: WindowCache  # the run's history windows per HEAD (revision_window), so a status poll does not walk the log
    # The build owner's answer for a LaTeX document: the files in its folder that are another LaTeX document's alone
    # (revision_scope leaves them out of its history); none for any other document.
    history_apart: Callable[[Doc], tuple[Path, ...]] = no_history_apart
    asked_engine: AskedEngine = no_engine_asked  # the build owner's reading of which engine a manuscript asks for


class RevisionSpec(NamedTuple):
    """One comparison to build: repo, build root (source, relative to repo) and main (relative to it), the old side
    base (the commit's first parent, or a range's old side) and the commit head, and key - the cache identity
    (revision_spec). For a pin that owns part of the commit, scope names the blocks the new side applies; meta carries
    the per-request status fields for a pin request."""

    repo: Path
    source: str
    main: Path
    base: str
    head: str
    key: str
    paths: tuple[str, ...] = ()  # the manuscript pathspec (revision_scope) - a scoped build re-reads the commit with it
    scope: tuple[ScopeItem, ...] = ()  # v0.3: the pin's blocks (scope_key); () = the whole commit
    pin: int | None = None  # the pin that asked, when the request named one
    meta: ScopeMeta | None = None  # additive status fields for a pin request: scope, pin, source, hunks, other
    merge_base: str | None = None  # a range whose base is on another line: base is this merge base (issue #188)
    ranged: bool = False  # a range whose old side is not head's first parent: cached apart (RANGED_MARK)
    # The build root relative to the manuscript root, as registered: a snapshot judges dot-named parts from there
    # (limn.revisions.execution.revision_snapshot), so no ancestor of the build root may be one either.
    tree_source: str = "."
    # Names of the state folder relative to repo (state_folders): a snapshot leaves out what is in it, as the build does.
    left_out: StateNames = NO_STATE_NAMES
    asked_engine: EngineName | None = None  # what the new side asks for (asked_engine); None: it does not say


# ---------------------------------------------------------------- history and the source diff


def glob_literal(text: str) -> str:
    """text with every character a Git :(glob) pattern reads as a wildcard (*, ?, [, ] and the escape \\ itself)
    escaped, so a folder named paper[1] matches only itself, never paper1. Pure."""
    return re.sub(r"([*?\[\]\\])", r"\\\1", text)


def dot_named(rel: str) -> bool:
    """Whether the POSIX path rel (relative to a document's folder, or to the manuscript root) has a part whose name
    starts with '.': the manuscript tree's rule (limn.platform.files.tree_part), which no case folding changes, so
    .Private is one as .private is. A "." part names the folder itself, not a name: "." is no dot-named path. Pure."""
    return any(part.startswith(".") for part in rel.split("/") if part not in ("", "."))


def dot_named_document(D: RevisionDoc) -> bool:
    """Whether document D, as registered, lies under a dot-named part of the manuscript: its folder (registered_src) or
    its main file (registered_main) - and so any folder on the way to either - has a part below D.registered_manuscript
    whose name starts with '.' (the manuscript tree's rule, limn.platform.files.tree_part). Startup refuses such a
    document (limn.administration.serve_documents.DocDotNamed), so only one made past it is one; it has no history,
    source diff or comparison, as nothing under such a part is the manuscript. A path outside the manuscript root is not
    judged here. Pure."""
    for path in (D.registered_src, D.registered_main):
        try:
            parts = path.relative_to(D.registered_manuscript).parts
        except ValueError:
            continue
        if any(part.startswith(".") for part in parts):
            return True
    return False


def dot_excludes(prefix: str) -> list[str]:
    """The two exclude pathspecs that leave every file under a dot-named part below the folder prefix (relative to the
    repository, "" or ending in '/') out of a history: dot-named files and every file under a dot-named folder. Pure."""
    at = glob_literal(prefix)
    return [":(exclude,glob)%s**/.*" % at, ":(exclude,glob)%s**/.*/**" % at]


def state_folders(D: RevisionDoc, repo: Path) -> StateNames:
    """The names, relative to repo, a commit may hold the instance's state folder under when it stands inside the
    manuscript (limn.platform.files.state_names): never manuscript, committed or not, so no history, source diff or
    snapshot reads a file of it. None for a state folder elsewhere (the default) or outside repo."""
    root = D.registered_manuscript
    found = state_names(root, D.paths.state)
    held = [root / name for name in found.names]
    names = tuple(path.relative_to(repo).as_posix() for path in held if path.is_relative_to(repo) and path != repo)
    return StateNames(names, found.any_case) if names else NO_STATE_NAMES


def state_excludes(repo: Path, folders: StateNames) -> list[str]:
    """The exclude pathspecs that leave the state folder (state_folders) and every file in it out of a history of repo:
    the folder's names here, and each name a commit of HEAD's history holds it under, as folders tells it, spelled as
    that commit does (_committed_names). When git does not list those, every name that may be one (_like_name).
    Nothing is asked of git for a state folder elsewhere."""
    if not folders.names:
        return []
    rc, out, _ = git(["rev-parse", "--verify", "-q", "HEAD"], repo)
    committed = _committed_names(repo, out.strip(), folders) if rc == 0 else None
    if committed is None:
        _committed_names.cache_clear()  # a git that failed once is asked again
        return [":(%s)%s" % (magic, like) for magic, like in _like_name(folders, "exclude,glob")]
    # A character past ASCII is escaped, or git on macOS would compose what a commit spells decomposed.
    names = dict.fromkeys((*folders.names, *committed))
    literal = [re.sub(r"([^\x00-\x7f])", r"\\\1", glob_literal(name)) for name in names]
    return [":(exclude,glob)" + name + below for name in literal for below in ("", "/**")]


@lru_cache(maxsize=8)
def _committed_names(repo: Path, head: str, folders: StateNames) -> tuple[str, ...] | None:
    """The names under which the commits of head's history hold the state folder (StateNames.folder_of), each once; None
    when git fails or passes a bound. Every commit is read, those of merged lines too, against each parent. A history
    is read once per HEAD."""
    cmd = ["log", "--full-history", "--diff-merges=separate", "--root", "--no-renames", "--no-show-signature"]
    cmd += ["--format=", "--name-only", "-z", head, "--"]
    cmd += [":(%s)%s" % (magic, like) for magic, like in _like_name(folders, "glob")]
    listed = _read_git(cmd, repo, GIT_TIMEOUT, STATE_FOLDER_FILES_MAX)
    if listed is None:
        return None
    found = (folders.folder_of(name.decode("utf-8", "surrogateescape")) for name in set(listed.split(b"\0")))
    return tuple(sorted({name for name in found if name is not None}))


def _like_name(folders: StateNames, magic: str) -> list[tuple[str, str]]:
    """Pathspecs, as (magic words, pattern), that match every spelling of the state folder's names, and other names too:
    anything stands for the characters past ASCII, whose composition and letter case git does not compare. Pure."""
    if folders.any_case:
        magic += ",icase"
    likes = [re.sub(r"[^\x00-\x7f]+", "*", glob_literal(unicodedata.normalize("NFC", n))) for n in folders.names]
    return [(magic, like + below) for like in dict.fromkeys(likes) for below in ("", "/**")]


def repo_files(repo: Path, files: Sequence[Path]) -> list[str]:
    """files (absolute paths) relative to repo as POSIX paths, each once, in order; a file that is not inside repo, or
    is repo itself, is left out. Lexical: the paths are compared as given, so callers pass resolved folders. Pure."""
    rels: dict[str, None] = {}
    for f in files:
        try:
            rel = f.relative_to(repo).as_posix()
        except ValueError:
            continue
        if rel != ".":
            rels.setdefault(rel)
    return list(rels)


def files_pathspec(rels: Sequence[str]) -> list[str]:
    """Git pathspecs that match exactly the files rels (relative to the repository, repo_files): each as a :(literal)
    path, then an exclude of everything below each name (:(exclude,literal)<path>/), as a literal path also matches what
    lies below it in a commit that held that name as a folder (notes/plan.md/old.txt for notes/plan.md). Pure."""
    return [":(literal)" + rel for rel in rels] + [":(exclude,literal)%s/" % rel for rel in rels]


def revision_scope(
    D: RevisionDoc, files: Sequence[Path] | None = None, apart: Sequence[Path] = ()
) -> tuple[Path, list[str]] | TooManyFiles | RepositoryUnreadable | None:
    """Returns the repository and Git pathspec of document D's history, or None for a document without revisions (not
    D.shows_revisions), a main file outside its build root, or a folder outside Git; RepositoryUnreadable for a folder in
    a repository git does not open (unopened_repo); TooManyFiles for files that are more than HISTORY_PATHS_MAX.

    files None: a LaTeX document - just the manuscript text inside the chosen main .tex's folder. D.src is the
    build-copy scope, so multiple documents can share the same root. The change history must be filtered to
    D.main.parent, or commits from the body, highlights, and cover letter get mixed together. apart are the files of
    that folder that are another LaTeX document's alone (RevisionContext.history_apart: the main file of a document
    whose main file shares the folder, unless D's build on screen read it), as absolute paths below the folder D was
    registered with: each is left out by its literal path, so a commit that changed nothing else of the folder is not
    D's, and one that changed more shows the rest. A path outside the repository names nothing. Only a LaTeX document
    is given any; with files, apart is not read.
    files given: a figure, a Markdown or a text document - exactly those files (RevisionBuildQueries.history_files: a
    figure document's map, the PDF the map names and the map's scripts and shared components; a Markdown or text
    document's own file), found from the repository holding D.src (_files_scope): no file below one of their names and
    none of the folder's other files - a document with more than HISTORY_PATHS_MAX of them has no history
    (TooManyFiles) rather than one widened to its folder. The suffix pathspec above never names a Markdown file or a
    text file other than .bib, .sty, .cls and .bst, so a LaTeX document and a Markdown or text document in one folder
    keep apart histories; a .bib text document's commits are the LaTeX document's too. Neither names anything under a
    dot-named part below the document's folder (dot_excludes) or in a state folder inside the manuscript
    (state_folders), and the folder's own name is matched literally (glob_literal). A document that itself lies under a dot-named part of the manuscript - its folder,
    its main file or a folder between them and the manuscript root (dot_named_document) - has none."""
    if not D.shows_revisions or dot_named_document(D):
        return None
    if files is not None:
        return _files_scope(D, files)
    root = D.registered_main.parent
    try:
        root.relative_to(D.registered_src)
    except ValueError:
        return None
    repo = registered_repo(root)
    if repo is None:
        return unopened_repo(root)
    try:
        prefix = root.relative_to(repo).as_posix()
    except ValueError:
        return None
    prefix = "" if prefix == "." else prefix + "/"
    at = glob_literal(prefix)  # the folder is a name, not a pattern: paper[1]/ must not match paper1/
    # Without the glob magic a * stands for / too, so one pattern has the files of the folder and of those below it. git
    # compares every pattern with every name a commit's folders hold: on a long history that is nearly all of its time,
    # and a pattern with one * at the start of the name is the one it compares fastest.
    paths = [":(top)%s*.%s" % (at, ext) for ext in ("tex", "bib", "sty", "cls", "bst")]
    paths += [":(exclude,literal)" + rel for rel in repo_files(repo, apart)]
    # Nothing under a dot-named part is the manuscript (limn.platform.files.tree_part; the build copy skips dot folders,
    # limn.builds.source_list_queries._excluded_dir), so a committed .private/notes.tex or .old.bib is no document's history.
    # Neither is a committed state folder: it is no part of the tree or of the build copy.
    return repo, paths + dot_excludes(prefix) + state_excludes(repo, state_folders(D, repo))


def _files_scope(
    D: RevisionDoc, files: Sequence[Path]
) -> tuple[Path, list[str]] | TooManyFiles | RepositoryUnreadable | None:
    """The repository holding figure, Markdown or text document D's folder (registered_repo) and files as its
    pathspec (repo_files, files_pathspec); None when the folder is not in a Git repository or none of the files lies in
    it, RepositoryUnreadable when git does not open that repository (unopened_repo), TooManyFiles when more than HISTORY_PATHS_MAX do (the git command line stays short, and the files are never
    named by their folder instead: it holds files that are not the document's).

    Each file is named by the path it was registered with (registered_file), never by where its folder leads now: a
    document whose folder was reached through a symlink when the run started (macOS's /var -> /private/var) keeps its
    whole history, as a LaTeX document does, and a folder replaced by a symlink after that - to a dot-named folder or to
    another repository - does not make another file's history the document's. A file under a dot-named part below the
    folder is never named (registered_file), and the pathspec ends with dot_excludes and state_excludes; what lies below
    a named file in a commit that held its name as a folder is excluded too (files_pathspec)."""
    repo = registered_repo(D.registered_src)
    if repo is None:
        return unopened_repo(D.registered_src)
    try:
        prefix = D.registered_src.relative_to(repo).as_posix()
    except ValueError:
        return None
    rels = repo_files(repo, [p for p in (registered_file(D, f) for f in files) if p is not None])
    if not rels:
        return None
    if len(rels) > HISTORY_PATHS_MAX:
        return TooManyFiles()
    left_out = dot_excludes("" if prefix == "." else prefix + "/") + state_excludes(repo, state_folders(D, repo))
    return repo, files_pathspec(rels) + left_out


def _unlinked_prefix(folder: Path) -> Path:
    """The deepest folder on the way from the file system root down to folder (absolute) that is reached without
    passing a symlink: folder itself while each of its folders is a directory and none is a link, else the last folder
    before the first one that is a link, is missing or is not a directory. Reads metadata only (lstat)."""
    at = Path(folder.anchor)
    for part in folder.relative_to(folder.anchor).parts:
        step = at / part
        try:
            if not stat.S_ISDIR(os.lstat(step).st_mode):  # lstat: a symlink is a link here, never what it points at
                break
        except OSError:
            break
        at = step
    return at


def registered_repo(folder: Path) -> Path | None:
    """The top level of the Git repository holding folder - a document's folder as it was registered
    (Doc.registered_src, or its main file's folder) - resolved, as git answers it; None outside Git.

    git is asked from the deepest part of folder reached without passing a symlink (_unlinked_prefix). A registered
    folder has no symlink in it (it was resolved at startup), so this is the folder itself until one of its folders is
    replaced by a link; then git is asked from the folder above that link, and the document's files keep the
    repository-relative paths they were registered with, whatever the link points at - a dot-named folder of the same
    repository, or another repository."""
    start = _unlinked_prefix(folder)
    rc, top, _ = git(["-C", str(start), "rev-parse", "--show-toplevel"], start)
    if rc != 0 or not top.strip():
        return None
    found = Path(top.removesuffix("\n")).resolve()  # and no more: a folder's name may end in a space
    # git on macOS spells the path composed; the documents' files are named below the folder as startup resolved it.
    return next((at for at in (start, *start.parents) if same_name(str(at), str(found))), found)


def unopened_repo(folder: Path) -> RepositoryUnreadable | None:
    """What it means that git names no repository for folder (registered_repo): None when git looked and found none, a
    .git it does not take for a repository included; RepositoryUnreadable when it found one and did not open it. A git
    that does not run at all has found none only where the disk holds no .git."""
    start = _unlinked_prefix(folder)
    try:
        # In the C locale git ends with these words for one reason only; ": <path>" in place of the bracket is a linked
        # worktree or a submodule whose repository is gone.
        said = run_git(["-C", str(start), "rev-parse", "--show-toplevel"], start, GIT_TIMEOUT, {"LC_ALL": "C"}).stderr
        found = "not a git repository (or any" not in said
    except (OSError, subprocess.TimeoutExpired):
        found = any(os.path.lexists(at / ".git") for at in (start, *start.parents))
    return RepositoryUnreadable() if found else None


def registered_file(D: RevisionDoc, f: Path) -> Path | None:
    """File f of document D - one RevisionBuildQueries.history_files names, or a pin's file or recorded change as the
    pin owner places it (revision_pin_scope) - in its registered form: D.registered_main for D.main; a path below D.src
    as the same path below D.registered_src (normalised, so a '..' never leaves the folder); a path already below
    D.registered_src (one the build owner placed there, as limn.builds.queries.history_pdf does) as it is. None for any
    other path, and for one with a dot-named part below D.registered_src (dot_named) - D's own main too, as the history
    pathspec leaves it out (dot_excludes). Lexical: resolves nothing, so no symlink below the registered folder decides
    which file is named. Pure."""
    if f == D.main:
        named = D.registered_main
    else:
        for base in (D.src, D.registered_src):
            try:
                rel = os.path.normpath(f.relative_to(base).as_posix())
            except ValueError:
                continue
            if rel == ".." or rel.startswith("../"):
                return None
            named = D.registered_src if rel == "." else D.registered_src / rel
            break
        else:
            return None
    try:
        below = named.relative_to(D.registered_src).as_posix()
    except ValueError:
        return named  # a main registered outside its folder: judged where it was registered, not here
    return None if below != "." and dot_named(below) else named


class HistoryPage(NamedTuple):
    """One page of GET /api/revisions: the rows after commit before (None: from the newest), at most limit of them."""

    before: str | None
    limit: int


# The author's name and the subject are padded with spaces to 300 and 400 columns, and a longer one is cut there by git
# itself, so that a long message does not use up what is read of all rows. A character takes two columns at most, so the
# cut lies behind the characters a row keeps (parse_log_row). git does not cut a text whose characters have no width or
# whose bytes are not UTF-8; _LOG_FORMAT_NO_TEXTS, with the same fields and both texts empty, is for a history that
# passes the bound for that reason.
_LOG_FORMAT = "--format=%H%x1f%P%x1f%<(300,trunc)%an%x1f%cI%x1f%cs%x1f%<(400,trunc)%s"
_LOG_FORMAT_NO_TEXTS = "--format=%H%x1f%P%x1f%x1f%cI%x1f%cs%x1f"


def parse_log_row(line: str) -> Json | None:
    """What `git log` prints for one commit in _LOG_FORMAT as a history row {id, date, subject, author, time, parents},
    or None when it does not parse (the id or a parent is not a whole commit id). The subject is cut to 180 characters and
    the author's name to 120, both without the spaces _LOG_FORMAT pads them with. Pure."""
    parts = line.split("\x1f", 5)
    if len(parts) != 6 or not REVISION_ID_RE.fullmatch(parts[0]):
        return None
    parents = parts[1].split()
    if not all(REVISION_ID_RE.fullmatch(p) for p in parents):
        return None
    return {
        "id": parts[0],
        "date": parts[4],
        "subject": parts[5].rstrip(" ")[:180],
        "author": parts[2].rstrip(" ")[:120],
        "time": parts[3],
        "parents": parents,
    }


def _without_commits(repo: Path) -> bool:
    """Whether HEAD of repo names no commit because none was made yet: it is on a branch that is not there. A branch
    whose file is there, and git cannot read a commit from, was damaged."""
    rc, branch, _ = git(["symbolic-ref", "-q", "HEAD"], repo)
    if rc != 0:
        return False
    rc, at, _ = git(["rev-parse", "--git-path", branch.strip()], repo)
    return rc == 0 and not os.path.lexists(repo / at.removesuffix("\n"))


def _why_unread(repo: Path) -> HistoryDamaged | HistoryNotFetched:
    """Why git ended with an error while it listed the history of repo: a partial clone lacks what it did not fetch, and
    in any other repository an object is missing or damaged."""
    rc, _, _ = git(["config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$"], repo)
    return HistoryNotFetched() if rc == 0 else HistoryDamaged()


def _log_rows(repo: Path, paths: Sequence[str], count: int, head: str = "HEAD") -> list[Json] | HistoryUnread:
    """The count most recent commits of the pathspec paths in repo as history rows (_read_rows), in ancestry order
    (--topo-order: newest first, no parent before its children, a merged line's commits together below its merge), or
    why git did not list them."""
    return _read_rows(repo, ["-%d" % count, "--topo-order"], [head, "--", *paths])


def _commit_rows(repo: Path, ids: Sequence[str]) -> list[Json] | HistoryUnread:
    """The commits ids, and none of their ancestors, as history rows (_read_rows), or why git did not list them."""
    return _read_rows(repo, ["--no-walk=unsorted"], [*ids, "--"]) if ids else []


def _read_rows(repo: Path, options: Sequence[str], commits: Sequence[str]) -> list[Json] | HistoryUnread:
    """What `git log` with options lists for commits (revisions, then a pathspec) as rows (parse_log_row), or why it did
    not. A row is made only of what git printed for one commit: read as bytes and split at NUL, the one byte a
    commit cannot hold, so no text of a commit starts a row, whatever line ends are in it. The texts are asked for in
    UTF-8 and a byte that is not is replaced, whatever the repository's own settings of git log. When git prints more
    than HISTORY_ROWS_MAX bytes, the rows are read again without subject and author: which commits the history has does
    not depend on what is written in one of them. Rows that do not parse are left out."""
    cmd = ["log", *options, "--no-show-signature", "--encoding=UTF-8", "-z"]
    for log_format in (_LOG_FORMAT, _LOG_FORMAT_NO_TEXTS):
        match git_exec([*cmd, log_format, *commits], repo, GIT_TIMEOUT, HISTORY_ROWS_MAX):
            case (code, data, _):
                if code != 0:
                    return _why_unread(repo)
                rows = map(parse_log_row, data.decode("utf-8", "replace").split("\0"))
                return [row for row in rows if row is not None]
            case StepFailed("tool_start"):
                return RepositoryUnreadable()
            case StepFailed("timeout"):
                return HistoryTooSlow()
            case StepFailed():  # more than HISTORY_ROWS_MAX: read again without the texts
                continue
    return HistoryDamaged()


def revision_window(
    D: RevisionDoc,
    files: Sequence[Path] | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
) -> tuple[Path, list[str], list[Json]] | NoHistory:
    """The document's history window - the one list every revision path reads: its repository, pathspec
    (revision_scope) and its REVISION_HISTORY_MAX most recent commits as history rows in ancestry order (_log_rows). The
    lists of GET /api/revisions are its first rows and its pages, a request may name only its commits (a range's base
    also their first parents; one commit alone also a merge that brought them in, in_history), and a pin's close_ref is
    resolved among them (referenced_commit). NoHistory for a document without history: TooManyFiles for one with too many
    history files, HistoryUnread for one whose history git did not list.
    windows, when given, keeps the rows per HEAD. apart are the files a LaTeX document's history leaves out
    (revision_scope)."""
    found = revision_scope(D, files, apart)
    if found is None:
        return NoHistory()
    if isinstance(found, NoHistory):
        return found
    repo, paths = found
    match (windows or WindowCache()).rows(repo, paths):
        case HistoryUnread() as why:
            return why
        case list() as rows:
            return repo, paths, rows


def in_history(
    repo: Path, paths: Sequence[str], rows: Sequence[Json], commit: str, windows: WindowCache | ImageWindow | None
) -> bool | None:
    """Whether a request may read commit alone (a whole commit id): a commit of the window rows, or a merge the list leaves
    out that brought the document a change (merged_source). None when git cannot tell."""
    if any(row["id"] == commit for row in rows):
        return True
    brought = merged_source(repo, paths, rows, commit, windows)
    return None if brought is None else bool(brought)


@final
class MainLine:
    """The first-parent line of head, the commit a history window was read at (its SHA-1, or "HEAD" for rows no cache
    holds): the commits main itself went through. git lists it at most once, however many merges are held against it."""

    def __init__(self, repo: Path, head: str) -> None:
        """The line of head in repo, not read yet."""
        self.repo = repo
        self.head = head
        self._ids: frozenset[str] | None = None

    def ids(self) -> frozenset[str] | None:
        """The commits of the line, or None when git cannot tell (asked again next time)."""
        if self._ids is None:
            rc, out, _ = git(["rev-list", "--first-parent", self.head, "--"], self.repo)
            self._ids = frozenset(out.split()) if rc == 0 else None
        return self._ids


def merged_source(
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[Json],
    commit: str,
    windows: WindowCache | ImageWindow | None,
    line: MainLine | None = None,
) -> str | None:
    """The row whose text a merge outside rows brought the document (read_merged_source): its id, "" when commit is no
    such merge, None when git cannot tell. windows keeps the answer with the rows, so a status poll does not work it out
    again. line is the line of the rows' HEAD, given by a caller that asks about several merges."""

    def read(head: str) -> str | None:
        """Ask git."""
        return read_merged_source(line or MainLine(repo, head), paths, rows, commit)

    return read("HEAD") if windows is None else windows.answer(rows, ("merge", commit), read)


def read_merged_source(line: MainLine, paths: Sequence[str], rows: Sequence[Json], commit: str) -> str | None:
    """merged_source's git reads. `git log -- <paths>` leaves out a merge whose files equal one parent's - every merged
    pull request whose document the main line did not touch meanwhile - and lists the merged commits instead.

    commit is such a merge only when all of these hold, so nothing outside the document's own history is read: it is the
    whole commit id of a commit itself (git answers for the hash of an annotated tag with the commit it names, and any other
    word could be an option of git's); it has more than one parent and is an ancestor of line.head; no parent after the
    first lies on line (a merge of the main line into a topic branch brought the main line nothing); the files of paths
    differ from the first parent's; and the commit that gave the document its text is one of rows on both sides, in the
    merge and in its first parent (which may have no text of it yet). A merge that dropped the main line's edit fails
    the last one: the list does not hold that edit, so its text is not shown as the old side either. So does any merge
    when there are no rows, as before the first commit, where git could not even name line.head."""
    if not rows or not REVISION_ID_RE.fullmatch(commit):
        return ""
    repo = line.repo
    rc, out, _ = git(["rev-list", "--parents", "-n", "1", commit], repo)
    ids = out.split()
    if _unanswered(rc):
        return None
    if rc != 0 or len(ids) < 3 or ids[0] != commit or not all(map(REVISION_ID_RE.fullmatch, ids)):
        return ""
    parents = ids[1:]
    rc, _, _ = git(["merge-base", "--is-ancestor", commit, line.head], repo)
    if rc != 0:
        return "" if rc == 1 else None
    main = line.ids()
    if main is None:
        return None
    if not main.isdisjoint(parents[1:]):
        return ""
    rc, _, _ = git(["diff", "--quiet", "--no-ext-diff", "--no-textconv", parents[0], commit, "--", *paths], repo)
    if rc != 1:
        return "" if rc == 0 else None
    listed = {_row_id(row) for row in rows}
    brought, told = _text_source(repo, paths, commit), _text_source(repo, paths, parents[0])
    if brought is None or told is None:
        return None
    return brought if brought in listed and (not told or told in listed) else ""


def _unanswered(rc: int | None) -> bool:
    """Whether git ended without an answer: it ran out of time (None) or a signal killed it (a negative status). An error
    status of its own can be an answer, as for a commit the repository does not have."""
    return rc is None or rc < 0


def _text_source(repo: Path, paths: Sequence[str], commit: str) -> str | None:
    """The commit that gave the files of paths the text they have in commit, "" when its history has none of them, None
    when git cannot tell."""
    rc, out, _ = git(["rev-list", "-1", commit, "--", *paths], repo)
    return out.strip() if rc == 0 else None


def folder_in_history(
    repo: Path,
    source: str,
    rows: Sequence[Json],
    commit: str,
    windows: WindowCache | ImageWindow | None,
    left_out: StateNames = NO_STATE_NAMES,
    alone: bool = False,
) -> bool | None:
    """Whether the comparison PDF of commit prints only text a reader may see already. commit is a merge outside rows
    (merged_source) or, alone, the old side of a range that no request may name (old_side_text).

    The PDF is built from the whole build root source of the merge and of its first parent - of a range's old side
    alone, for its other side is a listed commit - and a manuscript can read a file of any name there (table.txt);
    merged_source and old_side_text judge only the suffixes the history lists. So each file of these folders must be,
    byte for byte, in the folder of a listed commit or of its first parent - what the comparisons of listed commits are
    built from - or of the HEAD the window was read at, the manuscript on screen. A range's old side may also hold what
    a commit of the folder's own history made of a file (_history_files): it is where two lines parted, and what
    neither dropped may have changed on both since. Not looked for are pictures (REVISION_NAMED_FILES), taken as they
    are for a listed commit, and files under a dot-named part or in the state folder (left_out, RevisionSpec), which no
    snapshot copies. None when git cannot tell. windows keeps the answer with the rows, for this source: two documents
    of one folder share the rows, not always the build root."""

    def read(head: str) -> str | None:
        """Ask git."""
        return _read_folder_in_history(repo, source, rows, commit, head, left_out, alone)

    question = ("old folder" if alone else "folder", source, commit, *left_out.names)
    found = read("HEAD") if windows is None else windows.answer(rows, question, read)
    return None if found is None else bool(found)


def _read_folder_in_history(
    repo: Path, source: str, rows: Sequence[Json], commit: str, head: str, left_out: StateNames, alone: bool
) -> str | None:
    """folder_in_history's git reads: commit when every file is found, "" when one is not, None when git cannot tell."""
    base = commit if alone else revision_first_parent(repo, commit)
    if not base:
        return None
    shown: set[bytes] = set()
    for side in dict.fromkeys((base, commit)):
        files = _folder_files(repo, source, side, left_out)
        if files is None:
            return None
        shown |= files
    prefix = "" if source == "." else source + "/"
    parents: list[list[str]] = [row["parents"][:1] for row in rows]
    commits = dict.fromkeys([_row_id(row) for row in rows] + [first for old in parents for first in old])
    # --full-history --sparse: git drops a commit whose folder is the same as a parent's, a merge above all, from a list
    # limited to paths - in some versions (2.34, 2.56) even from one that walks nothing - and its files with it.
    cmd = ["rev-list", "--objects", "--no-object-names", "--no-walk", "--full-history", "--sparse"]
    folder = [":(literal)" + source] if prefix else []
    folder += dot_excludes(prefix) + state_excludes(repo, left_out)
    readable = _read_git([*cmd, *commits, head, "--", *folder], repo, GIT_TIMEOUT, READABLE_FILES_MAX)
    if readable is None:
        return None
    shown.difference_update(readable.split())
    if shown and alone:
        ids = _history_ids(repo, folder, head)
        made = None if ids is None else _history_files(repo, folder, head, ids)
        if made is None:
            return None
        shown -= made
    return "" if shown else commit


def _folder_files(repo: Path, source: str, commit: str, left_out: StateNames) -> set[bytes] | None:
    """The object ids of the files a comparison's snapshot copies from the folder source of commit, but for pictures;
    None when git cannot tell."""
    prefix = "" if source == "." else source + "/"
    cmd = ["ls-tree", "-r", "-z", commit, *(["--", ":(literal)" + source] if prefix else [])]
    tree = _read_git(cmd, repo, GIT_TIMEOUT, FOLDER_FILES_MAX)
    if tree is None:
        return None
    found: set[bytes] = set()
    for row in tree.split(b"\0"):
        meta, _, name = row.partition(b"\t")
        named = name.decode("utf-8", "surrogateescape")
        path = named[len(prefix) :]
        if (
            path
            and not left_out.hold(named)
            and not dot_named(path)
            and Path(path).suffix.lower() not in REVISION_NAMED_FILES
        ):
            found.add(meta.split()[2])
    return found


def history_page(rows: Sequence[Json], page: HistoryPage) -> Json | CommitNotRecent:
    """The page of rows (newest first) after the row page.before, at most page.limit of them, and whether more rows
    follow: {revisions, more}; CommitNotRecent when before is not one of rows. Pure."""
    at = 0
    if page.before is not None:
        ids = [row["id"] for row in rows]
        if page.before not in ids:
            return CommitNotRecent()
        at = ids.index(page.before) + 1
    return {"revisions": list(rows[at : at + page.limit]), "more": len(rows) > at + page.limit}


def revision_history(
    D: RevisionDoc,
    files: Sequence[Path] | None = None,
    page: HistoryPage | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
) -> Json | CommitNotRecent:
    """GET /api/revisions: the document's manuscript commits from its history window (revision_window, ancestry order),
    each {id, date, subject, author, time, parents}, or available: false when it has no history. Without page, the
    first REVISION_RECENT rows and the two keys {available, revisions}; with page, that page of the window
    (history_page) with `more` added, or CommitNotRecent for a before outside it. A document with more history files
    than HISTORY_PATHS_MAX (TooManyFiles) answers available false with reason too_many_files and that limit, so the
    viewer can say why, and one whose history git did not list (HistoryUnread) with the reason of UNREAD_REASONS. shallow
    (true) is added when the window ends where the repository was cut off (a clone with --depth): older commits exist,
    and the last ones here show every line as new. files are a figure or Markdown document's history files (revision_scope); None for a LaTeX
    document, whose history leaves out apart (revision_scope). windows keeps the window per HEAD."""
    window = revision_window(D, files, windows, apart)
    none: Json = {"available": False, "revisions": []}
    match window:
        case TooManyFiles():
            return {**none, "reason": "too_many_files", "limit": HISTORY_PATHS_MAX}
        case HistoryUnread():
            return {**none, "reason": UNREAD_REASONS[type(window)]}
        case NoHistory():
            return none
        case (repo, paths, rows):
            if not rows and not _has_history(repo, paths):
                return none
    cut: Json = {"shallow": True} if len(rows) < REVISION_HISTORY_MAX and _is_shallow(repo) else {}
    if page is None:
        return {"available": True, "revisions": rows[:REVISION_RECENT], **cut}
    paged = history_page(rows, page)
    return paged if isinstance(paged, CommitNotRecent) else {"available": True, **paged, **cut}


def _is_shallow(repo: Path) -> bool:
    """Whether the history of repo was cut off when it was fetched, so that commits lack parents they have elsewhere."""
    rc, out, _ = git(["rev-parse", "--is-shallow-repository"], repo)
    return rc == 0 and out.strip() == "true"


def _has_history(repo: Path, paths: Sequence[str]) -> bool:
    """Whether git can list the pathspec's history in repo at all: an empty window is a repository whose commits hold
    nothing of the document (available true) or one without a commit (false)."""
    rc, _, _ = git(["-C", str(repo), "log", "-1", "--format=%H", "--"] + list(paths), repo)
    return rc == 0


OLD_SIDE_TEXT = "text"  # old_side_text: the history has the text of a merge base, but not the commit
# git's id of a tree without files, known to every repository, by the length of the repository's ids
_EMPTY_TREE = {
    40: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    64: "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}


class RangeEnds(NamedTuple):
    """The two sides a range compares: old, the commit the diff starts from (the requested base, or the merge base when
    base is not an ancestor of the head), merge_base that merge base (None when base itself is used), and head."""

    old: str
    head: str
    merge_base: str | None


def window_base(rows: Sequence[Json], base: str) -> bool:
    """Whether base may be a range's base: a commit of the window rows, or the first parent of one (what "from this
    commit" sends, even when that parent did not touch the manuscript). Pure."""
    return any(row["id"] == base or row["parents"][:1] == [base] for row in rows)


def outside_base(repo: Path, paths: Sequence[str], base: str) -> CommitNotRecent | BaseTooOld:
    """Why base (a whole commit id that window_base refused) cannot be a range's base: BaseTooOld when it is this document's
    commit beyond the window - an ancestor of HEAD that changed the pathspec paths - else CommitNotRecent. Says only
    whether the commit is in the document's own history, never what it holds."""
    rc, _, _ = git(["merge-base", "--is-ancestor", base, "HEAD"], repo)
    if rc != 0:
        return CommitNotRecent()
    rc, out, _ = git(["rev-list", "-1", base, "--"] + list(paths), repo)
    return BaseTooOld() if rc == 0 and out.strip() == base else CommitNotRecent()


def resolve_range(repo: Path, base: str, head: str) -> RangeEnds | BaseAfterHead | NoMergeBase | DiffFailed:
    """The sides a range from base to head compares: base itself when it is head or an ancestor of head; the merge base
    of the two when base is on another line (like a three-dot comparison); BaseAfterHead when base descends from head,
    NoMergeBase when the two share no ancestor, DiffFailed when git cannot tell. Both are whole commit ids the caller has
    checked against the history window."""
    if base == head:
        return RangeEnds(base, head, None)
    rc, _, _ = git(["merge-base", "--is-ancestor", base, head], repo)
    if rc == 0:
        return RangeEnds(base, head, None)
    if rc != 1:
        return DiffFailed()
    rc, _, _ = git(["merge-base", "--is-ancestor", head, base], repo)
    if rc == 0:
        return BaseAfterHead()
    if rc != 1:
        return DiffFailed()
    rc, out, _ = git(["merge-base", base, head], repo)
    mb = out.strip()
    if rc == 1 or (rc == 0 and not mb):
        return NoMergeBase()
    if rc != 0 or not REVISION_ID_RE.fullmatch(mb):
        return DiffFailed()
    return RangeEnds(mb, head, mb)


def old_side_text(
    repo: Path, paths: Sequence[str], rows: Sequence[Json], commit: str, windows: WindowCache | ImageWindow | None
) -> str | None:
    """Whether a range may start at commit, a merge base that git chose and no request named: commit itself when it is of
    the document's history or a request may name it (window_base), OLD_SIDE_TEXT when only what its files of paths hold
    is in that history, "" when a file of it is not, None when git cannot tell (read_old_side_text). windows keeps the
    answer with the rows, as for merged_source."""
    if window_base(rows, commit):
        return commit

    def read(head: str) -> str | None:
        """Ask git."""
        return read_old_side_text(repo, paths, commit, head)

    return read("HEAD") if windows is None else windows.answer(rows, ("old side", commit), read)


def read_old_side_text(repo: Path, paths: Sequence[str], commit: str, head: str) -> str | None:
    """old_side_text's git reads, in the history `git log head -- <paths>` lists, however old: the window bounds what a
    request may name, not how long ago two lines parted. An edit that every line dropped in its merges is in no such
    list although it is an ancestor of both ends, and only as their merge base would its text be read. The files are
    judged by what they hold, each byte for byte that of a commit of the history: a squashed or restored text is the
    same text in a commit the history leaves out. A commit without a file of paths has nothing to print."""
    ids = _history_ids(repo, paths, head)
    if ids is None:
        return None
    if commit.encode() in ids:
        return commit
    files = _read_git(
        ["diff-tree", "-r", "--no-renames", _EMPTY_TREE[len(commit)], commit, "--", *paths],
        repo,
        GIT_TIMEOUT,
        FOLDER_FILES_MAX,
    )
    readable = None if files is None else _history_files(repo, paths, head, ids)
    if files is None or readable is None:
        return None
    return OLD_SIDE_TEXT if all(file in readable for _, file in _new_files(files)) else ""


_HISTORY = ("log", "--format=%H", "--no-show-signature", "--encoding=UTF-8")


def _history_ids(repo: Path, paths: Sequence[str], head: str) -> frozenset[bytes] | None:
    """The commits `git log head -- <paths>` lists, all of them, or None when git cannot tell."""
    listed = _read_git([*_HISTORY, head, "--", *paths], repo, GIT_TIMEOUT, READABLE_FILES_MAX)
    return None if listed is None else frozenset(listed.split())


def _history_files(repo: Path, paths: Sequence[str], head: str, ids: frozenset[bytes]) -> frozenset[bytes] | None:
    """The object ids of every file of paths that the commits ids (_history_ids) hold, or None when git cannot tell.

    That is what these commits made of the files: a file a listed commit did not change came from a parent, whose line
    the list follows. Two git options read it wrong: a diff of merges against each parent also walks the commits the
    list leaves out, so only the files under a listed id count, and `rev-list --objects` leaves out what a pathspec with
    a wildcard matches in a subfolder."""
    changes = ["--raw", "--no-abbrev", "--diff-merges=separate", "--root", "--no-renames"]
    walked = _read_git([*_HISTORY, *changes, head, "--", *paths], repo, GIT_TIMEOUT, READABLE_FILES_MAX)
    return None if walked is None else frozenset(file for source, file in _new_files(walked) if source in ids)


def _new_files(listed: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Each file of a raw diff read without -z, as the commit id above it (b"" when none is) and its object id after the
    change. A file is one line, ":<mode> <mode> <before> <after> <letter>", a tab and its path, where git quotes a line
    end; any other line is a commit id."""
    source = b""
    for line in listed.split(b"\n"):
        if line.startswith(b":"):
            yield source, line.split(maxsplit=4)[3]
        elif line:
            source = line


def window_range(
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[Json],
    commit: str,
    base: str,
    windows: WindowCache | ImageWindow | None,
) -> RangeEnds | CommitNotRecent | DiffFailed | RangeRefusal:
    """The resolved ends of the range base..commit, commit being one of the window rows: base must be one of them or the
    first parent of one (window_base; otherwise outside_base says why); then resolve_range. A merge base is the old side
    only when its text is in the document's history (old_side_text), else CommitNotRecent."""
    if not window_base(rows, base):
        return outside_base(repo, paths, base)
    match resolve_range(repo, base, commit):
        case RangeEnds(merge_base=str() as chosen) as ends:
            found = old_side_text(repo, paths, rows, chosen, windows)
            if found is None:
                return DiffFailed()
            return ends if found else CommitNotRecent()
        case (RangeEnds() | BaseAfterHead() | NoMergeBase() | DiffFailed()) as answer:
            return answer


def range_ends(
    D: RevisionDoc,
    commit: str,
    base: str,
    files: Sequence[Path] | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
) -> tuple[Path, list[str], RangeEnds] | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """The repository, pathspec and resolved ends of document D's range base..commit: commit must be in the history
    window (revision_window of files and apart); base and the old side are window_range's."""
    window = revision_window(D, files, windows, apart)
    if isinstance(window, NoHistory):
        return window
    repo, paths, rows = window
    if commit not in {row["id"] for row in rows}:
        return CommitNotRecent()
    ends = window_range(repo, paths, rows, commit, base, windows)
    return ends if not isinstance(ends, RangeEnds) else (repo, paths, ends)


def parse_numstat(raw: bytes) -> list[Json]:
    """`git diff --numstat -z -M` output as [{path, old_path?, add, del}] in git's order: old_path only for a rename or
    copy, add and del the changed line counts (None for a binary file). Paths are decoded as UTF-8 with replacement.
    Pure."""
    out: list[Json] = []
    fields = raw.split(b"\0")
    i = 0
    while i < len(fields):
        head = fields[i]
        i += 1
        if not head:
            continue
        add, _, rest = head.partition(b"\t")
        dele, _, path = rest.partition(b"\t")
        row: Json = {}
        if path:
            row["path"] = path.decode("utf-8", errors="replace")
        else:  # a rename: the old and the new path follow as two fields
            old, new = fields[i : i + 2] if i + 1 < len(fields) else (b"", b"")
            i += 2
            row["path"] = new.decode("utf-8", errors="replace")
            row["old_path"] = old.decode("utf-8", errors="replace")
        row["add"] = int(add) if add.isdigit() else None
        row["del"] = int(dele) if dele.isdigit() else None
        out.append(row)
    return out


def _stop_git_group(proc: subprocess.Popen[bytes]) -> None:
    """Stop a streamed Git command and its descendants; an already exited group needs no cleanup."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


def _read_capped(cmd: list[str], repo: Path) -> tuple[bytes, bool] | DiffFailed | DiffUnavailable:
    """The stdout of `git <cmd>` cut at REVISION_DIFF_MAX bytes and whether it was longer (the process group is stopped
    as soon as it is), within GIT_TIMEOUT seconds. DiffFailed when git exits with an error before the cap,
    DiffUnavailable when it cannot start or runs out of time."""
    cap = scope_REVISION_DIFF_MAX
    chunks: list[bytes] = []
    try:
        with open_git(cmd, repo) as proc:
            assert proc.stdout is not None  # stdout=PIPE
            size = 0
            deadline = time.monotonic() + GIT_TIMEOUT
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    while size <= cap:
                        ready = sel.select(max(0, deadline - time.monotonic()))
                        if not ready:
                            raise subprocess.TimeoutExpired(git_command(cmd), GIT_TIMEOUT)
                        part = os.read(proc.stdout.fileno(), min(65536, cap + 1 - size))
                        if not part:
                            break
                        chunks.append(part)
                        size += len(part)
                too_large = size > cap
                if too_large:
                    _stop_git_group(proc)
                proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            except (OSError, subprocess.TimeoutExpired):
                _stop_git_group(proc)
                proc.wait()
                raise
            if proc.returncode != 0 and not too_large:
                return DiffFailed()
    except (OSError, subprocess.TimeoutExpired):
        return DiffUnavailable()
    return b"".join(chunks)[:cap], too_large


def revision_diff(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    files: Sequence[Path] | None = None,
    base: str | None = None,
    apart: Sequence[Path] = (),
    image_window: ImageWindow | None = None,
) -> Json | DiffRefusal | RangeRefusal:
    """GET /api/revision-diff: the selected commit's unified diff against its first parent (a merge too, as in the
    comparison PDF; a root commit against nothing) (commit is a whole commit id, checked by the request parser). With pin
    (v0.3), an additive `scope` says which of its hunks belong to that pin (scope_payload); the whole-commit `diff` is
    returned unchanged either way. With base (issue #188, never together with pin - the request parser refuses that),
    the range's answer instead (range_diff). Only a commit of the document's history (in_history) is read; DiffFailed
    also says that git could not tell whether commit is one. files are a figure or Markdown document's history files,
    which scope both the list and the diff (revision_scope); None for a LaTeX document, whose list and diff leave out
    apart (revision_scope). A HWP or Word document's diff is of its paragraphs (paragraph_change), with what
    paragraph_answer adds."""
    if base is not None:
        return range_diff(D, commit, base, files, image_window or ctx.windows, apart, cache=ctx.cache)
    window = revision_window(D, files, image_window or ctx.windows, apart)
    if isinstance(window, NoHistory):
        return window
    repo, paths, rows = window
    # Only read commits of the current document's history. Never exposes arbitrary Git objects or another document's history.
    readable = in_history(repo, paths, rows, commit, image_window or ctx.windows)
    if readable is None:
        return DiffFailed()
    if not readable:
        return CommitNotRecent()
    if D.numbers_paragraphs:
        return _paragraph_diff(D, repo, paths, rows, commit, pin, ctx)
    cmd = [
        "-C",
        str(repo),
        "show",
        "--format=",
        "-m",  # a merge is shown against its parents one by one (not as a combined diff, which is usually empty) ...
        "--first-parent",  # ... and only against the first, as the comparison PDF does; no effect on other commits
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--unified=3",
        commit,
        "--",
    ] + paths
    read = _read_capped(cmd, repo)
    if not isinstance(read, tuple):
        return read
    out: Json = {"id": commit, "diff": read[0].decode("utf-8", errors="replace"), "truncated": read[1]}
    if pin is not None:
        base = revision_first_parent(repo, commit)
        sc = revision_pin_scope(D, repo, paths, base, commit, pin, rows, ctx) if base else _unscoped(D, repo, pin, ctx)
        if isinstance(sc, PinNotInDoc):
            return sc
        out["scope"] = scope_payload(sc)
    return out


def _unscoped(D: RevisionDoc, repo: Path, pin: int, ctx: RevisionContext) -> PinScope | PinNotInDoc:
    """The scope of a pin of document D in a commit whose files cannot be told apart for it: the whole commit."""
    projection = ctx.pins(pin, D.key, lambda path: _repo_rel(D, repo, path))
    return PinNotInDoc() if projection is None else PinScope(projection.id, "commit", "none", 0, 0)


def pin_diff(
    D: RevisionDoc,
    pin: int,
    ctx: RevisionContext,
    files: Sequence[Path] | None = None,
    apart: Sequence[Path] = (),
    image_window: ImageWindow | None = None,
) -> Json | DiffRefusal | RangeRefusal:
    """GET /api/revision-diff with pin and no commit: the pin-scoped diff (revision_diff) of the commit the pin's
    close_ref names (referenced_commit) - its id says which. PinNotInDoc for a pin D does not have, CommitNotRecent when
    the reference names no commit of the document's history, DiffFailed when git cannot tell. files, apart and
    image_window are revision_diff's."""
    match revision_window(D, files, image_window or ctx.windows, apart):
        case NoHistory() as missing:
            return missing
        case (repo, paths, rows):
            pass
    projection = ctx.pins(pin, D.key, lambda path: _repo_rel(D, repo, path))
    if projection is None:
        return PinNotInDoc()
    commit = referenced_commit(repo, paths, rows, projection.close_ref, image_window or ctx.windows)
    if commit is None:
        return DiffFailed()
    if not commit:
        return CommitNotRecent()
    return revision_diff(D, commit, pin, ctx, files, None, apart, image_window)


def range_diff(
    D: RevisionDoc,
    commit: str,
    base: str,
    files: Sequence[Path] | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
    *,
    cache: ScopeCache,
) -> Json | DiffRefusal | RangeRefusal:
    """GET /api/revision-diff with base: the cumulative diff of the manuscript from the range's old side to commit
    (range_ends: base, or the merge base for a base on another line), renames paired (-M, ranges only), cut like a
    commit's. The answer adds base (the old side used), merge_base (only when the merge base was used), commits (the
    number of the document's commits in the range), commit_ids (those commits in ancestry order, at most
    REVISION_HISTORY_MAX - what the viewer paints) and files ([{path, old_path?, add, del}], complete even when diff is cut). An
    empty range (base == commit) answers an empty diff, commits 0 and no commit ids or files. files and apart scope
    the range as they scope the history (revision_scope). A HWP or Word document's range is one of its paragraphs
    (paragraph_change), read in one of cache's slots; add and del then count paragraphs."""
    found = range_ends(D, commit, base, files, windows, apart)
    if not isinstance(found, tuple):
        return found
    repo, paths, ends = found
    tail: Json = {"base": ends.old}
    if ends.merge_base is not None:
        tail["merge_base"] = ends.merge_base
    if ends.old == commit:
        return {"id": commit, "diff": "", "truncated": False, **tail, "commits": 0, "commit_ids": [], "files": []}
    if D.numbers_paragraphs:
        found = _paragraph_range(repo, paths, ends.old, commit, cache)
    else:
        found = _file_range(repo, paths, ends.old, commit)
    if not isinstance(found, dict):
        return found
    span = "%s..%s" % (ends.old, commit)
    rc, listed, _ = git(["rev-list", "--topo-order", span, "--"] + paths, repo)
    every = listed.split()
    if rc != 0 or not all(map(REVISION_ID_RE.fullmatch, every)):
        return DiffUnavailable()
    ids = every[:REVISION_HISTORY_MAX]
    match windows:
        case WindowCache() | None:
            extra = 0
        case ImageWindow():
            ids, extra = windows.range_ids(repo, span, ids)
            if windows.images.limited:
                tail["images_limited"] = True
    return {"id": commit, **found, **tail, "commits": len(every) + extra, "commit_ids": ids}


def _file_range(repo: Path, paths: Sequence[str], old: str, commit: str) -> Json | DiffFailed | DiffUnavailable:
    """The diff, truncated and files of range_diff's answer as git compares the two commits."""
    cmd = [
        "-C",
        str(repo),
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "-M",
        "--unified=3",
        old,
        commit,
        "--",
        *paths,
    ]
    read = _read_capped(cmd, repo)
    if not isinstance(read, tuple):
        return read
    stat = _read_git(
        ["diff", "--numstat", "-z", "-M", "--no-ext-diff", old, commit, "--", *paths],
        repo,
        GIT_TIMEOUT,
        RANGE_FILES_MAX,
    )
    if stat is None:
        return DiffUnavailable()
    return {"diff": read[0].decode("utf-8", errors="replace"), "truncated": read[1], "files": parse_numstat(stat)}


# ---------------------------------------------------------------- the paragraphs of a HWP or Word document


@dataclass(frozen=True)
class Compared:
    """A document's two versions as one FileChange whose lines are its paragraphs. It has no blocks when both sides hold
    the same content, and one side has no path when the document is not there."""

    file: FileChange


@dataclass(frozen=True)
class OnlyFormat:
    """The two contents differ and their paragraphs do not: the change is in the formatting, the pictures, the shape of a
    table or whatever else the paragraphs do not hold. file has no blocks."""

    file: FileChange


@dataclass(frozen=True)
class SidesUnread:
    """The paragraphs of at least one side cannot be read, so nothing is compared. None for a side that can."""

    old: Unread | None
    new: Unread | None


ParagraphChange: TypeAlias = Compared | OnlyFormat | SidesUnread


def paragraph_change(repo: Path, rel: str, old: str | None, new: str) -> ParagraphChange:
    """What happened to the HWP or Word document rel (repository-relative) between the commits old (None: before the
    first commit) and new. Git holds a binary file, so both contents are read from it and compared by their paragraphs."""
    before = NotThere() if old is None else paragraphs_at(_read_git, repo, old, rel)
    after = paragraphs_at(_read_git, repo, new, rel)
    match before:
        case ParagraphsAt() | NotThere():
            match after:
                case ParagraphsAt() | NotThere():
                    return _compared(rel, before, after)
                case NotAFile() | NotRead() | FileTooLarge() | Unreadable() as why:
                    return SidesUnread(None, why)
        case NotAFile() | NotRead() | FileTooLarge() | Unreadable() as why:
            match after:
                case ParagraphsAt() | NotThere():
                    return SidesUnread(why, None)
                case NotAFile() | NotRead() | FileTooLarge() | Unreadable() as also:
                    return SidesUnread(why, also)


def _compared(rel: str, before: ParagraphsAt | NotThere, after: ParagraphsAt | NotThere) -> Compared | OnlyFormat:
    """The two versions of the document rel compared. Pure."""
    old_path, old_mode, old_oid, old = _place(rel, before)
    new_path, new_mode, new_oid, new = _place(rel, after)
    blocks = tuple(scope_Block(*stretch) for stretch in changed_stretches(old, new))
    file = FileChange(old_path, new_path, old, new, blocks, False, (old_mode, new_mode))
    return OnlyFormat(file) if old_oid and new_oid and old_oid != new_oid and not blocks else Compared(file)


def _place(rel: str, side: ParagraphsAt | NotThere) -> tuple[str | None, str, str, tuple[bytes, ...]]:
    """(path, mode, content id, lines) of one side as FileChange has them for a file that is there or is not. Pure."""
    match side:
        case ParagraphsAt(mode, oid, lines):
            return rel, mode, oid, lines
        case NotThere():
            return None, "", "", ()


def paragraph_answer(change: ParagraphChange) -> Json:
    """The diff and truncated of GET /api/revision-diff for a HWP or Word document: a patch in git's own form whose line N
    is paragraph N, cut like any other. When there is none to show, one more field says why: format_only (true) when the
    paragraphs are the same and the document is not, or unread ({old?, new?}, each {reason, ...}) naming the sides whose
    paragraphs could not be read. Pure."""
    match change:
        case OnlyFormat():
            return {"diff": "", "truncated": False, "format_only": True}
        case SidesUnread(old, new):
            unread = {side: unread_json(why) for side, why in (("old", old), ("new", new)) if why is not None}
            return {"diff": "", "truncated": False, "unread": unread}
        case Compared(file):
            blocks = {(0, index) for index in range(len(file.blocks))}
            differs = blocks or file.old_path != file.new_path or file.modes[0] != file.modes[1]
            patch = scoped_patch([file], blocks, bool(blocks))[0].encode() if differs else b""
            cut = patch[:scope_REVISION_DIFF_MAX].decode("utf-8", errors="ignore")
            return {"diff": cut, "truncated": len(patch) > scope_REVISION_DIFF_MAX}


def _read_paragraph_change(
    repo: Path, paths: Sequence[str], old: str | None, new: str, cache: ScopeCache
) -> ParagraphChange | NoHistory | DiffUnavailable:
    """paragraph_change for the one document the history pathspec paths names, within one of cache's slots: a document may
    be large, and both versions are in memory at once. DiffUnavailable when no slot came free in time."""
    rel = _literal_path(paths)
    if rel is None:
        return NoHistory()
    with cache.slot() as got:
        return paragraph_change(repo, rel, old, new) if got else DiffUnavailable()


def _paragraph_diff(
    D: RevisionDoc,
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[Json],
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
) -> Json | NoHistory | DiffUnavailable | PinNotInDoc:
    """revision_diff for a HWP or Word document: commit, already checked against its history, against its first parent."""
    parents = _parents(repo, commit)
    if parents is None:
        return DiffUnavailable()
    base = parents[0] if parents else None
    match _read_paragraph_change(repo, paths, base, commit, ctx.cache):
        case NoHistory() | DiffUnavailable() as refused:
            return refused
        case Compared() | OnlyFormat() | SidesUnread() as change:
            out: Json = {"id": commit, **paragraph_answer(change)}
    if pin is None:
        return out
    match change:
        case Compared(file) | OnlyFormat(file) if base is not None:
            scope = revision_pin_scope(D, repo, paths, base, commit, pin, rows, ctx, [file])
        case Compared() | OnlyFormat() | SidesUnread():
            scope = _unscoped(D, repo, pin, ctx)
    match scope:
        case PinNotInDoc():
            return scope
        case PinScope():
            return {**out, "scope": scope_payload(scope)}


def _paragraph_range(
    repo: Path, paths: Sequence[str], old: str, commit: str, cache: ScopeCache
) -> Json | NoHistory | DiffUnavailable:
    """The diff, truncated and files of range_diff's answer for a HWP or Word document, with what paragraph_answer adds.
    The one row of files counts the paragraphs taken out and put in, or has null for both when a side cannot be read;
    there is no row when the document is the same on both sides."""
    match _read_paragraph_change(repo, paths, old, commit, cache):
        case NoHistory() | DiffUnavailable() as refused:
            return refused
        case SidesUnread() as change:
            files: list[Json] = [{"path": _literal_path(paths), "add": None, "del": None}]
        case OnlyFormat(file) as change:
            files = [{"path": file.new_path, "add": 0, "del": 0}]
        case Compared(file) as change:
            row = {
                "path": file.new_path or file.old_path,
                "add": sum(block.new_n for block in file.blocks),
                "del": sum(block.old_n for block in file.blocks),
            }
            same = file.old_path == file.new_path and not file.blocks and file.modes[0] == file.modes[1]
            files = [] if same else [row]
    return {**paragraph_answer(change), "files": files}


# ---------------------------------------------------------------- both sides of a browser-drawn document (the rendered compare)

# The most bytes of one side GET /api/revision-source reads and sends: GET /api/source's limit
# (limn.documents.source.SOURCE_MAX_BYTES, ADR-0025 D7), so a side the viewer could not draw as the current source is never
# read either. tests/contracts keep the two equal.
REVISION_SOURCE_MAX = 1_048_576


def _side_text(repo: Path, sha: str, rel: str) -> str | Json | None:
    """The document's file rel (repository-relative) as it is at commit sha, as UTF-8 text; None when the file is not in that commit.
    A side that cannot be drawn is {reason, ...} instead of lines, named as the API names its refusals: source_too_large (with bytes and limit, never read past
    the size git reports), source_not_utf8, not_a_file (a symlink or a submodule at that path), source_unreadable (git
    could not read it - in a partial clone, a blob that is not here; HTTP reads never fetch it, limn.platform.git).

    Read by file_at within REVISION_SOURCE_MAX bytes. sha is a whole commit id the caller checked against the history window."""
    match file_at(_read_git, repo, sha, rel, REVISION_SOURCE_MAX):
        case NotThere():
            return None
        case NotAFile() | NotRead() | FileTooLarge() as why:
            return {**unread_json(why)}
        case FileAt(_, _, raw):
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"reason": "source_not_utf8"}


def _side_lines(repo: Path, sha: str, rel: str, windows: WindowCache | ImageWindow | None) -> Json | None:
    """Number a Git side like the current document and optionally describe its own references."""
    result = _side_text(repo, sha, rel)
    match result:
        case dict() | None:
            return result
        case str() as text:
            starts = git_line_starts(text)
            side: Json = {"lines": split_lines(text), **({"git_line_starts": starts} if starts else {})}
            match windows:
                case WindowCache() | None:
                    pass
                case ImageWindow():
                    side.update(windows.images.metadata(repo, sha, text))
            return side


def git_line_starts(text: str) -> list[list[int]]:
    """Where git's lines of text (counted on "\\n" alone, as a hunk header counts them) start among its screen lines (the
    lines split_lines() gives, as every side and GET /api/source number them): the pairs [git line, screen line], 1-based,
    at which the difference between the two numbers changes - from git line g0 on, git line g starts on screen line
    s0 + (g - g0) - the first always [1, 1]. [] when the two agree on every line (no lone CR, the one line end git does
    not split on). A git line ends on the screen line before the next git line starts; so the last git line
    ends too, the line after it - git's line count + 1 - starts after the last screen line (screen line count + 1), which
    is a pair of its own when the last git line holds more than one screen line, with a final newline or without. Pure."""
    pairs: list[list[int]] = []
    git_line, starts_git_line, screen = 1, True, 0
    for screen, piece in enumerate(split_lines_with_ends(text), 1):
        if starts_git_line and (not pairs or screen - git_line != pairs[-1][1] - pairs[-1][0]):
            pairs.append([git_line, screen])
        starts_git_line = piece.endswith("\n")  # LF or CRLF: git's line ends here too
        git_line += starts_git_line
    end_git = git_line if starts_git_line else git_line + 1  # the line after the last, as if one more line followed
    if pairs and screen + 1 - end_git != pairs[-1][1] - pairs[-1][0]:
        pairs.append([end_git, screen + 1])
    return pairs if len(pairs) > 1 else []


def _literal_path(paths: Sequence[str]) -> str | None:
    """The one repository-relative path a single-file history pathspec names (_files_scope over one file: one
    ':(literal)<rel>' include, then excludes only - files_pathspec, dot_excludes), or None for any other pathspec
    (several files, none, a LaTeX document's patterns). Pure."""
    named = [p[len(":(literal)") :] for p in paths if p.startswith(":(literal)")]
    return named[0] if len(named) == 1 and named[0] not in ("", ".") else None


class SourcePair(NamedTuple):
    """The registered source path and the two authorized commits, after range resolution."""

    repo: Path
    rel: str
    old: str | None
    tail: Json


def _source_pair(
    D: RevisionDoc, commit: str, base: str | None, files: Sequence[Path], windows: WindowCache | ImageWindow | None
) -> SourcePair | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """Authorize both source and asset reads with exactly the same document, window and merge-base rules."""
    if base is not None:
        found = range_ends(D, commit, base, files, windows)
        if not isinstance(found, tuple):
            return found
        repo, paths, ends = found
        old: str | None = ends.old
        tail: Json = {"merge_base": ends.merge_base} if ends.merge_base is not None else {}
    else:
        window = revision_window(D, files, windows)
        if isinstance(window, NoHistory):
            return window
        repo, paths, rows = window
        readable = in_history(repo, paths, rows, commit, windows)
        if readable is None:
            return DiffFailed()
        if not readable:
            return CommitNotRecent()
        parent = revision_first_parent(repo, commit)
        if parent is None:
            return DiffFailed()
        old, tail = parent or None, {}
    # Both sides are read at the very path the history window lists the commits of: the document's file as it was
    # registered (_files_scope, registered_file), one literal pathspec. Nothing is resolved again here, so a folder that
    # is now a symlink - to a dot-named folder, another folder or another repository - never names another file.
    rel = _literal_path(paths)
    if rel is None:
        return NoHistory()
    return SourcePair(repo, rel, old, tail)


def revision_asset(
    doc: Doc, commit: str, base: str | None, files: Sequence[Path], windows: ImageWindow, side: str, ref: int
) -> ImageRead | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """Re-establish the selected side and ordinal before reading any historical picture bytes."""
    pair = _source_pair(doc, commit, base, files, windows)
    match pair:
        case (
            NoHistory()
            | CommitNotRecent()
            | DiffFailed()
            | BaseAfterHead()
            | NoMergeBase()
            | EmptyRange()
            | BaseTooOld()
        ):
            return pair
        case SourcePair(repo, rel, old, _):
            sha = old if side == "old" else commit
            if sha is None:
                return MissingImage()
            match _side_text(repo, sha, rel):
                case str() as text:
                    return windows.images.asset(repo, sha, text, ref)
                case dict() | None:
                    return MissingImage()


def revision_sources(
    D: RevisionDoc,
    commit: str,
    base: str | None,
    files: Sequence[Path],
    windows: WindowCache | ImageWindow | None = None,
) -> Json | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """GET /api/revision-source: a browser-drawn document's own file (files: its one history file) on the two sides the
    source diff compares - the commit's first parent (no side for a root commit) and the commit, or with base the range's
    old side (range_ends: base, or the merge base of a base on another line) and the commit - each side as _side_lines
    gives it ({lines, git_line_starts?}). The viewer draws both and marks the blocks that changed (docs/superpowers/specs/2026-11-05-markdown-rendered-
    compare.md). Only a commit of the document's history (in_history) is read, and base under the range's rules, so no other
    object of the repository is named. Answers {id, base, merge_base?, path, old, new}: base the old side's SHA-1 (None
    for a root commit), path the file's repository-relative path as it was registered (the history window's own),
    old/new the sides (None: the file is not there - added or deleted by the commit, or a folder on its path is a
    symlink in that commit). An empty range (base == commit) has the same side twice. Reads only."""
    pair = _source_pair(D, commit, base, files, windows)
    match pair:
        case (
            NoHistory()
            | CommitNotRecent()
            | DiffFailed()
            | BaseAfterHead()
            | NoMergeBase()
            | EmptyRange()
            | BaseTooOld()
        ):
            return pair
        case SourcePair(repo, rel, old, tail):
            return {
                "id": commit,
                "base": old,
                **tail,
                "path": rel,
                "old": None if old is None else _side_lines(repo, old, rel, windows),
                "new": _side_lines(repo, commit, rel, windows),
            }


def matching_pin_changes(pin: PinProjection, head: str, named: str | None) -> Sequence[PinChange]:
    """The pin's recorded changes that count on commit head: all of them when head is the commit its close_ref names
    (named: referenced_commit), else none - on any other commit the pin's own range decides. Pure."""
    return pin.changes if named == head else ()


_REF_SHA_RE = re.compile(r"\b[0-9a-f]{7,64}\b", re.ASCII)
_REF_PR_RE = re.compile(r"#(\d+)", re.ASCII)


def ref_commit(ref: object, revisions: Sequence[Record]) -> str | None:
    """The commit a close reference names, among revisions (the history window rows, in their order): a 7-64 digit hash
    is looked for in every row, a PR number only in the first REVISION_RECENT - a hash names one commit wherever it is, a
    #N deeper in the history is another PR's. A number is first looked for as the subject of its own merge has it, then
    anywhere in a subject (_pull_forms). The viewer's matchRevision applies the same rule (tests compare the two).
    Pure."""
    text = ref if isinstance(ref, str) else ""
    for token in _REF_SHA_RE.findall(text):
        for revision in revisions:
            if str(revision["id"]).startswith(token):
                return str(revision["id"])
    for forms in _pull_forms(text):
        for form in forms:
            found = _recent_subject(form, revisions)
            if found is not None:
                return found
    return None


def _recent_subject(form: re.Pattern[str], revisions: Sequence[Record]) -> str | None:
    """The first of the REVISION_RECENT newest revisions whose subject has form. Pure."""
    for revision in revisions[:REVISION_RECENT]:
        if form.search(revision.get("subject") or ""):
            return _row_id(revision)
    return None


def _pull_forms(text: str) -> list[tuple[re.Pattern[str], re.Pattern[str]]]:
    """What finds each pull request number of a close reference in a commit's subject, in the reference's order: first
    the subject GitHub gives the merge itself (`Merge pull request #N` at its start, a squash's `(#N)` at its end), then
    the number anywhere, which a branch name, a revert or a later commit may hold too. Pure."""
    return [
        (
            re.compile(r"^Merge pull request #%s\b|\(#%s\)$" % (number, number), re.ASCII),
            re.compile(r"#%s\b" % number, re.ASCII),
        )
        for number in (match[1] for match in _REF_PR_RE.finditer(text))
    ]


def referenced_commit(
    repo: Path, paths: Sequence[str], rows: Sequence[Json], ref: str | None, windows: WindowCache | ImageWindow | None
) -> str | None:
    """The commit a pin's close_ref names in the document's history, "" for none, None when git cannot tell. windows keeps
    the answer with the rows, an answer of none too, so a status poll does not walk the history for it again."""
    text = ref or ""

    def read(head: str) -> str | None:
        """Look among the rows, then ask git."""
        return read_referenced_commit(MainLine(repo, head), paths, rows, text, windows)

    return read("HEAD") if windows is None else windows.answer(rows, ("ref", text), read)


def read_referenced_commit(
    line: MainLine, paths: Sequence[str], rows: Sequence[Json], text: str, windows: WindowCache | ImageWindow | None
) -> str | None:
    """referenced_commit's search, among the rows and the history of line.head: "" when text names no commit, None when
    git cannot tell. A hash comes first: a window row's (ref_commit's rule), else a merge the list leaves out
    (merged_source). Then each pull request number, in the form its own merge has before any other (_pull_forms): among
    the first REVISION_RECENT rows, else the newest such merge that brought one of those rows. git runs only for a hash
    or a form of the number the rows do not answer, and asks about REVISION_MERGES_TRIED merges at most for the numbers
    of text: a merge past them is not found. A window without rows, as before the first commit, names none."""
    if not rows:
        return ""
    repo = line.repo
    tokens = [match[0] for match in _REF_SHA_RE.finditer(text)]
    if tokens:
        found = ref_commit(" ".join(tokens), rows)
        if found is not None:
            return found
        for token in tokens:
            rc, out, _ = git(["rev-parse", "--verify", "--quiet", token + "^{commit}"], repo)
            commit = out.strip()
            # a branch named like the hash would answer for it: only an id that starts with the token is its commit
            source = merged_source(repo, paths, rows, commit, windows, line) if commit.startswith(token) else ""
            if _unanswered(rc) or source is None:
                return None
            if source:
                return commit
    recent = {_row_id(row) for row in rows[:REVISION_RECENT]}
    merges: list[tuple[str, str]] | None = None
    asked: set[str] = set()
    for forms in _pull_forms(text):
        for form in forms:
            found = _recent_subject(form, rows)
            if found is not None:
                return found
            merges = _merge_subjects(repo, line.head) if merges is None else merges
            if merges is None:
                return None
            holding = [commit for commit, subject in merges if commit not in asked and form.search(subject)]
            for commit in holding[: REVISION_MERGES_TRIED - len(asked)]:
                asked.add(commit)
                source = merged_source(repo, paths, rows, commit, windows, line)
                if source is None:
                    return None
                if source in recent:
                    return commit
    return ""


def _merge_subjects(repo: Path, head: str) -> list[tuple[str, str]] | None:
    """The (id, subject) of head's REVISION_HISTORY_MAX newest merges, newest first, or None when git cannot tell. Read
    as bytes and split at NUL, the one byte a commit message cannot hold: a carriage return in a subject starts no row
    of its own, and a byte that is not UTF-8 is replaced."""
    cmd = ["log", "--merges", "--topo-order", "--no-show-signature", "-%d" % REVISION_HISTORY_MAX, "-z"]
    log = _read_git([*cmd, "--format=%H %s", head, "--"], repo, GIT_TIMEOUT, MERGE_SUBJECTS_MAX)
    if log is None:
        return None
    found = (row.decode("utf-8", "replace").partition(" ") for row in log.split(b"\0"))
    return [(commit, subject) for commit, _, subject in found if REVISION_ID_RE.fullmatch(commit)]


# ---------------------------------------------------------------- the git edge of pin scoping


def _blob(repo: Path, oid: str, budget: list[int]) -> bytes | None:
    """The bytes of one git blob, charged against budget[0] (bytes left for the whole commit, updated in place). None
    when git fails, times out, or the budget runs out - revision_changes() then shows the whole commit."""
    ran = git_exec(["cat-file", "blob", oid], repo, 15, budget[0] + 4096)
    if isinstance(ran, StepFailed) or ran[0] != 0:
        return None
    data = ran[1]
    budget[0] -= len(data)
    if budget[0] < 0:
        return None
    return data


def revision_changes(repo: Path, base: str, head: str, paths: Sequence[str]) -> list[FileChange] | None:
    """The commit's manuscript files as FileChange values (renames detected), or None when they cannot be read or are
    over the scoping limits - the caller then shows the whole commit, exactly as before 0.3. git runs without a
    shell; only whole commit ids from revision_history() and git's own object ids reach its arguments."""
    try:
        ran = git_exec(
            ["diff", "--raw", "-z", "-M", "--no-abbrev", "--no-ext-diff", base, head, "--"] + list(paths),
            repo,
            30,
            2 * 1024 * 1024,
        )
        if isinstance(ran, StepFailed) or ran[0] != 0:
            return None
        entries = parse_raw_entries(ran[1])
        if len(entries) > SCOPE_FILES_MAX:
            return None
        budget, files = [SCOPE_BYTES_MAX], []
        deadline = time.monotonic() + SCOPE_SECONDS_MAX
        for old_path, new_path, old_oid, new_oid, modes, text in entries:
            if time.monotonic() > deadline:
                return None
            if not text:  # symlink or submodule: never lines (the whole-commit snapshot refuses it)
                files.append(FileChange(old_path, new_path, (), (), (), False, modes))
                continue
            old = _blob(repo, old_oid, budget) if old_path is not None and old_oid.strip("0") else b""
            if old is None:
                return None
            new = _blob(repo, new_oid, budget) if new_path is not None and new_oid.strip("0") else b""
            if new is None:
                return None
            if b"\0" in old[:8000] or b"\0" in new[:8000]:
                files.append(FileChange(old_path, new_path, (), (), (), True, modes))
                continue
            if old == new:
                blocks = []
            elif old_path is None or new_path is None:
                blocks = [scope_Block(0, len(git_lines(old)), 0, len(git_lines(new)))]
            else:
                # --inter-hunk-context=0: a diff.interHunkContext setting must not merge two pins' blocks into one
                ran = git_exec(
                    [
                        "diff",
                        "-U0",
                        "--inter-hunk-context=0",
                        "--no-color",
                        "--no-ext-diff",
                        "--no-textconv",
                        old_oid,
                        new_oid,
                    ],
                    repo,
                    30,
                    4 * scope_REVISION_DIFF_MAX + len(old) + len(new),
                )
                if isinstance(ran, StepFailed) or ran[0] != 0:
                    return None
                blocks = parse_u0_blocks(ran[1])
            files.append(FileChange(old_path, new_path, git_lines(old), git_lines(new), tuple(blocks), False, modes))
        return files
    except (ValueError, UnicodeError):
        return None


def _repo_rel(D: RevisionDoc, repo: Path, path: Path) -> str | None:
    """path - a pin's file or a recorded change of document D, as the pin owner places it in the run's registered
    coordinates (limn.pins.location.lookup.recorded_place) - relative to the repository root repo (registered_repo) in
    POSIX form, by registered_file: lexical, so a folder replaced by a symlink after startup does not move a pin to
    another file. None when it is not one of D's files (outside its folder, under a dot-named part) or outside repo."""
    named = registered_file(D, path)
    if named is None:
        return None
    try:
        return named.relative_to(repo).as_posix()
    except ValueError:
        return None


def _scope_facts(pin: PinProjection, changes: Sequence[RepoRange]) -> str:
    """The pin facts one scope decision is cached under (ScopeCache), as one string: every projected fact, with changes
    - the ranges that count on the commit asked about - in place of the pin's recorded ones. Two pins get the same
    string only when all of these facts are equal. Each fact is read by name, so the key does not depend on how the
    injected value prints."""
    anchor = pin.anchor
    return json.dumps(
        [
            pin.id,
            pin.relative_path,
            pin.lo,
            pin.hi,
            pin.stale,
            None if anchor is None else [anchor.head, anchor.tail, anchor.head_off, anchor.tail_off],
            changes,
            pin.close_ref,
        ]
    )


def revision_pin_scope(
    D: RevisionDoc,
    repo: Path,
    paths: Sequence[str],
    base: str,
    head: str,
    pid: int,
    rows: Sequence[Json],
    ctx: RevisionContext,
    read: list[FileChange] | None = None,
) -> PinScope | PinNotInDoc:
    """How pin pid of document D sees commit head (compared with its first parent base).
    rows are the document's history window (revision_window); recorded changes count only on the commit the pin's
    close_ref names (referenced_commit). Their paths are placed by the pin-owned read view with the same rule as the pin's own file
    (issue #24) - so a moved or cloned checkout keeps the agent's lines - in the run's registered coordinates, and named
    in the repository lexically (_repo_rel), so a folder replaced by a symlink after startup changes neither the pin's
    file nor its recorded ranges; a path the rule cannot place is dropped and the pin's hunks are inferred as before.
    Unless the same pin facts were decided for this commit and path range before (ctx.cache), reads the commit's files
    within one of the cache's slots and decides with revisions.scope.pin_scope(); an unreadable commit is mode "commit"
    and not stored. read are the commit's files when the caller has them already (a HWP or Word document's paragraphs)."""
    projected = ctx.pins(pid, D.key, lambda path: _repo_rel(D, repo, path))
    if projected is None:
        return PinNotInDoc()
    named = (
        (referenced_commit(repo, paths, rows, projected.close_ref, ctx.windows) or None) if projected.changes else None
    )
    changes = [RepoRange(change.file, change.lo, change.hi) for change in matching_pin_changes(projected, head, named)]
    # The path range is part of the question: a LaTeX document's range leaves out another document's main file only while
    # its build on screen does not read it (BuildQueries.history_apart), so the same commit can read other files later.
    key = (str(repo), base, head, json.dumps(list(paths)), _scope_facts(projected, changes))
    hit = ctx.cache.get(key)
    if hit is not None:
        return hit
    files = read
    if files is None:
        with ctx.cache.slot() as got:
            files = revision_changes(repo, base, head, paths) if got else None
    out = pin_scope(files, projected, [c for c in changes if c.path])
    if files is not None:
        ctx.cache.put(key, out)
    return out


def revision_first_parent(repo: Path, commit: str) -> str | None:
    """The whole commit id of commit's first parent, "" for a root commit, None when git cannot tell (the source diff shows the
    whole commit for a pin in both cases)."""
    parents = _parents(repo, commit)
    if parents is None:
        return None
    return parents[0] if parents else ""


def _parents(repo: Path, commit: str) -> list[str] | None:
    """The whole commit ids of commit's parents, first to last ([] for a root commit), or None when git cannot tell."""
    rc, out, _ = git(["rev-list", "--parents", "-n", "1", commit], repo)
    named = out.split()
    return named[1:] if rc == 0 and named and all(map(REVISION_ID_RE.fullmatch, named)) else None


# ---------------------------------------------------------------- comparison PDFs - independent from the current manuscript build


def revision_spec(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    base: str | None = None,
    apart: Sequence[Path] = (),
) -> RevisionSpec | SpecRefusal | RangeRefusal:
    """What to compare. With pin (v0.3) the new side is old + only that pin's blocks - unless the pin owns the whole
    commit or none of it, in which case the spec (and its cache entry) is the whole-commit one. The cache identity of a
    scoped comparison is (commit, block set) - two pins with the same blocks share one PDF. With base (issue #188, never
    with pin) the old side is the range's (range_spec). Refused for a commit not in the document's history (in_history;
    a range's must be in the window itself; a malformed one was refused by the request parser), a merge outside the
    window or a range's merge base whose folder holds text the history does not (folder_in_history), a build root outside the repository, a first
    commit, and a pin D does not have. A document not built from LaTeX source has no comparison PDF - a figure
    document's changes are its pages overlaid in the viewer, a HWP or Word document's its paragraphs - and is refused as a document without history is
    (CommitNotRecent), before any git call. The window is the document's history as GET /api/revisions lists it: without
    the files that are another LaTeX document's alone (apart: RevisionContext.history_apart of the document).
    DiffFailed when git cannot list the history, or tell whether a merge outside the window is the document's or what a
    commit's parent is: a read that failed says nothing about the commit, and the next request asks again."""
    if not D.builds_from_source or D.numbers_paragraphs:
        return CommitNotRecent()
    match revision_window(D, None, ctx.windows, apart):
        case HistoryUnread():
            return DiffFailed()  # whether the commit is the document's is not known
        case NoHistory():
            return CommitNotRecent()
        case (repo, listing, rows):
            paths = tuple(listing)
    listed = any(row["id"] == commit for row in rows)
    if not listed:
        readable = False if base is not None else in_history(repo, paths, rows, commit, ctx.windows)
        if readable is None:
            return DiffFailed()
        if not readable:
            return CommitNotRecent()
    try:
        source = D.registered_src.relative_to(repo).as_posix()
        main = D.registered_main.relative_to(D.registered_src)
        tree_source = D.registered_src.relative_to(D.registered_manuscript).as_posix()
    except ValueError:
        return NotInRepo()
    left_out = state_folders(D, repo)
    if not listed:
        folder = folder_in_history(repo, source, rows, commit, ctx.windows, left_out)
        if folder is None:
            return DiffFailed()
        if not folder:
            return CommitNotRecent()
    if base is not None:
        return range_spec(
            repo, source, main, paths, rows, commit, base, tree_source, left_out, ctx.windows, ctx.asked_engine
        )
    rc, out, _ = git(["rev-list", "--parents", "-n", "1", commit], repo)
    parents = out.strip().split()
    if rc != 0:
        return DiffFailed()
    if len(parents) < 2 or not REVISION_ID_RE.fullmatch(parents[1]):
        return NoParent()
    base = parents[1]
    blocks: tuple[ScopeItem, ...] = ()
    meta = None
    extra: list[Any] = []
    if pin is not None:
        sc = revision_pin_scope(D, repo, paths, base, commit, pin, rows, ctx)
        if isinstance(sc, PinNotInDoc):
            return sc
        meta = scope_meta(sc)
        if sc.mode == "pin":
            blocks = sc.blocks  # keyed by the block set, not the pin: pins on the same fix share it
            extra = ["blocks", [list(b) for b in blocks]]
    # A pin's new side is the old one with the pin's blocks in it, so it has the old side's preamble.
    asked = asked_engine(repo, source, main, base if blocks else commit, rows, ctx.asked_engine, ctx.windows)
    key = comparison_key(repo, source, main, base, commit, extra, left_out, asked)
    return RevisionSpec(
        repo,
        source,
        main,
        base,
        commit,
        key,
        paths,
        blocks,
        pin,
        meta,
        tree_source=tree_source,
        left_out=left_out,
        asked_engine=asked,
    )


def asked_engine(
    repo: Path,
    source: str,
    main: Path,
    sha: str,
    rows: Sequence[Json],
    asked: AskedEngine,
    windows: WindowCache | None,
) -> EngineName | None:
    """The engine the manuscript of commit sha asks for (limn.revisions.engine_service.engine_of_commit), kept with the
    history window rows, as a status poll asks every second. None when it does not say or git cannot tell."""
    path = PurePosixPath(source, main.as_posix())

    def read(_head: str) -> str | None:
        """The answer as text for the cache, "" for none; None when git failed."""
        match engine_of_commit(_read_git, repo, sha, path, asked):
            case NotRead():
                return None
            case None:
                return ""
            case str() as found:
                return found

    known = windows.answer(rows, ("engine", path.as_posix(), sha), read) if windows is not None else read("HEAD")
    names: tuple[EngineName, ...] = ("pdflatex", "xelatex", "lualatex")
    return next((name for name in names if name == known), None)


def comparison_key(
    repo: Path,
    source: str,
    main: Path,
    base: str,
    head: str,
    extra: Sequence[object] = (),
    left_out: StateNames = NO_STATE_NAMES,
    asked: EngineName | None = None,
) -> str:
    """The cache identity of a comparison: the SHA-256 of [REVISION_CACHE_VERSION, repo, source, main, base, head,
    the engine the new side asks for, pdfLaTeX when it does not say] and, for a pin's subset, its block set (extra), and
    for a state folder inside the manuscript the names its snapshots leave out (left_out), so a PDF built with a file of
    it is never served. A range keys the same way with its old side as base, so a range starting at head's first parent
    is the single commit's comparison. Pure."""
    engine = asked or "pdflatex"
    identity: list[Any] = [REVISION_CACHE_VERSION, str(repo), source, main.as_posix(), base, head, engine, *extra]
    if left_out.names:
        identity += ["without", list(left_out.names), left_out.any_case]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def range_spec(
    repo: Path,
    source: str,
    main: Path,
    paths: tuple[str, ...],
    rows: Sequence[Json],
    commit: str,
    base: str,
    tree_source: str = ".",
    left_out: StateNames = NO_STATE_NAMES,
    windows: WindowCache | None = None,
    engine_asked: AskedEngine = no_engine_asked,
) -> RevisionSpec | CommitNotRecent | DiffFailed | RangeRefusal:
    """The comparison of the range base..commit (issue #188), its ends being the source diff's (window_range). A merge
    base that no request may name is refused, too, when its folder holds text the history does not (folder_in_history):
    the PDF is built from all of it. An empty range is EmptyRange - nothing to build. A range whose old side is commit's first
    parent is the single commit's comparison (same key, not ranged); any other is ranged, cached apart. tree_source is
    the build root relative to the manuscript root and left_out the state folder's names (RevisionSpec)."""
    ends = window_range(repo, paths, rows, commit, base, windows)
    if not isinstance(ends, RangeEnds):
        return ends
    chosen = ends.merge_base
    if chosen is not None and old_side_text(repo, paths, rows, chosen, windows) != chosen:
        folder = folder_in_history(repo, source, rows, chosen, windows, left_out, alone=True)
        if folder is None:
            return DiffFailed()
        if not folder:
            return CommitNotRecent()
    if ends.old == commit:
        return EmptyRange()
    first: list[str] = next((row["parents"][:1] for row in rows if row["id"] == commit), [])
    asked = asked_engine(repo, source, main, commit, rows, engine_asked, windows)
    key = comparison_key(repo, source, main, ends.old, commit, left_out=left_out, asked=asked)
    return RevisionSpec(
        repo,
        source,
        main,
        ends.old,
        commit,
        key,
        paths,
        merge_base=ends.merge_base,
        ranged=first != [ends.old],
        tree_source=tree_source,
        left_out=left_out,
        asked_engine=asked,
    )


def revision_exec(
    cmd: list[str], cwd: Path, timeout: float, limit: int = 8 * 1024 * 1024, env: Mapping[str, str] | None = None
) -> tuple[int, bytes, bytes] | StepFailed:
    """Run cmd without a shell, without stdin and in its own session, with both pipes and the lifetime bounded:
    (returncode, stdout, stderr), or the step failure - the tool could not start, it ran past timeout seconds, or its
    output passed limit bytes. The whole process group is killed on every exit. env replaces the environment (None:
    the server's, as the sandboxed comparison build gets it; git_exec passes limn.platform.git's)."""
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=env,
        )
    except OSError:
        return StepFailed("tool_start")
    assert proc.stdout is not None and proc.stderr is not None  # stdout/stderr=PIPE
    buffers = {proc.stdout: bytearray(), proc.stderr: bytearray()}
    by_fd = {pipe.fileno(): buffer for pipe, buffer in buffers.items()}
    size, deadline = 0, time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as sel:
            for pipe in buffers:
                sel.register(pipe, selectors.EVENT_READ)
            while sel.get_map():
                left = deadline - time.monotonic()
                if left <= 0:
                    return StepFailed("timeout")
                for key, _ in sel.select(min(left, 1)):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        continue
                    size += len(chunk)
                    if size > limit:
                        return StepFailed("size")
                    by_fd[key.fd].extend(chunk)
            try:
                rc = proc.wait(timeout=max(0.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                return StepFailed("timeout")
        return rc, bytes(buffers[proc.stdout]), bytes(buffers[proc.stderr])
    finally:
        # Also remove descendants left behind by a command that has already exited. An empty group is ESRCH; on macOS a
        # group whose members have all exited but are not yet reaped (a zombie leader on the early exits, an orphan
        # the system has not reaped yet) is EPERM. Either way nothing is left to kill, and the command's own answer
        # stands (EPERM raised here used to override it and turn a finished git read into a 500).
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        for pipe in buffers:
            pipe.close()


def git_exec(args: Sequence[str], cwd: Path, timeout: float, limit: int) -> tuple[int, bytes, bytes] | StepFailed:
    """`git <args>` through revision_exec's bounded pipes, in limn.platform.git's environment (GIT_TERMINAL_PROMPT=0, the
    server's GIT_* variables dropped): (returncode, stdout, stderr) or the step failure."""
    return revision_exec(git_command(args), cwd, timeout, limit, env=git_env())
