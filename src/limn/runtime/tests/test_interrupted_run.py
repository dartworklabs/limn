"""What a run that was killed leaves in its state folder, and what the next start does with it.

Each test starts the real composition (server.start) on a folder of its own and on a port the kernel picks.

Run: uv run pytest -q src/limn/runtime/tests/test_interrupted_run.py
"""

import contextlib
import io
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn import server as composition
from limn.platform.files import store_lock
from limn.runtime.startup import StartupRefused


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    """The state folder of a one-document manuscript, made by an earlier run that recorded one pin."""
    monkeypatch.setattr(composition.startup, "free_port", lambda: 0)
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "a.md").write_text("A line\n", encoding="utf-8")
    folder = tmp_path / "state"
    (folder / "docs" / "body").mkdir(parents=True)
    record = {"id": 1, "file": str(tmp_path / "paper" / "a.md"), "lo": 1, "hi": 1, "note": "kept", "doc": "body"}
    (folder / "pins.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    return folder


@contextlib.contextmanager
def started(state: Path) -> Iterator[composition.StartedServer]:
    """A run on the state folder, stopped and closed at the end."""
    argv = ["--manuscript", str(state.parent / "paper"), "--doc", "body=Body:a.md", "--state-dir", str(state)]
    run = composition.start(composition.build_arg_parser().parse_args(argv))
    assert not isinstance(run, StartupRefused), run
    try:
        yield run
    finally:
        run.server.server_close()
        run.runtime.stop()


def test_a_start_removes_what_a_killed_run_was_still_writing(state, capsys):
    """Temporary files (one holds logins) and a working folder in the state folder and in a document's folder are gone
    after the start, which says so once; the pins and a person's own file are as they were."""
    left = [state / ".people.json.tmp771.139", state / ".pins.jsonl.tmp771.140", state / ".maintenance-ab12_xyz"]
    left.append(state / "docs" / "body" / ".pages.cur.tmp771.141")
    for path in left:
        if path.name.startswith(".maintenance-"):
            path.mkdir()
            (path / "0.old").hardlink_to(state / "pins.jsonl")
        else:
            path.write_text("alice@example.com", encoding="utf-8")
    (state / "notes.tmp1.2").write_text("mine", encoding="utf-8")
    with started(state):
        assert [path.name for path in left if path.exists()] == []
    assert json.loads((state / "pins.jsonl").read_text(encoding="utf-8"))["note"] == "kept"
    assert (state / "notes.tmp1.2").read_text(encoding="utf-8") == "mine"
    assert capsys.readouterr().err.count("removed 4 unfinished write(s)") == 1


def test_a_start_leaves_the_file_a_running_command_is_writing(state):
    """`limn member` and `limn token` write beside a starting server, under their own locks: the start waits for the
    command, whose file is still there when it is put in place."""
    for name, book in (("people", "people.json"), ("tokens", "tokens.json")):
        writing = state / f".{book}.tmp772.139"
        done = threading.Event()

        def run(done=done):
            """Start and stop a server beside the command."""
            with started(state):
                done.set()

        with store_lock(state, name):
            writing.write_text("[]", encoding="utf-8")
            server = threading.Thread(target=run)
            server.start()
            assert not done.wait(0.5), "the start did not wait for the command"
            writing.replace(state / book)
        assert done.wait(20)
        server.join(20)
        assert (state / book).read_text(encoding="utf-8") == "[]"


def test_a_start_with_nothing_left_takes_no_lock(state):
    """The usual start finds nothing, so it does not wait for a command that holds a lock."""
    with store_lock(state, "people"), store_lock(state, "tokens"), started(state):
        pass


def test_a_leftover_that_cannot_be_removed_is_a_warning(state, monkeypatch):
    """The start goes on, and names the reason on stderr, when the operating system refuses the removal."""
    (state / ".pins.md.tmp771.139").write_text("half", encoding="utf-8")

    def refuse(self, missing_ok=False):
        """What the operating system answers for a file of a folder this account may not change."""
        raise PermissionError(1, "Operation not permitted", str(self))

    output = io.StringIO()
    with monkeypatch.context() as patched, contextlib.redirect_stderr(output):
        patched.setattr(Path, "unlink", refuse)
        with started(state):
            pass
    assert "warning: could not remove" in output.getvalue()
    assert "Operation not permitted" in output.getvalue()
