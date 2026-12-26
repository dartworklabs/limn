"""A server goes on when what it writes its log to is gone: the reader of its pipe ended, or the disk of its log is full.

Run: uv run pytest -q src/limn/runtime/tests/test_output_gone.py
"""

import http.client
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]


def ask(host, method, path, body=None):
    """(status, parsed answer) of one request on a connection of its own."""
    line = http.client.HTTPConnection(host, timeout=20)
    try:
        data = None if body is None else json.dumps(body)
        line.request(method, path, data, {} if body is None else {"Content-Type": "application/json"})
        answer = line.getresponse()
        return answer.status, json.loads(answer.read())
    finally:
        line.close()


def test_a_server_whose_log_is_gone_answers_and_follows_edits(tmp_path):
    """The program that read the server's output has ended. A purge, which is logged, is answered all the same; and an
    upkeep pass that has something to warn about is not the last one: once its trouble is over, the pin follows the lines
    that are put above it."""
    paper, state = tmp_path / "paper" / "a.md", tmp_path / "state"
    paper.parent.mkdir()
    paper.write_text("The first line\n\nThe line of the pin\n", encoding="utf-8")
    kept = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "limn", "serve", "--manuscript", str(paper.parent)]
        + ["--doc", "body=Body:a.md", "--state-dir", str(state), "--auth", "local"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=kept | {"HOME": str(tmp_path), "PYTHONPATH": str(SRC)},
    ) as run:
        assert run.stdout is not None
        try:
            host = next(line.split()[1] for line in run.stdout if line.startswith("address")).split("/")[2]
            assert ask(host, "GET", "/api/meta?light=1")[0] == 200
            run.stdout.close()
            note = {"doc": "body", "file": str(paper), "lo": 3, "hi": 3, "note": "please check"}
            pins = [ask(host, "POST", "/api/pin", note)[1]["id"] for _ in range(2)]
            assert ask(host, "POST", "/api/pins/%d/drop" % pins[1], {})[0] == 200
            assert ask(host, "POST", "/api/pins/%d/purge" % pins[1], {}) == (200, {"ok": True, "purged": pins[1]})

            (state / "pins.md").unlink()
            (state / "pins.md" / "in the way").mkdir(parents=True)
            paper.write_text("New\n\n" + paper.read_text(encoding="utf-8"), encoding="utf-8")
            time.sleep(4)  # longer than the pause between two checks: a pass meets the folder and warns
            shutil.rmtree(state / "pins.md")
            paper.write_text("Newer\n\n" + paper.read_text(encoding="utf-8"), encoding="utf-8")
            until = time.monotonic() + 20
            while (at := ask(host, "GET", "/api/pins")[1][0]["lo"]) != 7 and time.monotonic() < until:
                time.sleep(0.2)
            assert at == 7
        finally:
            run.kill()
