"""Open sessions into a container for the tools a drag asks many times (docs/handbook/build-sync.md §컨테이너의 TeX).

A session is one `docker exec` that runs tex_image/serve.pl and answers calls one at a time. A call takes an idle
session or opens another, so calls at the same time do not wait for each other.
"""

import contextlib
import math
import os
import select
import subprocess
import threading
import time
import zlib
from collections.abc import Sequence
from typing import final

IDLE_MAX = 4  # sessions kept open between calls
GRACE_S = 5.0  # seconds past a call's own limit before the whole session is given up


class SessionLost(Exception):
    """The session ended or broke off its answer; the call may be made again on another one."""


def unpacked(sent: bytes, size: int) -> bytes:
    """The size bytes that sent, one whole zlib stream, holds. Raises SessionLost for any other content - a stream that
    broke off, whose checksum is missing or wrong, or that something follows - and unpacks no more than size says."""
    stream = zlib.decompressobj()
    try:
        text = stream.decompress(sent, max(size, 1))  # 0 would unpack without end
        over = b"" if stream.eof else stream.decompress(stream.unconsumed_tail, 1)
    except zlib.error as error:
        raise SessionLost from error
    if len(text) != size or over or not stream.eof or stream.unused_data:
        raise SessionLost
    return text


@final
class Session:
    """One open serve.pl, used by one call at a time."""

    def __init__(self, command: Sequence[str]) -> None:
        """Start command, the docker client that runs serve.pl. Raises OSError when it cannot be started."""
        self.process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            start_new_session=True,
        )
        self.unread = bytearray()

    def more(self, deadline: float) -> None:
        """Add what arrives next to unread. Raises SessionLost when the session ended, TimeoutError at deadline."""
        assert self.process.stdout is not None, "stdout is piped"
        source = self.process.stdout.fileno()
        ready = select.poll()  # select() fails on a descriptor past 1023, which a long-lived server may hold
        ready.register(source, select.POLLIN)
        if not ready.poll(max(0.0, deadline - time.monotonic()) * 1000):
            raise TimeoutError
        piece = os.read(source, 1 << 20)
        if not piece:
            raise SessionLost
        self.unread += piece

    def line(self, deadline: float) -> bytes:
        """The next line of the answer. Raises as more() does."""
        while b"\n" not in self.unread:
            self.more(deadline)
        end = self.unread.index(b"\n") + 1
        answer = bytes(self.unread[:end])
        del self.unread[:end]
        return answer

    def read(self, size: int, deadline: float) -> bytes:
        """The next size bytes of the answer. Raises as more() does."""
        while len(self.unread) < size:
            self.more(deadline)
        answer = bytes(self.unread[:size])
        del self.unread[:size]
        return answer

    def call(self, command: Sequence[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        """Run one tool. Raises subprocess.TimeoutExpired when it ran longer than timeout, rounded up to a second, or
        when the session did not say so within GRACE_S more, which ends the session; SessionLost when the session ended
        before its answer did."""
        request = b"\0".join(os.fsencode(part) for part in command)
        seconds = max(1, math.ceil(timeout))
        deadline = time.monotonic() + seconds + GRACE_S
        assert self.process.stdin is not None, "stdin is piped"
        try:
            self.process.stdin.write(b"%d %d\n" % (seconds, len(request)) + request)
        except OSError as error:
            raise SessionLost from error
        try:
            status, late, said, warned, packed = (int(word) for word in self.line(deadline).split())
            out = unpacked(self.read(packed, deadline), said) if packed else self.read(said, deadline)
            err = self.read(warned, deadline)
        except ValueError as error:
            raise SessionLost from error
        except TimeoutError as error:
            self.close()
            raise subprocess.TimeoutExpired(list(command), timeout) from error
        if late:
            raise subprocess.TimeoutExpired(list(command), timeout, out, err)
        return subprocess.CompletedProcess(list(command), status, out, err)

    def close(self) -> None:
        """End the session. Closing again does nothing."""
        for pipe in (self.process.stdin, self.process.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()
        self.process.kill()
        self.process.wait()


@final
class Sessions:
    """The sessions of one container; `run` is a limn.platform.tool_route.Route."""

    def __init__(self, command: Sequence[str]) -> None:
        """command opens one session. None is opened before the first call."""
        self._command = tuple(command)
        self._idle: list[Session] = []
        self._closed = False
        self._lock = threading.Lock()

    def run(self, command: Sequence[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        """Run one tool, on a fresh session when an idle one turns out to have ended. Raises subprocess.TimeoutExpired
        as subprocess.run does, and FileNotFoundError when the container has no such tool or cannot be reached."""
        while True:
            with self._lock:
                kept = self._idle.pop() if self._idle else None
            try:
                session = kept or Session(self._command)
            except OSError as error:
                raise FileNotFoundError(command[0]) from error
            try:
                done = session.call(command, timeout)
            except subprocess.TimeoutExpired:
                self._give_back(session)
                raise
            except SessionLost:
                session.close()
                if kept is None:
                    raise FileNotFoundError(command[0]) from None
                continue
            except BaseException:
                session.close()
                raise
            self._give_back(session)
            if done.returncode == 127:
                raise FileNotFoundError(command[0])
            return done

    def _give_back(self, session: Session) -> None:
        """Keep session for the next call, or end it when it has ended, enough are idle or the run has closed."""
        with self._lock:
            keep = session.process.poll() is None and not self._closed and len(self._idle) < IDLE_MAX
            if keep:
                self._idle.append(session)
        if not keep:
            session.close()

    def close(self) -> None:
        """End the idle sessions; one still answering ends when its call does."""
        with self._lock:
            self._closed = True
            idle, self._idle = self._idle, []
        for session in idle:
            session.close()
