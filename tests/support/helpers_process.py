"""Process fixtures: whether a process a test killed has ended.

A killed process whose parent has not reaped it yet is a zombie: os.kill(pid, 0) still succeeds for it. In a container
whose PID 1 does not reap orphans promptly, a killed group's descendants stay zombies, so a check built on os.kill alone
would measure reaping rather than whether the kill worked. A zombie runs nothing and writes nothing, so it counts here
as ended.
"""

import os
import subprocess
import time
from pathlib import Path


def zombie(pid: int) -> bool:
    """Whether pid is a zombie: from /proc/<pid>/stat where there is one (Linux), else from ps (macOS). False when the
    process is not there or its state cannot be read."""
    try:
        stat = Path("/proc/%d/stat" % pid).read_text()
    except OSError:
        try:
            state = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=5, check=False
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return False
        return state.startswith("Z")
    fields = stat.rpartition(")")[2].split()  # the command name in parentheses may hold spaces
    return bool(fields) and fields[0] == "Z"


def process_gone(pid: int, within: float = 3.0) -> bool:
    """Whether process pid has ended - it is not there, or it is a zombie - within `within` seconds."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if zombie(pid):
            return True
        time.sleep(0.05)
    return False
