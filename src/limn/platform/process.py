"""Ending a child process that ran out of time, with everything it started (docs/handbook/build-sync.md §git 프로세스).

A child Limn starts with start_new_session=True leads its own process group: the ssh or remote helper a git fetch
starts, and the pdflatex or bibtex latexmk starts, are in that group. Killing only the child would orphan them, still
holding locks (.git/index.lock) and the child's output pipes. end_group() kills the group, then reads what is left of
the output for a bounded time: a process that left the group (its own session) can keep the pipes open for as long as
it runs, and nothing may wait for it.

Such a group does not hear what ends Limn either - Ctrl+C and a closed terminal reach Limn's own group only - and
nobody would be left to end it when its time is up. What runs under ends_with_limn() is killed when Limn exits.
"""

import atexit
import contextlib
import os
import signal
import subprocess
from collections.abc import Generator

DRAIN_S = 5.0  # seconds a killed group's output is still read before the pipes are closed unread


def end_group(process: subprocess.Popen[str], drain_s: float = DRAIN_S) -> tuple[str, str]:
    """Kill the process group `process` leads (it was started with start_new_session=True) and reap it.

    Returns what it wrote to its piped stdout and stderr ("" for a stream not piped), read for at most drain_s seconds
    after the kill; when a process outside the group still holds a pipe by then, the pipes are closed and ("", "") is
    returned. So is ("", "") when the output cut off by the kill cannot be decoded (a multibyte character split in
    text mode): the caller is ending the process for its own reason, which a decoding error must not hide. A group that
    already ended is reaped the same way. Never raises for the process's state or output."""
    with contextlib.suppress(OSError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        out, err = process.communicate(timeout=drain_s)
    except (subprocess.TimeoutExpired, ValueError):
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
        process.wait()
        return "", ""
    return out or "", err or ""


_running: set[subprocess.Popen[str]] = set()  # the leaders of the groups that ends_with_limn() holds now


@contextlib.contextmanager
def ends_with_limn(process: subprocess.Popen[str]) -> Generator[None]:
    """While the body runs, the group `process` leads does not outlive Limn: it is killed when an exception leaves the
    body (Ctrl+C in the main thread) and when Limn exits with the body still running in another thread (end_running).
    A SIGKILL of Limn itself leaves the group behind."""
    _running.add(process)
    try:
        yield
    except BaseException:
        end_group(process)
        raise
    finally:
        _running.discard(process)


@atexit.register
def end_running() -> None:
    """Kill every group held by ends_with_limn() whose leader still runs. Waits for nothing; at exit nobody is left to
    read their output."""
    for process in list(_running):
        if process.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
