"""Start a release in a folder of its own before it takes the place of the installed one.

A release that installs and then does not start, or starts and answers wrongly, would otherwise be found out by the
running servers, one after the other. The trial needs no manuscript, setting or home folder of the account, and gives
the release none of them: a new server writes to the agent skills in its home folder and reports to systemd.
"""

import contextlib
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from .update_artifacts_parse import metadata_object

# The statuses of main besides 0. Not 1, which Python itself ends with when something in here goes wrong.
FAULTY = 3  # the release does not serve
UNTRIED = 4  # nothing is known of the release, because it could not be set up apart
_SECONDS = 60  # how long a server with an empty manuscript may take to answer, on a machine that is busy
_MAX_ANSWER = 65536
_SOURCE = "\\documentclass{article}\n\\begin{document}\nA trial.\n\\end{document}\n"


def _environment(home: Path) -> dict[str, str]:
    """This process's environment without what names a folder, a setting or a service of the account."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("LIMN_", "XDG_", "NOTIFY_", "GIT_", "PYTHON"))}
    return {**kept, "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}


def _free_port() -> int:
    """A loopback port nothing listens on now."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address: Callable[[], object] = sock.getsockname
        match address():
            case (str(), int() as port):
                return port
            case object():
                raise OSError("no free loopback port")


def _answer_fault(port: int, version: str) -> str | None:
    """What is wrong with the server's answer about its version; None when it is the right one."""
    asked = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        asked.request("GET", "/api/version")
        answer = asked.getresponse()
        body = answer.read(_MAX_ANSWER)
    except (OSError, HTTPException):
        return "its server does not answer"
    finally:
        asked.close()
    if answer.status != 200:
        return f"its server answers HTTP {answer.status}"
    try:  # older releases, which a way back tries, give more than the name and the version
        right = metadata_object(body).get("version") == version
    except RuntimeError:
        right = False
    return None if right else "its server answers as another version"


def _end(server: subprocess.Popen[bytes]) -> None:
    """End the trial's server and everything it started."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(server.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        server.wait(3)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(server.pid, signal.SIGKILL)
    server.wait()


def _serve_fault(command: Path, version: str, folder: Path, seconds: float) -> str | None:
    """Start the server once on an empty manuscript: why it does not serve, or None as soon as it answers rightly."""
    port, said = _free_port(), folder / "said"
    manuscript = folder / "manuscript"
    manuscript.mkdir(exist_ok=True)
    (manuscript / "main.tex").write_text(_SOURCE, encoding="utf-8")
    words = ["serve", "--manuscript", manuscript, "--state-dir", folder / "state", "--port", str(port), "--no-build"]
    with said.open("wb") as log:
        server = subprocess.Popen(
            [command, *words],
            cwd=folder,
            env=_environment(folder),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    try:
        deadline = time.monotonic() + seconds
        fault = _answer_fault(port, version)
        while fault is not None and time.monotonic() < deadline:
            if server.poll() is not None:
                lines = said.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                last = "".join(c for c in lines[-1][:300] if c.isprintable()) if lines else "it says nothing"
                return f"its server ends at once: {last}"
            time.sleep(0.1)
            fault = _answer_fault(port, version)
        return fault
    finally:
        _end(server)


def release_fault(command: Path, within: Path, *, seconds: float = _SECONDS) -> str | None:
    """Why the release with this `limn` command cannot replace the installed one, or None when its server started and
    answered. Its files go to a new folder in `within`; OSError when there is no room for them."""
    with tempfile.TemporaryDirectory(dir=within, prefix="run-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        try:
            asked = subprocess.run(
                [command, "version"],
                cwd=folder,
                env=_environment(folder),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=seconds,
                check=True,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return "its limn command does not run"
        version = asked.stdout.strip().removeprefix("limn ")
        fault = _serve_fault(command, version, folder, seconds)
        if fault is not None and "ends at once" in fault:  # another program may have taken the port in between
            fault = _serve_fault(command, version, folder, seconds)
        return fault


def _leave(number: int, _frame: object) -> None:
    """End as the signal would have, but through the ends of the blocks that stop the server and remove its files."""
    raise SystemExit(128 + number)


@contextlib.contextmanager
def _ended_in_order() -> Generator[None, None, None]:
    """A closed terminal (SIGHUP) or a SIGTERM ends the block as an exception does, not the process on the spot."""
    before = [(number, signal.signal(number, _leave)) for number in (signal.SIGHUP, signal.SIGTERM)]
    try:
        yield
    finally:
        for number, handler in before:
            signal.signal(number, handler)


def main(argv: list[str]) -> int:
    """`limn update` calls this with its uv and the source it is about to install: 0 when the release serves, FAULTY
    when it does not, with the reason on stderr, and UNTRIED when it could not be installed apart. uv's tool folder, where the
    running installation is, is not touched. What uv builds for this is in its cache for the installation itself."""
    uv, source = argv
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "limn"
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with (
            _ended_in_order(),
            tempfile.TemporaryDirectory(dir=cache, prefix="trial-", ignore_cleanup_errors=True) as tmp,
        ):
            place = Path(tmp) / "env"
            for words in (
                ["venv", "--no-project", place],
                ["pip", "install", "--python", place / "bin/python", source],
            ):
                subprocess.run([uv, *words], stdin=subprocess.DEVNULL, capture_output=True, check=True)
            if not (place / "bin/limn").exists():
                return UNTRIED
            fault = release_fault(place / "bin/limn", Path(tmp))
    except (OSError, ValueError, subprocess.SubprocessError):
        return UNTRIED
    if fault is None:
        return 0
    print(f"limn: the new version does not work here: {fault}", file=sys.stderr)
    return FAULTY
