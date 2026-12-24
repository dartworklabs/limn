"""The port of a run without --port when another server opens it first: chosen before the first build, bound after it.

Each test starts the real composition (server.start) with the search for a free port moved to where the kernel gives
ports out, so it neither meets nor disturbs a Limn server of this machine.

Run: uv run pytest -q src/limn/runtime/tests/test_port_choice.py
"""

import json
import socket
from collections.abc import Callable
from contextlib import ExitStack

import pytest

from limn import server as composition
from limn.runtime.startup import StartupRefused


@pytest.fixture
def lost_port():
    """The port this run chooses: free when it looked, and another server's, which answers on it, ever since."""
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        yield other.getsockname()[1]


@pytest.fixture
def start(tmp_path, monkeypatch, lost_port):
    """A start of a one-document run that was told lost_port is free, and that searches the `ports` ports from it on
    when it looks again; its result. What it opened is closed at the end."""
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "a.md").write_text("A line\n", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    record = {"id": 1, "file": str(tmp_path / "paper" / "a.md"), "lo": 1, "hi": 1, "note": "a note", "doc": "body"}
    (state / "pins.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    search = composition.startup.free_port
    with ExitStack() as opened:

        def run(ports: int, *options: str) -> composition.StartedServer | StartupRefused:
            """Start with every look at lost_port before the build answering what it did then: free."""

            def look(start: int | None = None) -> int | StartupRefused:
                """The first look finds lost_port; a later one is the real search."""
                return lost_port if start is None else search(start, lost_port + ports)

            monkeypatch.setattr(composition.startup, "free_port", look)
            monkeypatch.setattr(composition.startup, "probe_port", lambda *_: None)
            argv = ["--manuscript", str(tmp_path / "paper"), "--doc", "body=Body:a.md", "--state-dir", str(state)]
            result = composition.start(composition.build_arg_parser().parse_args([*argv, *options]))
            if isinstance(result, composition.StartedServer):
                opened.callback(result.runtime.stop)
                opened.callback(result.server.server_close)
            return result

        yield run


Start = Callable[..., composition.StartedServer | StartupRefused]


def test_a_port_lost_during_the_first_build_is_replaced_by_the_next_free_one(
    start: Start, lost_port: int, tmp_path, capsys
):
    """The run goes on, and everything that names its port names the one it listens on: the summary a person reads
    and pins.md, where the lost port would send an agent to the other server's pins."""
    result = start(50)
    assert isinstance(result, composition.StartedServer), result
    port = result.server.server_port
    assert lost_port < port < lost_port + 50
    printed = capsys.readouterr().out
    assert "http://127.0.0.1:%d/" % port in printed
    markdown = (tmp_path / "state" / "pins.md").read_text(encoding="utf-8")
    assert "http://127.0.0.1:%d/" % port in markdown
    assert ":%d" % lost_port not in printed + markdown


def test_no_other_free_port_refuses_the_start(start: Start, lost_port: int):
    """With no port left in the range the start ends with the line that names the lost port and --port."""
    result = start(1)
    assert isinstance(result, StartupRefused)
    assert "port %d on 127.0.0.1 is already in use" % lost_port in result.message


def test_a_port_the_person_chose_is_never_replaced(start: Start, lost_port: int):
    """With --port the start is refused: the address was the person's choice."""
    result = start(50, "--port", str(lost_port))
    assert isinstance(result, StartupRefused)
    assert "port %d on 127.0.0.1 is already in use" % lost_port in result.message
