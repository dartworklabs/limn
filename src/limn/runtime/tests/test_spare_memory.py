"""A server gives back the memory that its readers needed for a moment.

Run: uv run pytest -q src/limn/runtime/tests/test_spare_memory.py
"""

import http.client
import os
import platform
import subprocess
import sys
import threading
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3]
READERS = 24


def resident_mb(pid):
    """The memory of process pid that is in use by the system's count."""
    lines = Path("/proc/%d/status" % pid).read_text(encoding="ascii").splitlines()
    return next(int(line.split()[1]) for line in lines if line.startswith("VmRSS")) // 1024


def read_together(host, count):
    """count people open the page and its script at one moment, three times, each on a connection that stays open until all have it."""
    gate, sizes = threading.Barrier(count), []

    def read():
        """One of them."""
        line = http.client.HTTPConnection(host, timeout=30)
        try:
            for path in ("/", "/viewer.js") * 3:
                gate.wait(30)
                line.request("GET", path)
                sizes.append(len(line.getresponse().read()))
            gate.wait(30)
        finally:
            line.close()

    readers = [threading.Thread(target=read) for _ in range(count)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join()
    assert len(sizes) == 6 * count
    assert min(sizes) > 100_000


@pytest.mark.skipif(platform.libc_ver()[0] != "glibc", reason="only glibc keeps the memory and has the setting")
def test_a_crowd_of_readers_leaves_no_memory_behind(tmp_path):
    """After two dozen people were served at one moment the server holds about what it held after the first of them, not
    megabytes more for each: it runs for months, and every crowd larger than the last one would add to it."""
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "a.md").write_text("One line\n", encoding="utf-8")
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("LIMN_", "XDG_", "MALLOC_"))}
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "limn", "serve", "--manuscript", str(tmp_path / "paper")]
        + ["--doc", "body=Body:a.md", "--state-dir", str(tmp_path / "state"), "--auth", "local"],
        stdout=subprocess.PIPE,
        text=True,
        env=kept | {"HOME": str(tmp_path), "PYTHONPATH": str(SRC)},
    ) as run:
        assert run.stdout is not None
        try:
            host = next(line.split()[1] for line in run.stdout if line.startswith("address")).split("/")[2]
            read_together(host, 1)
            before = resident_mb(run.pid)
            read_together(host, READERS)
            assert resident_mb(run.pid) - before < READERS // 3
        finally:
            run.kill()
