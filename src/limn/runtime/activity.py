"""Per-run request activity and best-effort systemd status from the listener's accepting loop."""

import os
import socket
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import final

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

    @contextmanager
    def request(self, *, renew: bool = True) -> Generator[None, None, None]:
        """Protect a response in flight. Only interactive requests extend the idle window at either end."""
        with self._lock:
            self._in_flight += 1
            if renew:
                self._last_use = int(self._clock())
        try:
            yield
        finally:
            with self._lock:
                self._in_flight -= 1
                if renew:
                    self._last_use = int(self._clock())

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
