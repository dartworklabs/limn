"""Ending a child process that ran out of time, with everything it started (docs/handbook/build-sync.md §git 프로세스).

A child Limn starts with start_new_session=True leads its own process group: the ssh or remote helper a git fetch
starts, and the pdflatex or bibtex latexmk starts, are in that group. Killing only the child would orphan them, still
holding locks (.git/index.lock) and the child's output pipes. end_group() kills the group, then reads what is left of
the output for a bounded time: a process that left the group (its own session) can keep the pipes open for as long as
it runs, and nothing may wait for it.
"""

import contextlib
import os
import signal
import subprocess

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
