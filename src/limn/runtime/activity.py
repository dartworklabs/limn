"""Per-run request activity and best-effort systemd status from the listener's accepting loop."""

import os
import socket
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import final

from limn.platform.effects import Changes
from limn.runtime.startup import app_version


@final
class RequestActivity:
    """The only state shared between request threads and the reporter, independent of persistent instance state."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Start the idle window at startup, on the same monotonic clock the updater uses."""
        self._clock = clock
        self._lock = threading.Lock()
        self._last_use = int(clock())
        self._in_flight = 0
        self._last_login: str | None = None
        self._previous_use = self._last_use
        self._writes: dict[int, Changes] = {}

    def _record(self, login: str | None) -> None:
        if self._last_login != login:
            self._previous_use = self._last_use
            self._last_login = login
        self._last_use = int(self._clock())

    def manual_wait(self, login: str) -> int:
        """Only the last human can discount their own consecutive activity. Startup counts as unknown."""
        with self._lock:
            other = self._previous_use if login == self._last_login else self._last_use
            return max(0, other + 900 - int(self._clock()))

    def manual_window(self, login: str) -> tuple[int, int]:
        """Freeze a cutoff strictly before the next possible renewal, even with whole-second signals."""
        with self._lock:
            other = self._previous_use if login == self._last_login else self._last_use
            now = int(self._clock())
            return max(0, other + 900 - now, self._last_use + 1 - now), self._last_use

    @contextmanager
    def request(self, *, renew: bool = True, login: str | None = None) -> Generator[None, None, None]:
        """Protect a response in flight. Only interactive requests extend the idle window at either end."""
        with self._lock:
            self._in_flight += 1
            if renew:
                self._record(login)
        try:
            yield
        finally:
            with self._lock:
                self._in_flight -= 1
                if renew:
                    self._record(login)

    @contextmanager
    def answering(self, changes: Changes) -> Generator[None, None, None]:
        """Keep on record, until its answer is out, what a POST has changed (wait_answered)."""
        key = id(changes)
        self._writes[key] = changes
        try:
            yield
        finally:
            del self._writes[key]

    def wait_answered(self, timeout: float = 2.0) -> None:
        """Wait, at most timeout seconds, until each POST that has changed something has answered. For a process about to
        exit that lets no write start any more (RunResources.finish_pin_write): who hears nothing of a write that was
        made asks for it again. One that has changed nothing is not waited for. Takes no lock, because a signal's
        handler calls it on the listening thread, which may hold this one's."""
        deadline = time.monotonic() + timeout
        while any(changes.changed for changes in list(self._writes.values())) and time.monotonic() < deadline:
            time.sleep(0.01)

    def snapshot(self) -> tuple[int, int, bool] | None:
        """Read monotonic seconds now, last use and outstanding work together. Skip a contended listener tick."""
        if not self._lock.acquire(blocking=False):
            return None
        try:
            return int(self._clock()), self._last_use, self._in_flight > 0
        finally:
            self._lock.release()


@final
class StatusReporter:
    """Publish a single aggregate STATUS from the accepting process. No addresses or request data go on the wire."""

    def __init__(self, address: str, activity: RequestActivity, builds_running: Callable[[], bool]) -> None:
        """Bind the run's counters and nonblocking build probe to systemd's filesystem or abstract socket."""
        self._address = "\0" + address[1:] if address.startswith("@") else address
        self._activity = activity
        self._builds_running = builds_running
        self._previous: tuple[int, int, bool] | None = None

    def __call__(self) -> None:
        """Report every five seconds and on changes, coalescing bursts within a second. A lost update expires."""
        snapshot = self._activity.snapshot()
        if snapshot is None:
            return
        now, last_use, active = snapshot
        previous = self._previous
        if previous is not None and now == previous[0]:
            return
        busy = active or self._builds_running()
        if previous is not None and now - previous[0] < 5 and (last_use, busy) == previous[1:]:
            return
        self._previous = now, last_use, busy
        message = f"STATUS=limn-v1 {app_version()} {os.getpid()} {now} {last_use} {int(busy)}"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                sock.sendto(message.encode("ascii"), self._address)
        except (OSError, ValueError):
            # A missing or full notification socket must never delay or terminate HTTP service.
            return
