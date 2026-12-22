"""`limn demo`, run as a person runs it: a real server process, its HTTP API, and the signals that end it."""

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"


def environment(tmp_path: Path) -> dict[str, str]:
    """An empty home, an own temporary folder and a PATH without TeX, Poppler or git."""
    for name in ("home", "tmp", "bin"):
        (tmp_path / name).mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    env.update(PYTHONPATH=str(SRC), HOME=str(tmp_path / "home"), TMPDIR=str(tmp_path / "tmp"))
    env.update(PATH=str(tmp_path / "bin"), USER="alice", PYTHONUNBUFFERED="1")
    return env


@contextmanager
def demo(tmp_path: Path, *options: str, **inherited: str) -> Iterator[tuple[subprocess.Popen[str], str, list[str]]]:
    """A running `limn demo` -> (process, base address, lines printed so far); killed if the test leaves it running."""
    process = subprocess.Popen(
        [sys.executable, "-m", "limn", "demo", *options],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=environment(tmp_path) | inherited,
    )
    lines: list[str] = []
    silent = threading.Timer(60, process.kill)  # a demo that never says where to look must not hang the test
    silent.start()
    try:
        assert process.stdout is not None
        for line in process.stdout:
            lines.append(line)
            if found := re.match(r"Open (http://127\.0\.0\.1:\d+)/ ", line):
                silent.cancel()
                yield process, found[1], lines
                break
        else:
            pytest.fail("the demo ended early: " + "".join(lines))
    finally:
        silent.cancel()
        if process.poll() is None:
            process.kill()
        process.wait(10)
        if process.stdout is not None:
            process.stdout.close()


def read(base: str, path: str) -> object:
    """The decoded JSON answer to a GET, sent without a token as the local owner's browser would."""
    with urllib.request.urlopen(base + path, timeout=10) as answer:
        return json.loads(answer.read())


def state_of(pin: object) -> str:
    """open, review or done: the state GET /api/pins/{id} gives a pin."""
    assert isinstance(pin, dict)
    record = pin.get("pin", pin)
    return record["state"]


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_demo_shows_one_pin_in_each_state_and_deletes_everything_when_stopped(tmp_path, name):
    """No TeX, Poppler or manuscript; an open, an awaiting-review and a done pin; nothing left after it ends."""
    with demo(tmp_path) as (process, base, lines):
        assert [state_of(read(base, f"/api/pins/{number}")) for number in (1, 2, 3)] == ["open", "review", "done"]
        assert len(list((tmp_path / "tmp").iterdir())) == 1
        assert "tokens 0" in "".join(lines)
        process.send_signal(getattr(signal, name))
        rest, _ = process.communicate(timeout=20)
    assert process.returncode == 0
    assert "Traceback" not in rest
    assert "deleted" in rest
    assert list((tmp_path / "tmp").iterdir()) == []
    assert list((tmp_path / "home").iterdir()) == []


def test_demo_listens_on_the_loopback_address_only_and_leaves_no_valid_token(tmp_path):
    """The security defaults of `limn serve` stay, and the agent token that made the review pin is revoked."""
    kept = tmp_path / "kept"
    with demo(tmp_path, "--keep", str(kept)) as (process, base, _):
        assert base.startswith("http://127.0.0.1:")
        assert json.loads((kept / "state" / "tokens.json").read_text())["tokens"] == []
        request = urllib.request.Request(base + "/api/pins", headers={"Host": "demo.example.com"})
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=10)
        assert refused.value.code == 403
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=20)


def test_demo_leaves_the_settings_of_a_calling_instance_alone(tmp_path):
    """Started from a shell of a running instance, the demo neither replaces nor deletes that instance's readiness
    file, and does not read its token file."""
    runtime = tmp_path / "runtime"
    ready = runtime / "limn-readiness" / "paper"
    ready.parent.mkdir(parents=True, mode=0o700)
    runtime.chmod(0o700)
    ready.write_text("the running instance")
    ready.chmod(0o600)
    inherited = {
        "XDG_RUNTIME_DIR": str(runtime),
        "NOTIFY_SOCKET": str(tmp_path / "notify"),
        "LIMN_READINESS_INSTANCE": "paper",
        "LIMN_INSTANCE_URL": "https://paper.example.ts.net",
    }
    with demo(tmp_path, **inherited) as (process, _, _):
        assert ready.read_text() == "the running instance"
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=20)
    assert ready.read_text() == "the running instance"


STALLED = """
import os, signal, socket, sys, time
from limn.administration import demo_service, run_demo, temporary_token

demo_service.REQUEST_TIMEOUT = 7.0
answers = [b'{"id": 1}', b'{"id": 2}', b'{"id": 3}']

sockets = []  # outlives serve(), as a request blocked in a handler thread does

def serve(arguments, listening):
    server = socket.create_server(("127.0.0.1", 0))
    sockets.append(server)
    listening(server.getsockname()[1])
    for body in answers:
        client, _ = server.accept()
        sockets.append(client)
        client.recv(65536)
        client.sendall(b"HTTP/1.1 200 OK\\r\\nContent-Length: %d\\r\\n\\r\\n" % len(body) + body)
    sockets.append(server.accept()[0])
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(30)

sys.exit(run_demo(["--keep", sys.argv[1]], serve, temporary_token))
"""


def test_stopping_the_demo_during_the_agents_request_still_revokes_its_token(tmp_path):
    """The kept folder holds no valid token although the server never answered the request that carried it."""
    kept = tmp_path / "kept"
    result = subprocess.run(
        [sys.executable, "-c", STALLED, str(kept)],
        capture_output=True,
        text=True,
        timeout=60,
        env=environment(tmp_path),
        check=False,
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert json.loads((kept / "state" / "tokens.json").read_text())["tokens"] == []


def test_keep_leaves_the_folder_and_says_how_to_open_it_again(tmp_path):
    """--keep <dir> holds the document and its pins afterwards; the same folder is then refused, not overwritten."""
    kept = tmp_path / "kept here"
    with demo(tmp_path, "--keep", str(kept), "--ui-lang", "ko") as (process, base, _):
        first = read(base, "/api/pins")
        process.send_signal(signal.SIGINT)
        rest, _ = process.communicate(timeout=20)
    assert process.returncode == 0
    assert "limn serve --manuscript '%s'" % (kept.resolve() / "source") in rest
    assert (kept / "source" / "notes.md").is_file()
    before = (kept / "state" / "pins.jsonl").read_bytes()
    assert isinstance(first, list)
    assert "단위" in first[0]["note"]
    again = subprocess.run(
        [sys.executable, "-m", "limn", "demo", "--keep", str(kept)],
        capture_output=True,
        text=True,
        timeout=60,
        env=environment(tmp_path),
        check=False,
    )
    assert again.returncode == 1
    assert again.stderr == f"limn: --keep needs a new or empty folder: {kept.resolve()}\n"
    assert (kept / "state" / "pins.jsonl").read_bytes() == before


UNREACHABLE = """
import sys, time
from limn.administration import run_demo, temporary_token

def serve(arguments, listening):
    listening(1)
    # Wake often, as the real server does: a signal that lands just before one long sleep starts does not end it.
    for _ in range(600):
        time.sleep(0.05)

sys.exit(run_demo([], serve, temporary_token))
"""


def test_demo_ends_with_an_error_when_its_pins_cannot_be_made(tmp_path):
    """A server that does not answer ends the demo with status 1 and one line, and the folder is still deleted."""
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", UNREACHABLE],
        capture_output=True,
        text=True,
        timeout=60,
        env=environment(tmp_path),
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.startswith("limn: the demo could not start: ")
    assert len(result.stderr.splitlines()) == 1
    assert time.monotonic() - started < 25
    assert list((tmp_path / "tmp").iterdir()) == []
