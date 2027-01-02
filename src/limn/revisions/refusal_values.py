"""Why a request about a document's changes has no answer: no history, a history git did not list, a commit that is
not in it, the ends of a range, a comparison that is not built. Each reason is a type of its own; what a person reads
and the HTTP status are limn.revisions.answer's."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, TypeAlias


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


@dataclass(frozen=True)
class PinNotInDoc:
    """The request names a pin that does not exist, or one that belongs to another document than the one asked about."""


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
class LuaNeeded:
    """The manuscript is set with LuaLaTeX and no engine of a comparison (ComparisonEngine) can set it."""
