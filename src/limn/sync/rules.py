"""The rules of --git-pull and the remote-main watch, with no git, clock or file in sight (docs/handbook/build-sync.md
§재빌드 전 원격 main 당겨오기).

A pull fast-forwards the manuscript repository to its upstream. Each of its git answers is read here - where the
repository is, which commit HEAD is, whether the fetch, the branch, the tree and the merge allow going on - and the
pull ends in one outcome value: Pulled, UpToDate, or a refusal (PullSkipped, PullFailed). pull_record() writes the
outcome as the {"state", "reason", "head_before", "head_after"} object the agent contract shows in a build's `pull`.

The remote-main watch keeps one status object for GET /api/meta's `sync`. What the watch does after a pull, which
documents it rebuilds and when an "updating" status settles are decided here too; the git calls, locks, clock and
threads are limn.sync.run's.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, NewType, TypeAlias

Status: TypeAlias = dict[str, str | None]  # a pull's record or the watch's status: words, commits and a time
GitWords = NewType("GitWords", str)  # what git wrote to stderr, made fit for the server's log (limn.sync.run.git_words)
NO_WORDS = GitWords("")
Followed = NewType("Followed", str)  # the branch the watch fast-forwards, as git names it in full
MAIN = Followed("refs/heads/main")

SkipReason: TypeAlias = Literal["not_git", "no_upstream", "not_main", "dirty", "diverged", "leads_outside"]
FailReason: TypeAlias = Literal[
    "fetch_timeout", "fetch_failed", "status_failed", "merge_timeout", "locked", "merge_failed"
]
SyncState: TypeAlias = Literal["updated", "current", "blocked", "error"]


# ---------------------------------------------------------------- pull outcomes


@dataclass(frozen=True)
class Pulled:
    """The fast-forward moved HEAD. before is None when HEAD could not be read before the pull."""

    before: str | None
    after: str


@dataclass(frozen=True)
class UpToDate:
    """The pull went through and HEAD did not move (no new commit upstream, or HEAD unreadable after the merge)."""

    head: str | None


@dataclass(frozen=True)
class PullSkipped:
    """The pull stopped before changing anything, for a reason of the checkout: not a repository, no upstream (or one the
    remote no longer has), not on a main that follows a remote's main (not_main, the watch only), a dirty tree, a
    history that cannot fast-forward, or a new commit whose link leads the manuscript out of its repository
    (leads_outside, a home's papers only). head is HEAD as it stays (None for not_git, or when HEAD is unreadable). said is what git said about it (git_words), for the server's log alone."""

    reason: SkipReason
    head: str | None
    said: GitWords = field(default=NO_WORDS, compare=False)


@dataclass(frozen=True)
class PullFailed:
    """A git call the pull depends on failed or ran out of time (fetch, status, a fast-forward the history allowed or
    could not be checked: merge_timeout, locked, merge_failed); nothing was merged. said is what git said about it (git_words), for the server's log alone."""

    reason: FailReason
    head: str | None
    said: GitWords = field(default=NO_WORDS, compare=False)


PullRefusal: TypeAlias = PullSkipped | PullFailed
PullOutcome: TypeAlias = Pulled | UpToDate | PullRefusal


def pull_record(outcome: PullOutcome) -> Status:
    """The outcome as the agent contract shows it in a build's `pull` and in the watch status: state ok, up_to_date,
    skipped or error, the reason (None unless refused), and HEAD before and after (the same commit unless Pulled)."""
    match outcome:
        case Pulled(before=before, after=after):
            return {"state": "ok", "reason": None, "head_before": before, "head_after": after}
        case UpToDate(head=head):
            return {"state": "up_to_date", "reason": None, "head_before": head, "head_after": head}
        case PullSkipped(reason=reason, head=head):
            return {"state": "skipped", "reason": reason, "head_before": head, "head_after": head}
        case PullFailed(reason=reason, head=head):
            return {"state": "error", "reason": reason, "head_before": head, "head_after": head}


# ---------------------------------------------------------------- reading git's answers


def repo_top(rc: int | None, out: str) -> str | None:
    """The repository root from `git rev-parse --show-toplevel`, or None when the folder is not in a repository (or git
    could not run: rc None)."""
    top = out.removesuffix("\n")  # and no more: a folder's name may end in a space
    return top if rc == 0 and top.strip() else None


def head_of(rc: int | None, out: str) -> str | None:
    """HEAD's commit id from `git rev-parse HEAD`, or None when git failed or returned no id."""
    head = out.strip()
    return head if rc == 0 and head else None


def fetch_failure(rc: int | None, head: str | None, said: GitWords = NO_WORDS) -> PullFailed | None:
    """None when `git fetch` succeeded; otherwise the failure - fetch_timeout when git did not finish or could not start
    (rc None), fetch_failed when it exited with an error, which said tells."""
    if rc == 0:
        return None
    return PullFailed("fetch_timeout" if rc is None else "fetch_failed", head, said)


# What tracks_main reads about branch main: `*` when it is checked out, its upstream's remote (`.` for a local branch) and
# the upstream's name on that remote. The short name `origin/feature/main` cannot tell the last two apart.
MAIN_TRACKING = "--format=%(HEAD) %(upstream:remotename) %(upstream:remoteref)"


def tracks_main(rc: int | None, out: str, followed: Followed = MAIN) -> bool:
    """True when the checkout is on branch main and its upstream is some remote's main, from `git for-each-ref
    MAIN_TRACKING refs/heads/main`; the watch fast-forwards nothing else. followed is another branch in main's place, for a
    checkout that a home made of it."""
    fields = out.split()
    return rc == 0 and fields[:1] == ["*"] and fields[1:2] != ["."] and fields[2:] == [followed]


def is_dirty(porcelain: str) -> bool:
    """True when `git status --porcelain --untracked-files=no --ignore-submodules=all` lists a change to a tracked
    file."""
    return bool(porcelain.strip())


def merged(before: str | None, rc: int | None, out: str) -> Pulled | UpToDate:
    """The outcome of a fast-forward that succeeded, from `git rev-parse HEAD` after it: Pulled when HEAD moved,
    UpToDate when it did not or can no longer be read."""
    after = head_of(rc, out)
    if after is None or after == before:
        return UpToDate(before)
    return Pulled(before, after)


# ---------------------------------------------------------------- the remote-main watch


def initial_status() -> Status:
    """The status before the first round has checked: "checking", nothing known yet. A new object each call."""
    return {"state": "checking", "reason": None, "checked_at": None, "head_before": None, "head_after": None}


def disabled() -> Status:
    """The status without --git-pull: there is no watch. A new object each call."""
    return {"state": "disabled"}


def sync_state(outcome: PullOutcome) -> SyncState:
    """The watch's status for a pull: updated (fast-forwarded), current (nothing new), blocked (the checkout refused)
    or error (git failed)."""
    match outcome:
        case Pulled():
            return "updated"
        case UpToDate():
            return "current"
        case PullSkipped():
            return "blocked"
        case PullFailed():
            return "error"


def concerns_builds(outcome: PullOutcome, in_budget: bool) -> bool:
    """Whether a build may take the pull of a watch round for its own. Not when the round left the checkout alone
    because it is not on a main that follows a remote's main (not_main: another branch, or a main that follows another
    branch - tracks_main): a build pulls whatever branch is checked out from whatever it follows. A round run within a
    close's time budget (in_budget) counts only when its pull went through: a git call the budget cut off reads as a
    refusal (not_git, fetch_timeout), which says nothing about a pull that has its time."""
    match outcome:
        case Pulled() | UpToDate():
            return True
        case PullSkipped(reason="not_main"):
            return False
        case PullSkipped() | PullFailed():
            return not in_budget


def after_pull(outcome: PullOutcome, checked_at: str) -> Status:
    """The status a watch round records for its pull: the pull's record with the watch state and the check time. It
    replaces the previous status whole."""
    return dict(pull_record(outcome), state=sync_state(outcome), checked_at=checked_at)


def deferred(checked_at: str) -> Status:
    """The fields a round sets when a document was building, so nothing was pulled; merged into the previous status
    (its heads stay)."""
    return {"state": "deferred", "reason": "building", "checked_at": checked_at}


def unexpected(checked_at: str) -> Status:
    """The fields a round sets when it crashed; merged into the previous status (its heads stay)."""
    return {"state": "error", "reason": "unexpected", "checked_at": checked_at}


def behind(head: str, built: str) -> bool:
    """True when a document's PDF was not built from commit `head`: unknown publication identity, a build outside git ("-"), or a
    built commit that is not a prefix of head (the provider supplies the short id)."""
    return not built or built == "-" or not head.startswith(built)


def needs_rebuild(outcome: PullOutcome, head: str, built: str) -> bool:
    """Whether a watch round rebuilds a LaTeX document after its pull: always after a fast-forward, and after an
    up-to-date pull when the document's PDF is behind (a restart after the checkout moved). Never after a refusal."""
    match outcome:
        case Pulled():
            return True
        case UpToDate():
            return behind(head, built)
        case PullSkipped() | PullFailed():
            return False


def needs_figure_build(outcome: PullOutcome, due: bool) -> bool:
    """Whether a watch round runs a figure document's build command after its pull (docs/adr/0059-figure-document-builds.md
    D4): when the command is due - its last run was for another commit than the one checked out now, whatever came of
    that run - after a fast-forward or an up-to-date pull alike, since a LaTeX rebuild's own pull may have moved HEAD
    before the round. A command that failed for this commit is not due, so it is not run again every round. Never after
    a refusal."""
    match outcome:
        case Pulled() | UpToDate():
            return due
        case PullSkipped() | PullFailed():
            return False


@dataclass(frozen=True)
class Building:
    """A rebuildable document (LaTeX, or a figure document with a build command) whose build is running (its build lock
    is held)."""


@dataclass(frozen=True)
class Built:
    """A rebuildable document at rest: the commit its pages were published from ("" when unknown) and whether its last
    build failed."""

    head: str
    failed: bool


DocProgress: TypeAlias = Building | Built


def settled(head: str, docs: Sequence[DocProgress]) -> Status | None:
    """Whether an "updating" status for commit `head` is over, and how: {"state": "current"} once every rebuildable
    document (LaTeX, or a figure document with a build command) was built from it, {"state": "error", "reason": "build_failed"} when a document still behind it has a failed
    build, else None (still updating). A running build counts as still behind."""
    pending = failed = False
    for doc in docs:
        match doc:
            case Building():
                pending = True
            case Built(head=built, failed=fail):
                if behind(head, built):
                    pending = True
                    failed |= fail
    if pending and not failed:
        return None
    return {"state": "error", "reason": "build_failed"} if failed else {"state": "current", "reason": None}
