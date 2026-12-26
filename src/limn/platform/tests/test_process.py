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

from limn.platform.process import end_group, ends_with_limn, signals_later

from helpers_process import process_gone


def stop(pid: int) -> None:
    """Kill pid if it is still there (test cleanup)."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


def kill_group(process: subprocess.Popen[str]) -> None:
    """Kill the group process leads and reap it, if it is still there (test cleanup)."""
    with contextlib.suppress(OSError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        process.wait(5)


def written_pid(process: subprocess.Popen[str] | subprocess.Popen[bytes], folder: str, within: float = 10.0) -> int:
    """The pid the child wrote to folder/pid, once the file holds a whole line. Fails the test when the child exits
    first or nothing whole is written within `within` seconds, rather than waiting forever."""
    path = Path(folder) / "pid"
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError("the child exited (%s) before writing its pid" % process.returncode)
        with contextlib.suppress(OSError, ValueError):
            text = path.read_text()
            if text.endswith("\n"):
                return int(text)
        time.sleep(0.02)
    raise AssertionError("the child wrote no pid within %ss" % within)


class KilledLimn(unittest.TestCase):
    """What runs under ends_with_limn does not outlive a Limn that had no time to end it (SIGKILL, out of memory)."""

    CODE = (
        "import subprocess, sys, time; from limn.platform.process import ends_with_limn\n"
        "start = lambda *command: subprocess.Popen(command, text=True, start_new_session=True)\n"
        "with ends_with_limn(lambda: start('true')) as short: short.wait()\n"
        "with ends_with_limn(lambda: start('sh', '-c', 'sleep 60 & echo $! > \"$0\"; wait', sys.argv[1])): time.sleep(60)"
    )

    def test_a_sigkill_of_limn_ends_what_a_running_tool_started(self):
        """The sleep below the shell stands for the pdflatex below latexmk: with nobody left to count its time it would
        run on, beside the build of the next Limn and in the same folder."""
        with tempfile.TemporaryDirectory() as folder:
            limn = subprocess.Popen([sys.executable, "-c", self.CODE, str(Path(folder) / "pid")])
            self.addCleanup(limn.wait)
            self.addCleanup(limn.kill)
            tool = written_pid(limn, folder)
            self.addCleanup(stop, tool)
            limn.kill()
            self.assertTrue(process_gone(tool), "the tool goes on without Limn")

    def test_a_tool_that_ended_leaves_nothing_running(self):
        """Neither the group nor what watches over it is there when the body has ended, and an end that Limn saw is not
        taken for Limn's own: another process of the group is left alone, as before."""
        with tempfile.TemporaryDirectory() as folder:
            script = 'sleep 60 > /dev/null 2>&1 & echo $! > "$0/pid"'
            with ends_with_limn(
                lambda: subprocess.Popen(["sh", "-c", script, folder], text=True, start_new_session=True)
            ) as tool:
                tool.wait()
            left = int((Path(folder) / "pid").read_text())
            self.addCleanup(stop, left)
            self.assertFalse(process_gone(left, 0.2), "a process of an ended tool was killed")
            children = subprocess.run(
                ["ps", "-A", "-o", "ppid=,args="], capture_output=True, text=True, check=True
            ).stdout.splitlines()
            mine = [row for row in children if row.split()[0] == str(os.getpid()) and " -A -o " not in row]
            self.assertEqual([row for row in mine if "kill" in row], [])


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

    def test_a_killed_child_not_yet_reaped_counts_as_gone(self):
        """A killed child its parent has not reaped is a zombie, which os.kill(pid, 0) still finds: the check the
        timeout tests use counts it as gone, so they measure the kill, not how soon something reaps it."""
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            os.kill(child.pid, signal.SIGKILL)
            self.assertTrue(process_gone(child.pid), "a zombie was taken for a running process")
            os.kill(child.pid, 0)  # still there, unreaped: the case the check is for
        finally:
            child.wait(5)

    def test_the_children_of_the_process_end_with_it(self):
        """A child the process started in its group ends too."""
        with tempfile.TemporaryDirectory() as folder:
            p = self.started(
                "import subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stdout=subprocess.DEVNULL)\n"
                "open(PIDFILE, 'w').write(str(c.pid) + '\\n'); time.sleep(30)\n",
                folder,
            )
            self.addCleanup(kill_group, p)
            child = written_pid(p, folder)
            self.addCleanup(stop, child)
            end_group(p, 5.0)
            self.assertIsNotNone(p.returncode)
            self.assertTrue(process_gone(child), "the child outlived its group")

    def test_a_pipe_held_outside_the_group_is_waited_for_a_bounded_time(self):
        """A grandchild in its own session keeps the output pipe open: end_group stops reading after drain_s."""
        with tempfile.TemporaryDirectory() as folder:
            p = self.started(
                "import subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)\n"
                "open(PIDFILE, 'w').write(str(c.pid) + '\\n'); print('started', flush=True); time.sleep(30)\n",
                folder,
            )
            self.addCleanup(kill_group, p)
            self.addCleanup(stop, written_pid(p, folder))
            t0 = time.monotonic()
            end_group(p, 0.5)
            self.assertLess(time.monotonic() - t0, 5.0)
            self.assertIsNotNone(p.returncode)

    def test_output_cut_inside_a_character_does_not_hide_the_ending(self):
        """The kill cuts a UTF-8 character in two on a text-mode pipe: decoding what is left fails, and end_group
        returns empty output instead of raising, so the caller's timeout is what it reports."""
        with tempfile.TemporaryDirectory() as folder:
            code = (
                "import os, sys, time\n"
                "PIDFILE = %r\n"
                "sys.stdout.buffer.write('\\uac00'.encode()[:2]); sys.stdout.flush()\n"
                "open(PIDFILE, 'w').write(str(os.getpid()) + '\\n'); time.sleep(30)\n" % str(Path(folder) / "pid")
            )
            p = subprocess.Popen(
                [sys.executable, "-c", code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                start_new_session=True,
            )
            self.addCleanup(kill_group, p)
            written_pid(p, folder)
            self.assertEqual(end_group(p, 5.0), ("", ""))
            self.assertIsNotNone(p.returncode)

    def test_the_output_of_a_process_not_in_text_mode_is_text_too(self):
        """A process whose pipes give bytes ends the same way, and what it wrote is returned as text."""
        with tempfile.TemporaryDirectory() as folder:
            code = (
                "import os, sys, time\n"
                "sys.stdout.buffer.write(b'a\\xffb'); sys.stdout.flush()\n"
                "open(%r, 'w').write(str(os.getpid()) + '\\n'); time.sleep(30)\n" % str(Path(folder) / "pid")
            )
            p = subprocess.Popen(
                [sys.executable, "-c", code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            self.addCleanup(end_group, p)
            written_pid(p, folder)
            self.assertEqual(end_group(p, 5.0), ("a\ufffdb", ""))


class SignalsLaterTests(unittest.TestCase):
    """signals_later: a signal of the main thread waits for the body, up to a patience where one is given."""

    def answered(self, times: int, patience: float | None, takes: float = 0) -> list[str]:
        """What happens in which order when SIGTERM comes so many times while the body runs, which then takes a while."""
        said: list[str] = []
        before = signal.signal(signal.SIGTERM, lambda *_: said.append("answered"))
        self.addCleanup(signal.signal, signal.SIGTERM, before)
        with signals_later(patience):
            for _ in range(times):
                signal.raise_signal(signal.SIGTERM)
            time.sleep(takes)
            said.append("done")
        return said

    def test_a_signal_is_answered_once_the_body_has_ended(self):
        """The body gets to its end first, and the signal is not lost."""
        self.assertEqual(self.answered(1, patience=30), ["done", "answered"])

    def test_a_signal_that_comes_again_is_answered_at_once_where_the_patience_has_an_end(self):
        """Who asks twice does not wait for a long body, and is answered once."""
        self.assertEqual(self.answered(2, patience=30), ["answered", "done"])
        self.assertEqual(self.answered(2, patience=None), ["done", "answered", "answered"])

    def test_a_body_that_does_not_end_holds_a_signal_no_longer_than_the_patience(self):
        """One request is enough: it is answered once, and no alarm is left that would end the process later."""
        self.assertEqual(self.answered(1, patience=0.05, takes=0.3), ["answered", "done"])
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        self.assertEqual(signal.getsignal(signal.SIGALRM), signal.SIG_DFL)

    def test_no_alarm_is_left_once_the_body_ended_in_time(self):
        """The alarm that watches the patience goes with the body, also after a second signal."""
        for times in (1, 2):
            self.answered(times, patience=30)
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
            self.assertEqual(signal.getsignal(signal.SIGALRM), signal.SIG_DFL)
