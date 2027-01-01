"""Git processes bounded in time and output for the reads of revisions, and a commit's parents. The bounded runner is
the sandboxed comparison build's too."""

import contextlib
import os
import selectors
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from limn.platform.files import led_elsewhere
from limn.platform.git import git, git_command, git_env
from limn.revisions.history_parse import REVISION_ID_RE
from limn.revisions.refusal_values import StepFailed


def read_git(args: Sequence[str], repo: Path, timeout: float, limit: int) -> bytes | None:
    """What `git <args>` prints, through the bounded revision reader; None when it fails or passes a bound."""
    match git_exec(args, repo, timeout, limit):
        case (code, data, _):
            return data if code == 0 else None
        case StepFailed():
            return None


def revision_first_parent(repo: Path, commit: str) -> str | None:
    """The whole commit id of commit's first parent, "" for a root commit, None when git cannot tell (the source diff shows the
    whole commit for a pin in both cases)."""
    parents = commit_parents(repo, commit)
    if parents is None:
        return None
    return parents[0] if parents else ""


def commit_parents(repo: Path, commit: str) -> list[str] | None:
    """The whole commit ids of commit's parents, first to last ([] for a root commit), or None when git cannot tell."""
    rc, out, _ = git(["rev-list", "--parents", "-n", "1", commit], repo)
    named = out.split()
    return named[1:] if rc == 0 and named and all(map(REVISION_ID_RE.fullmatch, named)) else None


def revision_exec(
    cmd: list[str], cwd: Path, timeout: float, limit: int = 8 * 1024 * 1024, env: Mapping[str, str] | None = None
) -> tuple[int, bytes, bytes] | StepFailed:
    """Run cmd without a shell, without stdin and in its own session, with both pipes and the lifetime bounded:
    (returncode, stdout, stderr), or the step failure - the tool could not start, it ran past timeout seconds, or its
    output passed limit bytes. The whole process group is killed on every exit. env replaces the environment (None:
    the server's; git_exec passes limn.platform.git's, and the sandboxed comparison build an empty one)."""
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=env,
        )
    except OSError:
        return StepFailed("tool_start")
    assert proc.stdout is not None and proc.stderr is not None  # stdout/stderr=PIPE
    buffers = {proc.stdout: bytearray(), proc.stderr: bytearray()}
    by_fd = {pipe.fileno(): buffer for pipe, buffer in buffers.items()}
    size, deadline = 0, time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as sel:
            for pipe in buffers:
                sel.register(pipe, selectors.EVENT_READ)
            while sel.get_map():
                left = deadline - time.monotonic()
                if left <= 0:
                    return StepFailed("timeout")
                for key, _ in sel.select(min(left, 1)):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        continue
                    size += len(chunk)
                    if size > limit:
                        return StepFailed("size")
                    by_fd[key.fd].extend(chunk)
            try:
                rc = proc.wait(timeout=max(0.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                return StepFailed("timeout")
        return rc, bytes(buffers[proc.stdout]), bytes(buffers[proc.stderr])
    finally:
        # Also remove descendants left behind by a command that has already exited. An empty group is ESRCH; on macOS a
        # group whose members have all exited but are not yet reaped (a zombie leader on the early exits, an orphan
        # the system has not reaped yet) is EPERM. Either way nothing is left to kill, and the command's own answer
        # stands (EPERM raised here used to override it and turn a finished git read into a 500).
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        for pipe in buffers:
            pipe.close()


def git_exec(args: Sequence[str], cwd: Path, timeout: float, limit: int) -> tuple[int, bytes, bytes] | StepFailed:
    """`git <args>` through revision_exec's bounded pipes, in limn.platform.git's environment (GIT_TERMINAL_PROMPT=0, the
    server's GIT_* variables dropped): (returncode, stdout, stderr) or the step failure; a failure too when a link took
    cwd's place in a manuscript that is to stay where it is (led_elsewhere)."""
    ran = revision_exec(git_command(args), cwd, timeout, limit, env=git_env())
    return StepFailed("tool_start") if led_elsewhere(cwd) else ran
