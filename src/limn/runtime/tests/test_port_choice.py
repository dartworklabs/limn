"""The port of a run without --port when another server opens it first: chosen before the first build, bound after it.

Each test starts the real composition (server.start) with the search for a free port moved to a range the kernel had
free, so it neither meets nor disturbs a Limn server of this machine.

Run: uv run pytest -q src/limn/runtime/tests/test_port_choice.py
"""

import json
import socket
from collections.abc import Callable
from contextlib import ExitStack

import pytest

from limn import server as composition
from limn.runtime.startup import StartupRefused


def listening(port: int = 0) -> socket.socket:
    """Another server's socket: it answers on a loopback port, by default one the kernel picks."""
    other = socket.socket()
    other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    other.bind(("127.0.0.1", port))
    other.listen()
    return other


@pytest.fixture
def first_port() -> int:
    """A port nobody listens on, where the search for a free one starts."""
    with listening() as probe:
        return probe.getsockname()[1]


@pytest.fixture
def start(tmp_path, monkeypatch, first_port):
    """A start of a one-document run that searches `ports` ports from first_port on, while another server opens
    first_port after this run chose it; its result. What it opened is closed at the end."""
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "a.md").write_text("A line\n", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    record = {"id": 1, "file": str(tmp_path / "paper" / "a.md"), "lo": 1, "hi": 1, "note": "a note", "doc": "body"}
    (state / "pins.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    search, prepare = composition.startup.free_port, composition.prepare
    with ExitStack() as opened:

        def run(ports: int, *options: str) -> composition.StartedServer | StartupRefused:
            """Start with the other server's port taken once the documents are prepared."""

            def prepare_beside_another_server(*args):
                """The real preparation, at whose end another server has opened the chosen port."""
                refused = prepare(*args)
                opened.enter_context(listening(first_port))
                return refused

            monkeypatch.setattr(composition, "prepare", prepare_beside_another_server)
            monkeypatch.setattr(
                composition.startup, "free_port", lambda start=first_port: search(start, first_port + ports)
            )
            argv = ["--manuscript", str(tmp_path / "paper"), "--doc", "body=Body:a.md", "--state-dir", str(state)]
            result = composition.start(composition.build_arg_parser().parse_args([*argv, *options]))
            if isinstance(result, composition.StartedServer):
                opened.callback(result.runtime.stop)
                opened.callback(result.server.server_close)
            return result

        yield run


Start = Callable[..., composition.StartedServer | StartupRefused]


def test_a_port_lost_during_the_first_build_is_replaced_by_the_next_free_one(
    start: Start, first_port: int, tmp_path, capsys
):
    """The run goes on, and everything that names its port names the one it listens on: the summary a person reads
    and pins.md, where the lost port would send an agent to the other server's pins."""
    result = start(50)
    assert isinstance(result, composition.StartedServer), result
    port = result.server.server_port
    assert first_port < port < first_port + 50
    printed = capsys.readouterr().out
    assert "http://127.0.0.1:%d/" % port in printed
    markdown = (tmp_path / "state" / "pins.md").read_text(encoding="utf-8")
    assert "http://127.0.0.1:%d/" % port in markdown
    assert ":%d" % first_port not in printed + markdown


def test_no_other_free_port_refuses_the_start(start: Start, first_port: int):
    """With no port left in the range the start ends with the line that names the lost port and --port."""
    result = start(1)
    assert isinstance(result, StartupRefused)
    assert "port %d on 127.0.0.1 is already in use" % first_port in result.message


def test_a_port_the_person_chose_is_never_replaced(start: Start, first_port: int):
    """With --port the start is refused: the address was the person's choice."""
    result = start(50, "--port", str(first_port))
    assert isinstance(result, StartupRefused)
    assert "port %d on 127.0.0.1 is already in use" % first_port in result.message
