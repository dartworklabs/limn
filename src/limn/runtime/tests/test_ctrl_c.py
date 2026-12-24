"""Ctrl+C ends `limn serve` the way its own output tells a person to end it.

Run: uv run pytest -q src/limn/runtime/tests/test_ctrl_c.py
"""

import os
import signal
import subprocess
import sys
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]


def test_ctrl_c_ends_the_server_without_a_traceback(tmp_path):
    """The server answers, is interrupted, and ends with the status of an interrupted command and nothing on stderr that
    reads like a failure."""
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "a.md").write_text("A line\n", encoding="utf-8")
    kept = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "limn", "serve", "--manuscript", str(tmp_path / "paper")]
        + ["--doc", "body=Body:a.md", "--state-dir", str(tmp_path / "state"), "--auth", "local"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=kept | {"HOME": str(tmp_path), "PYTHONPATH": str(SRC)},
    ) as run:
        assert run.stdout is not None
        try:
            address = next(line.split()[1] for line in run.stdout if line.startswith("address"))
            urllib.request.urlopen(address + "api/meta?light=1", timeout=20).close()
            run.send_signal(signal.SIGINT)
            rest = run.communicate(timeout=20)[0]
        finally:
            run.kill()
    assert "Traceback" not in rest
    assert "KeyboardInterrupt" not in rest
    assert run.returncode == 130
