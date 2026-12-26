"""The server's own output, which may be lost and must not cost the work it tells of.

A server runs for months and writes a line now and then. What it writes to can be gone by then: the disk of the log file is
full, the program that read the pipe has ended, the terminal was closed. A print that raises then would answer a change
already on disk with nothing, and end a background thread for the rest of the run."""

import contextlib
import io
import sys
from collections.abc import Generator
from typing import TextIO


class LastingOutput(io.TextIOBase):
    """Writes to `stream` what can be written and drops the rest: no write or flush raises for what the stream leads to. Each
    line is tried anew, so the output goes on once there is room again. None, what Python has for a descriptor that was
    closed before the program began, takes nothing."""

    def __init__(self, stream: TextIO | None) -> None:
        """Nothing is written yet; the stream stays its owner's to close."""
        super().__init__()
        self._stream: TextIO | None = stream

    def writable(self) -> bool:
        """Always: text that cannot be passed on is dropped."""
        return True

    def fileno(self) -> int:
        """The stream's descriptor, for a child process that is to share it; OSError when it has none."""
        if self._stream is None:
            raise io.UnsupportedOperation("no output")
        return self._stream.fileno()

    def isatty(self) -> bool:
        """Whether a person reads along at a terminal."""
        return self._stream is not None and self._stream.isatty()

    def write(self, text: str, /) -> int:
        """Pass text on, or drop it; its length either way."""
        if self._stream is not None:
            with contextlib.suppress(OSError, ValueError):  # ValueError: the stream was closed
                self._stream.write(text)
        return len(text)

    def flush(self) -> None:
        """Pass on what the stream still holds, or leave it there."""
        if self._stream is not None:
            with contextlib.suppress(OSError, ValueError):
                self._stream.flush()


@contextlib.contextmanager
def lasting_output() -> Generator[None, None, None]:
    """Let this process's standard output and standard error be LastingOutput inside the block, for every thread."""
    before = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = LastingOutput(before[0]), LastingOutput(before[1])
    try:
        yield
    finally:
        sys.stdout, sys.stderr = before
