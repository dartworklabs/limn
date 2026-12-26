"""A server told to stop in the middle of a pin write ends that write first, with the notice that tells people of it.

Run: uv run pytest -q src/limn/runtime/tests/test_stop_during_write.py
"""

import http.client
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3]

# `limn serve` whose notices take a second to write, which says when one is on its way. LIMN_TEST_BUSY keeps a
# document's writer at work, as a build does, so that the run cannot let its state folder go.
SLOW_NOTICES = """
import os, sys, threading, time
from limn import server
from limn.collaboration.notices import Notices

write = Notices.emit_events

def slowly(self, notices):
    print("writing", flush=True)
    time.sleep(1)
    write(self, notices)

Notices.emit_events = slowly
if os.environ.get("LIMN_TEST_BUSY"):
    begin = server.start

    def busy(args):
        started = begin(args)
        started.runtime.write_fences.insert(0, taken := threading.Lock())
        taken.acquire()
        stop = started.runtime.stop
        object.__setattr__(started.runtime, "stop", lambda: stop(0.1))
        return started

    server.start = busy
sys.argv = ["limn serve", *sys.argv[1:]]
server.main()
"""


@pytest.mark.parametrize(
    ("name", "busy", "status"),
    [("SIGTERM", "", -signal.SIGTERM), ("SIGHUP", "", -signal.SIGHUP), ("SIGINT", "1", None)],
)
def test_a_stop_during_a_write_keeps_its_notice(tmp_path, name, busy, status):
    """The pin is gone from pins.jsonl, so the notice that it was deleted is in events.jsonl once the process has ended,
    and the process ends as the signal ends it; also when a document's writer keeps the run's other locks."""
    state = tmp_path / "state"
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "a.md").write_text("A line\n", encoding="utf-8")
    state.mkdir()
    record = {"id": 1, "file": str(tmp_path / "paper" / "a.md"), "lo": 1, "hi": 1, "note": "kept", "doc": "body"}
    record["author"] = {"login": "alice@example.com", "name": "Alice"}
    (state / "pins.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    kept = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    with subprocess.Popen(
        [sys.executable, "-u", "-c", SLOW_NOTICES, "--manuscript", str(tmp_path / "paper")]
        + ["--doc", "body=Body:a.md", "--state-dir", str(state), "--auth", "local"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=kept | {"HOME": str(tmp_path), "PYTHONPATH": str(SRC), "LIMN_TEST_BUSY": busy},
    ) as run:
        assert run.stdout is not None
        try:
            address = next(line.split()[1] for line in run.stdout if line.startswith("address"))
            line = http.client.HTTPConnection(address.split("/")[2], timeout=20)
            line.request("POST", "/api/pins/1/drop", "{}", {"Content-Type": "application/json"})
            assert any(said == "writing\n" for said in run.stdout)
            asked = time.monotonic()
            run.send_signal(getattr(signal, name))
            run.communicate(timeout=20)
            took = time.monotonic() - asked
        finally:
            run.kill()
            line.close()
    assert (state / "pins.jsonl").read_text(encoding="utf-8") == ""
    rows = [json.loads(row) for row in (state / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["type"] for row in rows] == ["dropped"]
    assert took < 5
    if status is not None:
        assert run.returncode == status
