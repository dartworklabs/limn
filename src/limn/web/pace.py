"""How long a client may take to send a request and to take its answer (docs/handbook/api.md §요청 형식과 경계).

A socket's own timeout bounds one call. A client that moves a byte before each call runs out would keep its
connection, the connection's thread and its place under --max-connections for as long as it likes. So everything a
client sends or takes is one transfer with a time limit as a whole: the socket's timeout, and the time the slowest rate
served gives its size. A client that does not keep up is cut off like one that stopped (TimeoutError).
"""

import io
import socket
import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from _typeshed import WriteableBuffer


@final
class Pace:
    """One connection's time limits: whether a transfer is under way, and until when it may last."""

    def __init__(self, connection: socket.socket, timeout: float, rate: float) -> None:
        """Serve a client that moves at least `rate` bytes per second and never stands still for `timeout` seconds."""
        self._connection = connection
        self._timeout = timeout
        self._rate = rate
        self._until: float | None = None

    def reader(self) -> io.BufferedReader:
        """The connection's input, every read from the socket a step."""
        return io.BufferedReader(_Input(self._connection.makefile("rb", buffering=0), self))

    def await_request(self) -> None:
        """Nothing is under way: the next step waits `timeout` for a request to begin. What is read from then on, its
        line and headers, is a transfer of `timeout` seconds."""
        self._until = None

    def begin(self, size: int) -> None:
        """A transfer of size bytes, in either direction, begins now."""
        self._until = time.monotonic() + self._timeout + size / self._rate

    @contextmanager
    def step(self) -> Generator[None]:
        """The block's one socket call lasts no longer than `timeout`, nor than what is left of the transfer.
        TimeoutError when nothing is left."""
        until = self._until
        left = self._timeout if until is None else until - time.monotonic()
        if left <= 0:
            raise TimeoutError("the client did not keep up")
        self._connection.settimeout(min(self._timeout, left))
        try:
            yield
        finally:
            self._connection.settimeout(self._timeout)
        if until is None:
            self.begin(0)


@final
class _Input(io.RawIOBase):
    """A socket's unbuffered input, each read a step of the connection's pace."""

    def __init__(self, stream: socket.SocketIO, pace: Pace) -> None:
        """Read stream, and close it with this one."""
        super().__init__()
        self._stream = stream
        self._pace = pace

    def readable(self) -> bool:
        """Yes: a buffer asks before it reads."""
        return True

    def readinto(self, buffer: "WriteableBuffer", /) -> int | None:
        """The next bytes that arrive, at most the buffer's size; 0 once the client has closed its side."""
        with self._pace.step():
            return self._stream.readinto(buffer)

    def close(self) -> None:
        """Close the socket's input too."""
        self._stream.close()
        super().close()
