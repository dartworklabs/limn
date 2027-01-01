"""Process-owned locks, caches and long-lived thread registry."""

import contextlib
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar

from limn.platform.effects import require_writer
from limn.platform.files import FolderHold
from limn.platform.high_water import HighWater
from limn.platform.process import signals_later
from limn.platform.tailnet import DirectoryCache
from limn.security import access, people_store as people
from limn.security.access_store import AccessFile
from limn.security.readers_parse import ReaderBook, ReadersUnusable
from limn.security.readers_store import OWNERS_ALONE
from limn.security.token_parse import TokenRow

MERGE_ENDS_S = 10.0  # how long the end of the server waits for a pull that writes the manuscript's checkout

Viewer = TypeVar("Viewer", covariant=True)
Scope = TypeVar("Scope", covariant=True)
Jobs = TypeVar("Jobs", covariant=True)
Share = TypeVar("Share", covariant=True)
Watch = TypeVar("Watch", covariant=True)
Tokens = TypeVar("Tokens", covariant=True)
Maps = TypeVar("Maps", covariant=True)
Lines = TypeVar("Lines", covariant=True)
Pages = TypeVar("Pages", covariant=True)
Copies = TypeVar("Copies", covariant=True)


class WriteFence(Protocol):
    """A lock every writer of one kind of state-folder file holds while it writes (a document's build lock)."""

    def acquire(self, blocking: bool = ..., timeout: float = ...) -> bool:
        """Take the lock, waiting at most timeout seconds; whether it was taken."""
        ...

    def release(self) -> None:
        """Give the lock back."""
        ...


@dataclass(frozen=True)
class RuntimeResources(Generic[Viewer, Scope, Jobs, Share, Watch, Tokens, Maps, Lines, Pages, Copies]):
    """Mutable resources owned by one server process, grouped by lifecycle. The feature resources (viewer ...
    counted_copies) are typed by the composition root, which makes them; this module imports no feature. pin_lines is
    what the run's read-only pin readers keep of the pin files' lines (limn.pins.store.PinLines), page_folders
    what its build queries keep of the page folders on screen (limn.builds.page_folder_store.PageFolderCache), and pin_copies
    the lines each manuscript file had at its last pin re-sync (limn.pins.location.copies_store.SyncedCopies), and
    counted_copies the versions of each manuscript file whose line numbers the run answered (the same class): each
    is memory only, bounded where it is defined, gone with the run and never shared between two runs."""

    viewer: Viewer
    scope_cache: Scope
    revision_jobs: Jobs
    pull_share: Share
    sync_watch: Watch
    token_cache: Tokens
    figure_maps: Maps
    pin_lines: Lines
    page_folders: Pages
    pin_copies: Copies
    counted_copies: Copies
    pin_lock: threading.RLock = field(default_factory=threading.RLock)
    # Held while a pull writes the manuscript's checkout (writing_checkout). An RLock, so that finish_merge can come twice.
    checkout_lock: threading.RLock = field(default_factory=threading.RLock)
    merge_outlasts: threading.Event = field(default_factory=threading.Event)  # finish_merge has waited in vain
    # The highest pin number of the run, under pin_lock (limn.pins.store.PinStore.next_id).
    pin_numbers: HighWater = field(default_factory=HighWater)
    people_lock: threading.Lock = field(default_factory=threading.Lock)
    events_lock: threading.Lock = field(default_factory=threading.Lock)
    people_seen: people.SeenMemo = field(default_factory=dict)
    people_warning: people.UnreadableWarning = field(default_factory=people.UnreadableWarning)
    tokens_cache: access.FileCache[list[TokenRow] | access.TokensUnreadable] = field(default_factory=access.FileCache)
    roles_cache: access.FileCache[access.PeopleRoles] = field(default_factory=access.FileCache)
    access_cache: access.FileCache[AccessFile] = field(default_factory=access.FileCache)
    readers_cache: access.FileCache[ReaderBook | ReadersUnusable] = field(default_factory=access.FileCache)
    tailnet_cache: DirectoryCache = field(default_factory=DirectoryCache)
    tokens_warning: access.BreakageWarning = field(
        default_factory=lambda: access.BreakageWarning(access.NO_TOKENS_ACCEPTED)
    )
    access_warning: access.BreakageWarning = field(
        default_factory=lambda: access.BreakageWarning(
            "every person a header identifies is refused (access_unreadable) until it is fixed or removed"
        )
    )
    readers_warning: access.BreakageWarning = field(default_factory=lambda: access.BreakageWarning(OWNERS_ALONE))
    loopback_warning: access.WarnOnce = field(
        default_factory=lambda: access.WarnOnce(access.LOOPBACK_AGENT_DEPRECATION)
    )
    stopping: threading.Event = field(default_factory=threading.Event)
    threads: list[threading.Thread] = field(default_factory=list)
    # The run's hold on its state folder (<state>/.serve.lock), given by server.start(); released by stop().
    folder_holds: list[FolderHold] = field(default_factory=list)
    # The locks each document's writers hold (Doc.write_fences), given by server.prepare() before any build starts:
    # stop() takes them before it lets the folder go.
    write_fences: list[WriteFence] = field(default_factory=list)
    # What server.start() opened for the whole run and stop() closes last, once the threads that use it were stopped.
    closers: list[Callable[[], None]] = field(default_factory=list)

    def start_thread(self, target: Callable[..., object], *args: object) -> None:
        """Start and register one daemon that exits after ``stopping`` is set."""
        require_writer()
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        self.threads.append(thread)

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background work and let the state folder go (stop_writers), then let a pull end (finish_merge) and
        run each closer once, even when that failed."""
        try:
            self.stop_writers(timeout)
        finally:
            self.finish_merge()
            while self.closers:
                self.closers.pop()()

    def finish_pin_write(self, timeout: float = 5.0) -> None:
        """Wait, at most timeout seconds, until the pin write in progress has ended with the notice that tells the
        people it concerns, and let none start: pin_lock, which every writer holds until the notice is written, stays
        taken. For a process about to exit, whose request threads end wherever they are."""
        self.pin_lock.acquire(timeout=timeout)

    @contextlib.contextmanager
    def writing_checkout(self) -> Generator[None]:
        """What a pull holds while it writes the manuscript's checkout (limn.sync.run.pull): a stop of the server waits
        for it (finish_merge). A run with one document pulls in the main thread, which would answer a signal in the middle
        of the merge: there the signal waits as long as finish_merge does, and one that comes again does not."""
        with signals_later(MERGE_ENDS_S), self.checkout_lock:
            yield

    def finish_merge(self, timeout: float = MERGE_ENDS_S) -> None:
        """Wait, at most timeout seconds, until a pull that writes the manuscript's checkout is through or has put back
        what it wrote, and let none start. systemd tells the git of a pull to end together with the server, and nobody
        else would put its files back: a document may be missing, so that no server starts any more, and the rest reads as
        somebody's own change, so that nothing is pulled. A git that nobody told to end goes on alone after that time,
        and nobody waits for it again."""
        if not self.checkout_lock.acquire(timeout=0 if self.merge_outlasts.is_set() else timeout):
            self.merge_outlasts.set()

    def stop_writers(self, timeout: float) -> None:
        """Stop registered background work and join each thread once, then let the run's state folder go
        (folder_holds), so another run may write it.

        The folder is let go only when nothing of this run can write it any more: every registered thread has ended,
        and this has taken, within timeout, every lock a writer holds while it writes - each document's build,
        builds.json and holds.json locks (write_fences), then pin_lock (pins.jsonl, pins.md, the trash) and events_lock
        (events.jsonl), in the order writers take them. Those locks then stay taken: a stopped run writes none of those
        files more, even from a request thread that was still running. Revision jobs and the people and access files
        are guarded by their own cross-process file locks and are not fenced here. When a thread is still alive or a lock
        cannot be taken in time, the locks taken are given back and the hold stays until the process exits, which
        releases it. A run that holds no folder takes no lock; stopping again does nothing more."""
        self.stopping.set()
        for thread in self.threads:
            thread.join(timeout)
        holds = [hold for hold in self.folder_holds if hold.held]
        if not holds or any(thread.is_alive() for thread in self.threads):
            return
        deadline = time.monotonic() + timeout
        taken: list[WriteFence] = []
        for fence in [*self.write_fences, self.pin_lock, self.events_lock]:
            if not fence.acquire(timeout=max(0.0, deadline - time.monotonic())):
                for back in reversed(taken):
                    back.release()
                return
            taken.append(fence)
        for hold in holds:
            hold.release()
