"""limn.platform.process - ending a process group that ran out of time (docs/handbook/build-sync.md §git 프로세스).

Run: uv run pytest -q src/limn/platform/tests/test_process.py
"""

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from limn.platform.process import end_group


def gone(pid: int, within: float = 3.0) -> bool:
    """Whether process pid has ended (or is a zombie being reaped) within `within` seconds."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def stop(pid: int) -> None:
    """Kill pid if it is still there (test cleanup)."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


class EndGroup(unittest.TestCase):
    """end_group kills the whole group and never waits long for pipes a process outside it holds."""

    def started(self, script: str, folder: str) -> subprocess.Popen[str]:
        """A Python child running script in a new session, its output piped, with PIDFILE set to folder/pid."""
        code = "PIDFILE = %r\n%s" % (str(Path(folder) / "pid"), script)
        return subprocess.Popen(
            [sys.executable, "-c", code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )

    def test_the_children_of_the_process_end_with_it(self):
        """A child the process started in its group ends too."""
        with tempfile.TemporaryDirectory() as folder:
            p = self.started(
                "import subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stdout=subprocess.DEVNULL)\n"
                "open(PIDFILE, 'w').write(str(c.pid)); time.sleep(30)\n",
                folder,
            )
            while not (Path(folder) / "pid").exists():
                time.sleep(0.02)
            child = int((Path(folder) / "pid").read_text())
            self.addCleanup(stop, child)
            end_group(p, 5.0)
            self.assertIsNotNone(p.returncode)
            self.assertTrue(gone(child), "the child outlived its group")

    def test_a_pipe_held_outside_the_group_is_waited_for_a_bounded_time(self):
        """A grandchild in its own session keeps the output pipe open: end_group stops reading after drain_s."""
        with tempfile.TemporaryDirectory() as folder:
            p = self.started(
                "import subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)\n"
                "open(PIDFILE, 'w').write(str(c.pid)); print('started', flush=True); time.sleep(30)\n",
                folder,
            )
            while not (Path(folder) / "pid").exists():
                time.sleep(0.02)
            self.addCleanup(stop, int((Path(folder) / "pid").read_text()))
            t0 = time.monotonic()
            end_group(p, 0.5)
            self.assertLess(time.monotonic() - t0, 5.0)
            self.assertIsNotNone(p.returncode)
