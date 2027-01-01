"""A server told to stop in the middle of a pin write ends that write first, with the notice that tells people of it and
the answer that tells who asked for it.

Run: uv run pytest -q src/limn/runtime/tests/test_stop_during_write.py
"""

import http.client
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

import pytest

SRC = Path(__file__).resolve().parents[3]

# `limn serve` whose notices take a second to write, which says when one is on its way. LIMN_TEST_BUSY keeps a
# document's writer at work, as a build does, so that the run cannot let its state folder go. LIMN_TEST_SLOW_ANSWER has the
# answer wait once the write has ended.
SLOW_NOTICES = """
import os, sys, threading, time
from limn import server
from limn.collaboration.notices import Notices
from limn.web.handler import Handler

write = Notices.emit_events

def slowly(self, notices):
    print("writing", flush=True)
    time.sleep(1)
    write(self, notices)

Notices.emit_events = slowly
if os.environ.get("LIMN_TEST_SLOW_ANSWER"):
    answer = Handler._json

    def later(self, *said):
        time.sleep(0.5)
        answer(self, *said)

    Handler._json = later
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


class Stopped(NamedTuple):
    """What a run told to stop in the middle of a deletion left: the state folder, the answer's status and body (None when
    the connection ended without a whole one), the seconds it took to end and its exit status. heard tells a failed check why
    there is no answer: how the connection ended and what the server printed meanwhile."""

    state: Path
    answer: tuple[int, object] | None
    took: float
    status: int
    heard: str


def stopped_while_deleting(tmp_path: Path, name: str, **settings: str) -> Stopped:
    """Serve one Markdown document with one pin, ask for its deletion and send the signal while its notice is written."""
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
        env=kept | {"HOME": str(tmp_path), "PYTHONPATH": str(SRC)} | settings,
    ) as run:
        assert run.stdout is not None
        try:
            address = next(line.split()[1] for line in run.stdout if line.startswith("address"))
            line = http.client.HTTPConnection(address.split("/")[2], timeout=20)
            line.request("POST", "/api/pins/1/drop", "{}", {"Content-Type": "application/json"})
            assert any(said == "writing\n" for said in run.stdout)
            asked = time.monotonic()
            run.send_signal(getattr(signal, name))
            printed, _ = run.communicate(timeout=20)
            took = time.monotonic() - asked
            answer, ended = None, "answered"
            try:
                got = line.getresponse()
                answer = got.status, json.loads(got.read())
            except (http.client.HTTPException, OSError) as error:
                ended = repr(error)
        finally:
            run.kill()
            line.close()
    return Stopped(state, answer, took, run.returncode, "%s; the server printed: %s" % (ended, printed))


@pytest.mark.parametrize(
    ("name", "busy", "status"),
    [("SIGTERM", "", -signal.SIGTERM), ("SIGHUP", "", -signal.SIGHUP), ("SIGINT", "1", None)],
)
def test_a_stop_during_a_write_keeps_its_notice(tmp_path, name, busy, status):
    """The pin is gone from pins.jsonl, so the notice that it was deleted is in events.jsonl once the process has ended,
    and the process ends as the signal ends it; also when a document's writer keeps the run's other locks."""
    left = stopped_while_deleting(tmp_path, name, LIMN_TEST_BUSY=busy)
    assert (left.state / "pins.jsonl").read_text(encoding="utf-8") == ""
    rows = [json.loads(row) for row in (left.state / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["type"] for row in rows] == ["dropped"]
    assert left.took < 5
    if status is not None:
        assert left.status == status


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_a_stop_during_a_write_sends_its_answer(tmp_path, name):
    """Who asked for the write is told that it was made before the process ends: an agent that hears nothing asks again, and a
    reply has no key by which the server knows it. A deletion's answer, held back half a second here, comes whole."""
    left = stopped_while_deleting(tmp_path, name, LIMN_TEST_SLOW_ANSWER="1")
    assert (left.state / "pins.jsonl").read_text(encoding="utf-8") == ""
    assert left.answer is not None, left.heard
    assert left.answer[0] == 200
    assert left.took < 5
