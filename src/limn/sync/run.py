"""--git-pull and the remote-main watch: the git calls, the locks, the clock and the watch loop (docs/handbook/build-sync.md
§재빌드 전 원격 main 당겨오기 (`--git-pull`)).

A pull fast-forwards the manuscript repository to its upstream before a build copies it (pull), a rebuild of one
document pulls once per build and several documents share one pull per repository and copy while no other pull can
move the checkout (held_checkout with a PullShare), and
the watch checks remote main right after startup and every SYNC_EVERY_S, rebuilding the LaTeX documents that fell
behind (SyncWatch). What git's answers mean and what the watch does next are limn.sync.rules's pure rules; this module runs
git and keeps the process's state.

Nothing here reads server.py's settings or document list: the sync service passes the manuscript folder, the
documents, whether --git-pull is on, the git runner (limn.platform.git.git: no shell, no prompt, a
timeout per call), the clock and the build starter on every call, and owns the one PullShare and SyncWatch of the process.
"""

import contextlib
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable, Generator, Iterable, Sequence
from concurrent.futures import Future, wait
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Protocol, TypeAlias, TypeVar, final

from limn.sync.link_service import Confined, leads_astray
from limn.sync.rules import (
    MAIN,
    MAIN_TRACKING,
    Building,
    Built,
    DocProgress,
    Followed,
    GitWords,
    Pulled,
    PullFailed,
    PullOutcome,
    PullRefusal,
    PullSkipped,
    Status,
    UpToDate,
    after_pull,
    concerns_builds,
    deferred,
    disabled,
    fetch_failure,
    head_of,
    initial_status,
    is_dirty,
    merged,
    needs_figure_build,
    needs_rebuild,
    pull_record,
    repo_top,
    settled,
    tracks_main,
    unexpected,
)
from limn.sync.undo_service import before_merge, undo_merge

PULL_SHARE_S = 20  # seconds - if another document already pulled within this window, reuse its result
SYNC_EVERY_S = 60  # interval for checking remote main. Checked even when no browser is open.
DEFERRED_RETRY_S = 3.0  # a round deferred by a running build retries this soon (or at `every`, if sooner)
# A pack no git has written to for this many seconds is given up (drop_given_up_packs). A git at work writes as its
# line delivers, and stands still only while it resolves the deltas or waits for the disk.
PACK_GIVEN_UP_S = 600
# The most a merge may take, in seconds. It writes the checkout, which a filter (Git LFS) can make slow, and one stopped
# half way leaves new files among old ones and git's index.lock, which only a person can judge.
MERGE_LIMIT_S = 600
# The most the watch's own fetch without the locks may take, in seconds (fetch_ahead). No longer than PACK_GIVEN_UP_S: a
# pull meanwhile must not take the pack it is receiving for one given up.
FETCH_AHEAD_LIMIT_S = 600
GIT_USAGE = 129  # git's exit status for an option it does not know
# How long that fetch may say nothing, in seconds. git reports every second in which something arrives, so this one hangs
# on a line that is gone - a laptop on another network - and the watch would look at nothing until its time is up.
FETCH_SILENCE_S = 60
# How many times a close starts a due build command before it only waits (settle_command): enough for a start lost to
# a watch import that held the lock for a moment, and a bound should the command's recorded commit never be written.
SETTLE_STARTS = 3
# git tidies a repository on its own after a fetch or a merge, by default behind the command that started it. That takes
# files away from .git while the build that asked for the pull copies the folder, and the copy fails. So no fetch
# here starts it, and a merge, which has the time, waits for it. git 2.47 and later read the maintenance.* names.
NO_TIDYING = ("-c", "gc.auto=0", "-c", "maintenance.auto=false")
TIDYING_IN_FRONT = ("-c", "gc.autoDetach=false", "-c", "maintenance.autoDetach=false")

Clock: TypeAlias = Callable[[], float]
Stamp: TypeAlias = Callable[[], str]


class Git(Protocol):
    """The git runner (limn.platform.git.git): `git <args>` in cwd, stopped after timeout seconds -> (its exit status,
    or None when it ran out of time or could not start, stdout, stderr). A pull names a limit for the merge alone and
    leaves the others to the runner; a close's refresh gives those no more than what is left of its budget (Within)."""

    def __call__(self, args: Sequence[str], cwd: Path | str, timeout: float = ...) -> tuple[int | None, str, str]:
        """Run one git command."""
        ...


class GitUntil(Protocol):
    """The runner of a git that may take minutes (limn.platform.git.git_until): `git <args>` in cwd until it ends, `stop`
    is set, timeout seconds have passed or it has written nothing to stderr for `silence` seconds -> its exit status, or
    None when it was stopped or could not start."""

    def __call__(
        self, stop: threading.Event, args: Sequence[str], cwd: Path | str, timeout: float, silence: float
    ) -> int | None:
        """Run one git command."""
        ...


class SyncDoc(Protocol):
    """A document as the watch reads it (limn.runtime.documents.Doc)."""

    @property
    def builds_from_source(self) -> bool:
        """latexmk builds it (limn.runtime.documents.Doc.builds_from_source): rebuilt after a pull that left its PDF
        behind (needs_rebuild)."""
        ...

    @property
    def rebuildable(self) -> bool:
        """It is pulled for and rebuilt (limn.runtime.documents.Doc.rebuildable): a document built from source, or a
        figure document with a build command - rebuilt when its command is due (needs_figure_build)."""
        ...

    @property
    def lock(self) -> threading.Lock:
        """The document's build lock: held while it builds; the watch holds every one while it pulls."""
        ...


def runs_command(D: SyncDoc) -> bool:
    """Whether D is a figure document with a build command: pulled for and rebuilt, but not built from source."""
    return D.rebuildable and not D.builds_from_source


Doc = TypeVar("Doc", bound=SyncDoc)
Answer = TypeVar("Answer")


def local_stamp() -> str:
    """Now as the watch status records it: local time with its offset, to the second (checked_at)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- the pull


GIT_WORDS_MAX = 500


# What a pull holds while it writes the checkout.
Writing: TypeAlias = Callable[[], AbstractContextManager[object]]
# For a pull that nothing waits for when the process ends.
_UNWATCHED: Writing = contextlib.nullcontext


def git_words(err: str) -> GitWords:
    """git's stderr as one line for the server's log, at most GIT_WORDS_MAX characters: a remote writes into it too, so
    what is not printable becomes a space, and the account a URL may carry is left out."""
    lines = (" ".join("".join(c if c.isprintable() else " " for c in line).split()) for line in err.splitlines())
    return GitWords(re.sub(r"://[^/\s]*@", "://", " / ".join(line for line in lines if line))[:GIT_WORDS_MAX])


def pull(
    manuscript: Path,
    main_only: bool,
    git: Git,
    writing: Writing = _UNWATCHED,
    followed: Followed = MAIN,
    confined: Confined | None = None,
) -> PullOutcome:
    """Fast-forward the repository that holds `manuscript` to its upstream, or say why not.

    Order: locate the repo root (skipped:not_git) -> read HEAD -> remove what fetches given up long ago had received
    (drop_given_up_packs) -> fetch (error:fetch_failed|fetch_timeout) -> check the upstream (skipped:no_upstream) ->
    with main_only, check that main - or the branch followed names - is checked out and tracks a remote's branch of that
    name (skipped:not_main) -> check that the
    remote still has the upstream (skipped:no_upstream; fetched_no_upstream) -> check for a dirty tree
    (error:status_failed, skipped:dirty) -> look for a lock the merge would meet only after writing files
    (error:locked; ref_locked) -> with confined, look whether the new commit would lead the manuscript elsewhere
    (skipped:leads_outside; leads_astray), and merge the very commit that was looked at -> --ff-only merge
    (error:merge_timeout, skipped:diverged, error:locked, error:merge_failed; refused_merge) -> read HEAD again. The merge never overwrites a file git does not track,
    ignored or not, and what one that broke off had written is put back (limn.sync.undo_service). The options a person set for
    their own merges into the branch do not count: with a strategy among them git makes a merge commit in spite of
    --ff-only, with --squash it leaves the change staged. git tidies the repository only within the merge (NO_TIDYING).
    A submodule takes no part: it is not fetched, and one left on another commit - as every pull that
    moves its pointer leaves it - is not a dirty tree. A git call that times out or cannot start reads as that step
    failing; the merge, which must not be stopped half way, has MERGE_LIMIT_S. writing is held from before the merge
    until the checkout is one commit's again, for a stop of the server to wait for (RuntimeResources.writing_checkout). git
    runs with list arguments (no shell); nothing from a request reaches them. With confined the repository is the one
    that held the manuscript when the server started, and no other (skipped:not_git once it is gone): a link in the
    manuscript's place leads to another paper's, and the commit that takes the link away still comes in."""
    start = manuscript if confined is None else confined.repository
    rc, out, err = git(["-C", str(start), "rev-parse", "--show-toplevel"], start)
    root = repo_top(rc, out)
    if root is None or (confined is not None and not confined.is_at(root)):
        return PullSkipped("not_git", None, git_words(err))
    rc, out, _ = git(["-C", root, "rev-parse", "HEAD"], root)
    head = head_of(rc, out)
    drop_given_up_packs(git, root)
    rc, _, err = git(["-C", root, *NO_TIDYING, "fetch", "--quiet", "--no-recurse-submodules"], root)
    failed = fetch_failure(rc, head, git_words(err))
    if failed is not None:
        return failed
    rc, _, err = git(["-C", root, "rev-parse", "--abbrev-ref", "@{u}"], root)
    if rc != 0:
        return PullSkipped("no_upstream", head, git_words(err))
    if main_only:
        rc, tracking, _ = git(["-C", root, "for-each-ref", MAIN_TRACKING, followed], root)
        if not tracks_main(rc, tracking, followed):
            return PullSkipped("not_main", head)
    if fetched_no_upstream(git, root):
        return PullSkipped("no_upstream", head)
    status = ["status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"]
    rc, porcelain, err = git(["-C", root, *status], root)
    if rc != 0:
        return PullFailed("status_failed", head, git_words(err))
    if is_dirty(porcelain):
        return PullSkipped("dirty", head)
    _, out, _ = git(["-C", root, "rev-parse", "--symbolic-full-name", "HEAD"], root)
    branch = out.strip()
    if ref_locked(git, root, branch):
        return PullFailed("locked", head)
    new = "@{u}"
    if confined is not None:
        rc, out, err = git(["-C", root, "rev-parse", "--verify", "@{u}^{commit}"], root)
        seen = head_of(rc, out)
        if seen is None:
            return PullFailed("merge_failed", head, git_words(err))
        behind, _, _ = git(["-C", root, "merge-base", "--is-ancestor", seen, "HEAD"], root)
        if behind != 0 and leads_astray(git, root, seen, confined):
            return PullSkipped("leads_outside", head)
        new = seen
    own = ["-c", "branch.%s.mergeOptions=" % branch.removeprefix("refs/heads/"), "-c", "merge.autoStash=false"]
    # Without --no-overwrite-ignore git replaces a file it ignores with the upstream's, and says nothing.
    merge = [*own, *TIDYING_IN_FRONT, "merge", "--ff-only", "--no-overwrite-ignore", new]
    with writing():
        before = before_merge(git, root, head)
        rc, _, err = git(["-C", root, *merge], root, timeout=MERGE_LIMIT_S)
        if rc != 0:
            refusal = refused_merge(git, root, rc, head, git_words(err))
            if before is not None:
                undo_merge(git, root, before)
            return refusal
    rc, out, _ = git(["-C", root, "rev-parse", "HEAD"], root)
    return merged(head, rc, out)


def fetch_ahead(manuscript: Path, git: GitUntil, stop: threading.Event) -> bool:
    """Fetch what the pull's own fetch, which the build locks wait for, had no time for: with FETCH_AHEAD_LIMIT_S as long
    as something arrives (FETCH_SILENCE_S), and under no lock. git writes the commits it receives as one pack
    (fetch.unpackLimit): of a few objects it unpacks on the way, a large figure among them, it reports only the count.
    True when it got through; the next pull then finds the commits in the repository. A build's or a
    close's pull may run meanwhile: when both fetches bring the same commit, git lets one of them write the tracking
    ref and the other fails, and the next round is right either way. FETCH_HEAD is not written: a pull reads its own
    from it (fetched_no_upstream). A git before 2.29 does not know that option, says so at once and is asked without it:
    a pull that reads the record while it is being written says no_upstream, for that one round."""
    fetch = ["-c", "fetch.unpackLimit=1", "fetch", "--progress", "--no-recurse-submodules"]
    for unrecorded in (["--no-write-fetch-head"], []):
        words = ["-C", str(manuscript), *NO_TIDYING, *fetch, *unrecorded]
        code = git(stop, words, manuscript, FETCH_AHEAD_LIMIT_S, FETCH_SILENCE_S)
        if code != GIT_USAGE:
            break
    return code == 0


def fetched_no_upstream(git: Git, root: str) -> bool:
    """Whether the remote no longer has the branch the checked out one follows, by what the fetch just made recorded:
    FETCH_HEAD has a line `<commit>\\t<mark>\\t<where from>` for each branch it saw, whose mark is empty for the one to
    merge and not-for-merge for any other. git keeps the tracking ref of a branch that was deleted or renamed there, so
    `@{u}` goes on naming its last commit; pruning it is left to the person whose checkout it is. False when the record
    cannot be read."""
    _, out, _ = git(["-C", root, "rev-parse", "--git-path", "FETCH_HEAD"], root)
    try:
        record = (Path(root) / out.removesuffix("\n")).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return not any(line.split("\t")[1:2] == [""] for line in record.split("\n"))


def drop_given_up_packs(git: Git, root: str) -> None:
    """Remove what fetches that never finished had received into the repository at root. git keeps it beside its packs
    (`rev-parse --git-path`, so a linked worktree's is its repository's), never goes on from it and removes it only in
    a `git gc` two weeks later; a fetch that fails every minute would fill the disk.

    A file says nothing of whose it is, and a person may be fetching here now. So only one nobody has written to for
    PACK_GIVEN_UP_S goes. What cannot be looked at or removed stays."""
    rc, out, _ = git(["-C", root, "rev-parse", "--git-path", "objects/pack"], root)
    if rc != 0 or not out.strip():
        return
    for part in (Path(root) / out.removesuffix("\n")).glob("tmp_*"):
        with contextlib.suppress(OSError):
            if time.time() - part.stat().st_mtime > PACK_GIVEN_UP_S:
                part.unlink()


def ref_locked(git: Git, root: str, branch: str) -> bool:
    """Whether a lock on HEAD or on the ref branch, the one checked out, would stop a fast-forward of the repository at root half way. git
    takes these two only once it has written the checkout, unlike index.lock, which stops it before (refused_merge);
    one left by a git that was killed would leave the new files under the old commit. False when no fast-forward is
    due (nothing new, or the histories parted): the merge then writes nothing and says so itself. A lock counts when git
    cannot say which it is."""
    locks = ["--git-path", "HEAD.lock", "--git-path", branch + ".lock"]
    rc, out, _ = git(["-C", root, "rev-parse", *locks], root)
    if rc != 0 or not any((Path(root) / lock).exists() for lock in out.splitlines()):
        return False
    rc, out, _ = git(["-C", root, "rev-list", "--left-right", "--count", "HEAD...@{u}"], root)
    ours, _, theirs = out.strip().partition("\t")
    return rc != 0 or (ours == "0" and theirs != "0")


def refused_merge(git: Git, root: str, rc: int | None, head: str | None, said: GitWords) -> PullRefusal:
    """Why the fast-forward of the repository at root merged nothing (rc: the merge's status, None when it ran out of
    time or could not start). A merge that ran out of time is error:merge_timeout and asks git nothing more. After one
    that finished, `git merge-base --is-ancestor HEAD @{u}` says whether the histories parted: exit 1 (HEAD is not an
    ancestor of the upstream) is skipped:diverged. Exit 0 means a fast-forward was possible, so something else stopped
    it: error:locked when git's index.lock was left where git keeps it (`rev-parse --git-path`, so a linked worktree's
    own lock is the one seen - a git killed while writing, another git at work), otherwise error:merge_failed (an
    untracked or ignored file it would overwrite, no permission). An ancestry check that fails or cannot run is merge_failed too:
    divergence is said only when git said it. said is what the merge wrote (git_words)."""
    if rc is None:
        return PullFailed("merge_timeout", head, said)
    ancestor, _, _ = git(["-C", root, "merge-base", "--is-ancestor", "HEAD", "@{u}"], root)
    if ancestor == 1:
        return PullSkipped("diverged", head, said)
    if ancestor == 0:
        at, out, _ = git(["-C", root, "rev-parse", "--git-path", "index.lock"], root)
        if at == 0 and out.strip() and (Path(root) / out.strip()).exists():
            return PullFailed("locked", head, said)
    return PullFailed("merge_failed", head, said)


@final
class Within:
    """git for a round that has to answer by deadline (a ticks() reading). It tells two kinds of call apart by whether
    the call names a limit of its own.

    One that names none may be cut short: it gets what is left before the deadline, so a hung fetch cannot outlast a
    close's refresh budget. One that names its limit must not be stopped half way (the merge): it gets that limit
    whole, and from then on (`begun`) the deadline stops no call, so that what the merge did is read too. Whoever has
    to answer by the deadline then leaves the round to itself (answer_by). A call made when nothing is left and nothing
    was begun is not run and reads as one that ran out of time: (None, "", "")."""

    def __init__(self, git: Git, deadline: float, ticks: Clock) -> None:
        """Nothing that must not be stopped was begun yet."""
        self.begun = False
        self._git, self._deadline, self._ticks = git, deadline, ticks

    def left(self) -> float:
        """The seconds until the deadline, 0 once it has passed."""
        return max(0.0, self._deadline - self._ticks())

    def __call__(
        self, args: Sequence[str], cwd: Path | str, timeout: float | None = None
    ) -> tuple[int | None, str, str]:
        """Run git within what is left, or within the limit the call names."""
        if not self.begun:
            left = self.left()
            if left <= 0:
                return None, "", ""
            if timeout is None:
                return self._git(args, cwd, timeout=left)
            self.begun = True
        return self._git(args, cwd) if timeout is None else self._git(args, cwd, timeout=timeout)


def answer_by(round_: Callable[[], Answer], git: Within) -> Answer | None:
    """What round_, a round whose git is `git`, answers, or None when git's deadline passes while its merge is at work.
    The round then goes on in its own thread with the locks it holds, and ends as any other: it starts the builds its
    pull calls for and records its status. An error of the round is raised here, or printed on stderr when nobody
    waits for it any more."""
    answer: Future[Answer] = Future()

    def run() -> None:
        """The round, with its answer or its error kept."""
        try:
            answer.set_result(round_())
        except BaseException as error:  # noqa: BLE001 - raised or printed by whoever has the answer
            answer.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    # Past the deadline every call but those after a begun merge ends at once, and so does the round.
    while not wait([answer], timeout=max(0.05, git.left())).done:
        if git.begun and git.left() <= 0:
            answer.add_done_callback(_print_error)
            return None
    return answer.result()


def _print_error(answer: "Future[Answer]") -> None:
    """Print on stderr what a round nobody waits for any more raised, if it did."""
    error = answer.exception()
    if error is not None:
        traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)


class PullShare:
    """The process's one --git-pull per repository: a lock that serializes pulls, and the last pull while it is fresh
    enough to stand for a new one. Its age is measured on the system's clock, which goes on while the computer sleeps;
    time.monotonic stands still then, and a pull from before the sleep would pass for a new one. A pull that began
    before somebody asked for a rebuild (ask) never stands for that rebuild's: the commit they mean may have been
    pushed in between. Owned by the composition root; held_checkout and SyncWatch.once share it."""

    def __init__(self, clock: Clock = time.time) -> None:
        """No pull yet: the next shared pull runs."""
        self.lock: threading.Lock = threading.Lock()
        self.clock: Clock = clock
        self.at: float = 0.0
        self.last: PullOutcome | None = None
        self.asks: object = object()  # a new object for every ask, so that no two are ever taken for one another
        self.answers: object = None  # the ask that had been made when the last pull began

    def ask(self) -> None:
        """Somebody asks for a rebuild now: only a pull that begins from here on is shared (fresh). Takes no lock, so
        a request never waits here for a running pull."""
        self.asks = object()

    def remember(self, outcome: PullOutcome, asks: object) -> None:
        """Record a pull that just ran; asks is self.asks as read before it began. The caller holds the lock."""
        self.at, self.last, self.answers = self.clock(), outcome, asks

    def fresh(self) -> PullOutcome | None:
        """The last pull when it is less than PULL_SHARE_S old and nobody asked for a rebuild since it began, else
        None. A pull that seems to come from the future (the clock was set back) has no known age and is not fresh.
        The caller holds the lock."""
        if self.answers is not self.asks:
            return None
        return self.last if 0 <= self.clock() - self.at < PULL_SHARE_S else None


@contextlib.contextmanager
def held_checkout(share: PullShare, several: bool, run: Callable[[], PullOutcome]) -> Generator[dict[str, object]]:
    """A build's pull, as its `pull` record, and the stretch in which the build reads HEAD and copies the checkout.

    One document (several False) pulls on every build, unshared, and holds nothing: its pulls only ever run under its own
    build lock (its builds, the watch's rounds). With several documents the pull runs under the share's lock, and one
    that is still fresh (PullShare.fresh) is reused with shared=True instead of pulling again - so two documents
    rebuilding at once never collide on git fetch/merge (.git/index.lock). The lock stays held until the caller leaves
    the block: no other document's pull moves the checkout while this build reads its HEAD and copies it
    (docs/handbook/build-sync.md §여러 문서에서의 pull). Callers take it after their own build lock; nothing that holds
    the share's lock waits for a build lock."""
    if not several:
        yield dict(pull_record(run()))
        return
    with share.lock:
        last = share.fresh()
        if last is not None:
            yield dict(pull_record(last), shared=True)
            return
        asks = share.asks
        outcome = run()
        share.remember(outcome, asks)
        yield dict(pull_record(outcome))


def start_due_commands(docs: Iterable[Doc], due: Callable[[Doc], bool], start_build: Callable[[Doc], object]) -> None:
    """Start the build of every figure document among docs whose build command is due (due; docs/adr/
    0059-figure-document-builds.md D4) - after a LaTeX rebuild's pull, which may have fast-forwarded a figure's source
    without any watch round seeing HEAD move. A document already building turns the start away (BuildBusy); its command
    stays due and the next round, rebuild or close starts it."""
    for D in docs:
        if runs_command(D) and due(D):
            start_build(D)


def round_pulled(out: Status) -> bool:
    """Whether a round's status says its pull went through - it fast-forwarded or found nothing new (updated, updating,
    current, or a build failure kept from the documents: error with reason build_failed) - rather than being refused
    or deferred."""
    state = out.get("state")
    return state in ("updated", "updating", "current") or (state == "error" and out.get("reason") == "build_failed")


def settle_command(
    D: Doc,
    due: Callable[[Doc], bool],
    start_build: Callable[[Doc], object],
    deadline: float,
    ticks: Clock,
    starts: int = SETTLE_STARTS,
) -> bool:
    """Wait until figure document D's build command is neither running nor due, or until deadline (a ticks() reading):
    while D's build lock is held, wait for it; once it is free and the command is due, start the build (start_build)
    and wait again, at most `starts` times. A close calls this after its round (SyncService.refresh_watched), so it
    waits for the command even when the round in flight fast-forwarded and has not started it yet, or a LaTeX rebuild's
    pull moved HEAD earlier. True when D ended free and not due in time; False when the deadline came first (a build
    goes on by itself) or the starts ran out."""
    for attempt in range(starts + 1):
        if not D.lock.acquire(timeout=max(0.0, deadline - ticks())):
            return False
        D.lock.release()
        if not due(D):
            return True
        if attempt == starts:
            break
        start_build(D)
    return False


# ---------------------------------------------------------------- the remote-main watch


def _progress(D: Doc, last_failed: Callable[[Doc], bool], built_head: Callable[[Doc], str]) -> DocProgress:
    """Where rebuildable document D's build stands for the watch status: running, or at rest with its published commit
    and whether its last build failed."""
    if D.lock.locked():
        return Building()
    return Built(built_head(D), last_failed(D))


class SyncWatch:
    """The remote-main watch's status (GET /api/meta's `sync`) and its lock; one per process, owned by the composition
    root. `record` is read and written only under `lock`."""

    def __init__(self) -> None:
        """Before the first round: "checking"."""
        self.lock: threading.Lock = threading.Lock()
        self.record: Status = initial_status()
        self._logged: str | None = None  # the reason the log told last (_log)

    def status(
        self,
        docs: Iterable[Doc],
        enabled: bool,
        last_failed: Callable[[Doc], bool],
        built_head: Callable[[Doc], str],
    ) -> Status:
        """The status for GET /api/meta: "disabled" without --git-pull. An "updating" status is settled here once every
        rebuildable document (built from source, or a figure document with a build command) was built from the pulled
        commit ("current"), or one still behind it failed its build ("error", build_failed). Returns a copy."""
        if not enabled:
            return disabled()
        with self.lock:
            record = dict(self.record)
        head = record.get("head_after")
        if record.get("state") != "updating" or not head:
            return record
        done = settled(head, [_progress(D, last_failed, built_head) for D in list(docs) if D.rebuildable])
        if done is None:
            return record
        with self.lock:
            if self.record.get("state") == "updating" and self.record.get("head_after") == head:
                self.record.update(done)
            return dict(self.record)

    def _log(self, outcome: PullOutcome) -> None:
        """Say on stderr why main cannot be pulled, in git's words, when the reason is another than the last round's.
        The page has only the reason: many causes share one, and what mends each stands in what git said."""
        match outcome:
            case PullSkipped(reason=reason, said=said) | PullFailed(reason=reason, said=said):
                if reason != self._logged:
                    print("main sync: " + ": ".join(part for part in (reason, said) if part), file=sys.stderr)
                self._logged = reason
            case Pulled() | UpToDate():
                self._logged = None

    def once(
        self,
        docs: Iterable[Doc],
        enabled: bool,
        run: Callable[[], PullOutcome],
        share: PullShare,
        start_build: Callable[[Doc], object],
        stamp: Stamp,
        built_head: Callable[[Doc], str],
        deadline: float | None = None,
        ticks: Clock = time.monotonic,
        *,
        command_due: Callable[[Doc], bool] = lambda D: False,
        last_failed: Callable[[Doc], bool] = lambda D: False,
        worth_building: Callable[[Doc], bool] = lambda D: True,
    ) -> Status:
        """One round: pull remote main and start the build of each rebuildable document the pull calls for - a document
        built from source the pull left behind (needs_rebuild) unless its input is the one whose build failed already
        (worth_building, asked only of a document that is behind; by default every one is worth it), a figure document with a build command whose command is
        due (needs_figure_build with command_due: its last run was for another commit than the one checked out after the
        pull; by default none is), whether this pull moved HEAD or found nothing new. Also run on a --no-build startup.

        A round that found nothing new and started nothing is "current" only when no rebuildable document is still
        behind the commit with its last build failed (last_failed; by default none has) - the rule an "updating" status
        settles by (status, rules.settled). Otherwise it stays ("error", build_failed): a document whose build failed for
        this commit is not built again, so without this the next round would report the failure gone.

        A round is deferred ("deferred", building) when any rebuildable document is building. Otherwise the build lock
        of every such document is held during the pull, so a fast-forward never lands while a build is mid-copy or a
        figure command reads the checkout. The pull is shared-recorded (PullShare) like a build's, unless its refusal
        is the round's own - a rule of the watch, a close's budget that ran out (rules.concerns_builds). Returns the
        round's status; "updating" when builds were started.

        deadline (a ticks() reading; None for the watch) makes the round wait for those build locks and for the pull
        lock until then instead of deferring at once: a close's refresh must see the pull another round is making end,
        then pull itself. Past the deadline it is deferred like the watch's round. The locks are taken in document
        order, so two waiting rounds never hold each other up."""
        if not enabled:
            return disabled()
        source_docs = [D for D in docs if D.rebuildable]

        def take(lock: threading.Lock) -> bool:
            """lock taken: at once for the watch, or within what is left before the deadline."""
            if deadline is None:
                return lock.acquire(blocking=False)
            return lock.acquire(timeout=max(0.0, deadline - ticks()))

        held: list[threading.Lock] = []
        for D in [*source_docs, None]:
            lock = share.lock if D is None else D.lock
            if D is None and deadline is None:
                lock.acquire()  # the watch's round waits for a shared pull as it always did
            elif not take(lock):
                for other in reversed(held):
                    other.release()
                out = deferred(stamp())
                with self.lock:
                    self.record.update(out)
                return out
            held.append(lock)
        try:
            asks = share.asks
            outcome = run()
            if concerns_builds(outcome, in_budget=deadline is not None):
                share.remember(outcome, asks)
        finally:
            for lock in reversed(held):
                lock.release()

        if deadline is None:  # a close's refusal may be its budget's
            self._log(outcome)
        out = after_pull(outcome, stamp())
        with self.lock:
            self.record.clear()
            self.record.update(out)
        if out["state"] in ("updated", "current"):
            head = out.get("head_after") or ""
            for doc in source_docs:
                due = (
                    needs_rebuild(outcome, head, built_head(doc)) and worth_building(doc)
                    if doc.builds_from_source
                    else needs_figure_build(outcome, command_due(doc))
                )
                if due:
                    start_build(doc)
                    out["state"] = "updating"
            if out["state"] == "updating":
                with self.lock:
                    self.record["state"] = "updating"
            elif out["state"] == "current":
                done = settled(head, [_progress(D, last_failed, built_head) for D in source_docs])
                if done is not None and done["state"] == "error":
                    out.update(done)
                    with self.lock:
                        self.record.update(done)
        return out

    def watch(
        self,
        stop: threading.Event,
        every: float,
        once: Callable[[], Status],
        stamp: Stamp,
        ahead: Callable[[], bool] = lambda: False,
    ) -> None:
        """The watch thread's body: a round right away, then one every `every` seconds (a deferred round retries within
        DEFERRED_RETRY_S) until `stop` is set. A round whose fetch ran out of time is followed by `ahead`, the long
        fetch without the locks (fetch_ahead; by default there is none), and at once by another round when that got
        through; meanwhile the status stays as the round left it. A round that crashes is printed to stderr and recorded
        as ("error", unexpected); the thread goes on."""
        while not stop.is_set():
            try:
                result = once()
                if result.get("reason") == "fetch_timeout" and ahead():
                    result = once()
            except Exception:  # noqa: BLE001 — the next round will retry
                traceback.print_exc(file=sys.stderr)
                with self.lock:
                    self.record.update(unexpected(stamp()))
                result = {"state": "error"}
            if stop.wait(min(DEFERRED_RETRY_S, every) if result.get("state") == "deferred" else every):
                break
