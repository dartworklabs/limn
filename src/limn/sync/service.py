"""Bind one run's documents, Git runner and build starter to synchronization."""

import contextlib
import sys
import threading
import time
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from limn.runtime.documents import Doc
from limn.sync import run
from limn.sync.link_service import Confined
from limn.sync.rules import MAIN, Followed, Status, deferred

# The most a close waits for its document's files before it is written (refresh_watched): the pull, a round in flight
# and the import together. Agents close with a plain curl and no --max-time, and an agent's shell may stop a command
# after 120 s; past this the close is written and announced anyway, and the watch brings the figure in later. A
# document with a build command adds the build timeout to it: the close waits until its command is neither due nor
# running (docs/adr/0059-figure-document-builds.md D4).
REFRESH_BUDGET_S = 30.0


@dataclass(frozen=True)
class SyncContext:
    """The current run facts used by pull and the remote main watch. refresh_now brings a watched document's pages up
    to date within the seconds it is given and reports the local publication for a figure. ticks is a clock that never
    goes back; with refresh_budget it bounds a close's refresh. build_timeout (--build-timeout, seconds) is added to
    that bound for a document with a build command. git runs the pulls, git_until the watch's long fetch. writing
    is held while a pull writes the checkout (run.pull). command_due
    says whether a figure document's build command is due (the builds' command_due: its last run was for another commit
    than the one checked out); by default none is. worth_building says whether a document built from source is worth a
    build nobody asked for (the builds' worth_building: not while the input is the one that just failed); by default
    every one is."""

    manuscript: Path
    enabled: bool
    docs: Sequence[Doc]
    share: run.PullShare
    watch: run.SyncWatch
    start_build: Callable[[Doc], object]
    last_failed: Callable[[Doc], bool]
    built_head: Callable[[Doc], str]
    refresh_now: Callable[[Doc, float], Literal["current", "pending", "unknown"] | None]
    git: run.Git
    git_until: run.GitUntil
    writing: run.Writing
    stamp: run.Stamp = run.local_stamp
    refresh_budget: float = REFRESH_BUDGET_S
    ticks: run.Clock = time.monotonic
    build_timeout: float = 0.0
    command_due: Callable[[Doc], bool] = lambda doc: False
    worth_building: Callable[[Doc], bool] = lambda doc: True
    confined: Confined | None = None  # what no pull may lead elsewhere (run.pull)
    followed: Followed = MAIN  # the branch the watch and a close fast-forward


@dataclass
class SyncService:
    """One run's synchronization operations, with its current context read on each call."""

    context: Callable[[], SyncContext]

    @contextlib.contextmanager
    def checkout(self) -> Generator[dict[str, object]]:
        """A LaTeX build's pull record, shared briefly across documents of one manuscript, held while the build reads
        HEAD and copies the checkout (run.held_checkout: with several documents no other pull moves the checkout until
        the block ends). Its fast-forward may bring a figure document's source too: once the block ends, every figure
        document whose build command that left due gets its build started (run.start_due_commands; docs/adr/
        0059-figure-document-builds.md D4). That happens also when the block ends in an exception (a copy that broke
        unexpectedly), which then still propagates: the pull happened either way. If starting them fails too, that
        failure is warned on stderr and the block's exception is the one raised."""
        c = self.context()
        pulled: dict[str, object] | None = None
        try:
            with run.held_checkout(
                c.share,
                len(c.docs) > 1,
                lambda: run.pull(c.manuscript, main_only=False, git=c.git, writing=c.writing, confined=c.confined),
            ) as record:
                pulled = record
                yield record
        except BaseException:
            if pulled is not None and pulled.get("state") in ("ok", "up_to_date"):
                try:
                    run.start_due_commands(c.docs, c.command_due, c.start_build)
                except Exception as e:  # the build's own failure is the one to report; this one is only noted
                    with contextlib.suppress(OSError, ValueError):  # a closed or broken stderr must not replace it
                        print("warning: figure builds a pull left due were not started: %r" % e, file=sys.stderr)
            raise
        if record.get("state") in ("ok", "up_to_date"):
            run.start_due_commands(c.docs, c.command_due, c.start_build)

    def status(self) -> Status:
        """The current remote main watch status for GET /api/meta."""
        c = self.context()
        return c.watch.status(c.docs, c.enabled, c.last_failed, c.built_head)

    def once(self) -> Status:
        """Pull remote main once and start builds for documents left behind."""
        c = self.context()
        return c.watch.once(
            c.docs,
            c.enabled,
            lambda: run.pull(
                c.manuscript, main_only=True, git=c.git, writing=c.writing, followed=c.followed, confined=c.confined
            ),
            c.share,
            c.start_build,
            c.stamp,
            c.built_head,
            ticks=c.ticks,
            command_due=c.command_due,
            worth_building=c.worth_building,
            last_failed=c.last_failed,
        )

    def refresh_watched(self, key: str) -> Status:
        """Bring the files of the document keyed `key` up to date before a close of one of its pins is announced
        (docs/handbook/api.md §닫을 때 사유 남기기), all within c.refresh_budget seconds: one watch round now with the
        periodic check's rules (fast-forward only, main only, a clean tree; nothing at all without --git-pull), which
        waits for a round or a LaTeX build in flight instead of deferring at once and gives every git call only what is
        left of the budget (run.Within) - but a merge, once begun, is never stopped: one that outlasts the budget goes
        on with its round, and the close goes on without it (run.answer_by); then the import or redraw that document's
        files call for, given the rest (refresh_now). A figure document with a build command gets c.build_timeout more:
        after a round that pulled or found nothing new, the close waits until its command is neither due nor running,
        starting it when it is due and free (run.settle_command) - a round in flight may have fast-forwarded and not yet
        started it, or a LaTeX rebuild's pull may have moved HEAD before. A key this run does not serve is pulled for and
        refreshed never. Returns the round's status - "deferred" when the budget ran out before it could pull, or before
        its merge ended. Only this call's answer includes the local figure publication. A failed pull, unsettled command
        or timeout leaves it unknown even with old pages on screen."""
        c = self.context()
        doc = next((d for d in c.docs if d.key == key), None)
        budget = c.refresh_budget + (c.build_timeout if doc is not None and doc.runs_build_command else 0.0)
        deadline = c.ticks() + budget
        bounded = run.Within(c.git, deadline, c.ticks)
        out = run.answer_by(
            lambda: c.watch.once(
                c.docs,
                c.enabled,
                lambda: run.pull(
                    c.manuscript,
                    main_only=True,
                    git=bounded,
                    writing=c.writing,
                    followed=c.followed,
                    confined=c.confined,
                ),
                c.share,
                c.start_build,
                c.stamp,
                c.built_head,
                command_due=c.command_due,
                worth_building=c.worth_building,
                last_failed=c.last_failed,
                deadline=deadline,
                ticks=c.ticks,
            ),
            bounded,
        ) or deferred(c.stamp())
        if doc is not None:
            settled = True
            if doc.runs_build_command and run.round_pulled(out):
                settled = run.settle_command(doc, c.command_due, c.start_build, deadline, c.ticks)
            publication = c.refresh_now(doc, max(0.0, deadline - c.ticks()))
            if doc.has_element_map and publication is not None:
                if not settled or (c.enabled and not run.round_pulled(out)) or c.ticks() >= deadline:
                    publication = "unknown"
                return dict(out, publication=publication)
        return out

    def watch(self, stop: threading.Event) -> None:
        """Keep checking remote main until this run stops, with a long fetch after a round that had no time for its own
        (run.fetch_ahead)."""
        c = self.context()

        def ahead() -> bool:
            """The long fetch, in the repository that the pulls are for."""
            if c.confined is None:
                return run.fetch_ahead(c.manuscript, c.git_until, stop)
            held = c.confined.repository
            return (held / ".git").exists() and c.confined.is_at(str(held)) and run.fetch_ahead(held, c.git_until, stop)

        c.watch.watch(stop, run.SYNC_EVERY_S, self.once, c.stamp, ahead)
