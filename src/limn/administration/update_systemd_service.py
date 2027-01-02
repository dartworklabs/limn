"""Ask this account's systemd manager, again when it dropped the connection and not when it refused."""

import os
import subprocess
import sys
import time
from collections.abc import Callable

# The pauses before the second, third and fourth attempt of one call; the failure of the fourth is final. A manager that
# is short of processor time for a few seconds is outwaited; a machine whose systemd is down is reported within a minute
# of pauses.
RETRY_SECONDS = (2, 10, 30)

# What the C library says of a connection to the manager that broke, was not taken or was not answered. Everything else
# a call fails with (Access denied, Unit not found, a job that failed, no user session) is an answer, the same next time.
_DROPPED = (
    "Broken pipe",
    "Connection refused",
    "Connection reset by peer",
    "Connection timed out",
    "Resource temporarily unavailable",
    "Transport endpoint is not connected",
)


def dropped_connection(stderr: bytes) -> str:
    """The cause, one of _DROPPED, when a failed systemctl says in its own words that the connection to the manager was
    lost; "" when it says anything else. Its words are "Failed to <do something>: <cause>", but for a reload, which is
    "Reload daemon failed: <cause>" since systemd 255."""
    for line in stderr.decode("utf-8", "replace").splitlines():
        said, _, cause = line.strip().rpartition(": ")
        if (said.startswith("Failed to ") or said == "Reload daemon failed") and cause in _DROPPED:
            return cause
    return ""


def systemctl(
    *args: str, timeout: int = 15, tell: bool = False, once: bool = False, landed: Callable[[], bool] | None = None
) -> str:
    """The output of `systemctl --user <args>`, run by this user's manager only. RuntimeError when it fails, naming the
    verb and never quoting the output: a unit's text stays out of the updater's journal. tell passes systemctl's error
    text on to this process's own, for a call that names no unit.

    A call whose connection was dropped is made again after each of RETRY_SECONDS, and so is one that took longer than
    timeout. landed is given for a call that must not be made twice, a restart: the manager may have taken it and only
    the answer was lost. It is asked before every further attempt, and True ends the call as done. Such a call is not
    made again after a timeout, which says the restart itself is slow.

    once is for a caller that somebody waits for: the first failure is final."""
    verb = args[0]
    cause = ""
    pauses = (0,) if once else (0, *RETRY_SECONDS)
    for attempt, pause in enumerate(pauses):
        time.sleep(pause)
        if attempt and landed is not None and landed():
            return ""
        try:
            done = subprocess.run(
                ["systemctl", "--user", *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
                env={**os.environ, "LC_ALL": "C"},  # _DROPPED is the untranslated text
            )
            output = done.stdout.decode("utf-8")
        except subprocess.TimeoutExpired:
            if landed is not None:
                raise RuntimeError(f"systemctl --user {verb} failed (no answer in {timeout} s)") from None
            cause = f"no answer in {timeout} s"
            continue
        except (OSError, subprocess.SubprocessError, UnicodeError):
            raise RuntimeError(f"systemctl --user {verb} failed") from None
        if done.returncode == 0:
            return output
        if tell:
            print(done.stderr.decode("utf-8", "replace").strip(), file=sys.stderr)
        cause = dropped_connection(done.stderr)
        if not cause:
            raise RuntimeError(f"systemctl --user {verb} failed")
    raise RuntimeError(f"systemctl --user {verb} failed{'' if once else f' {len(pauses)} times'} ({cause})")


def reload_units() -> None:
    """Have the manager read this account's unit files again."""
    systemctl("daemon-reload", timeout=30, tell=True)
