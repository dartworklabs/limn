"""The build turns a server's processes share through lock files: how many run, in which order, and what a dead one leaves.

Each process is one paper's server. The turns here are taken by threads with a BuildTurns each, which the lock files
cannot tell from processes, and by real processes where one is killed.

Run: uv run pytest -q src/limn/platform/tests/test_build_turns.py
"""

import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.build_turns import BuildTurns, no_turns

from helpers_time import least_seconds

WAIT_S = 20.0  # what a machine under load may need for a step that takes none


@dataclass
class Build:
    """One build on its own thread: it notes its name once it has its turn, and keeps the turn until let go."""

    turns: BuildTurns
    name: str
    began: list[str]
    go: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread = field(init=False)

    def __post_init__(self) -> None:
        """Ask for the turn."""
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        """Wait for the turn and hold it."""
        with self.turns.turn():
            self.began.append(self.name)
            self.go.wait(WAIT_S)

    def end(self) -> None:
        """Give the turn back."""
        self.go.set()
        self.thread.join(WAIT_S)
        assert not self.thread.is_alive()


def until(holds: Callable[[], bool]) -> None:
    """Wait for what another thread or process does."""
    limit = time.monotonic() + WAIT_S
    while not holds():
        assert time.monotonic() < limit, "it did not happen"
        time.sleep(0.01)


def asked(folder: Path) -> int:
    """How many builds have or want a turn, by the files they hold."""
    return len(list(folder.glob("*.turn")))


def line_up(folder: Path, count: int, owners: str) -> tuple[list[Build], list[str]]:
    """Builds of the papers named by the letters of owners, which asked in that order; and the names of those that
    began."""
    papers = {owner: BuildTurns(folder, count) for owner in owners}
    began: list[str] = []
    builds: list[Build] = []
    for number, owner in enumerate(owners, 1):
        builds.append(Build(papers[owner], "%s%d" % (owner, number), began))
        until(lambda number=number: asked(folder) == number)
    return builds, began


def settled(began: list[str], expected: list[str]) -> None:
    """Exactly these builds have begun, and go on being the only ones."""
    until(lambda: len(began) >= len(expected))
    time.sleep(0.5)
    assert began == expected


def test_no_more_builds_run_than_there_are_turns_and_the_rest_follow_in_order(tmp_path: Path):
    """Two turns for four papers: each that ends lets in the one that asked first."""
    builds, began = line_up(tmp_path, 2, "abcd")
    settled(began, ["a1", "b2"])
    builds[1].end()
    settled(began, ["a1", "b2", "c3"])
    builds[0].end()
    settled(began, ["a1", "b2", "c3", "d4"])
    for build in builds:
        build.end()
    assert asked(tmp_path) == 0


def test_one_paper_has_one_turn_at_a_time_and_keeps_no_other_waiting(tmp_path: Path):
    """A paper with three documents to build takes one turn of two; the other paper, which asked last, has the other."""
    builds, began = line_up(tmp_path, 2, "aaab")
    settled(began, ["a1", "b4"])
    builds[0].end()
    settled(began, ["a1", "b4", "a2"])
    for build in builds:
        build.go.set()
    until(lambda: asked(tmp_path) == 0)
    assert began == ["a1", "b4", "a2", "a3"]


@settings(max_examples=6, deadline=None)
@given(owners=st.text("abc", min_size=1, max_size=9), count=st.integers(1, 3))
def test_every_build_gets_its_turn_and_never_too_many_at_once(tmp_path_factory, owners: str, count: int):
    """Builds of some papers all at once: all run, at most `count` together and one of each paper."""
    folder = tmp_path_factory.mktemp("turns")
    papers = {owner: BuildTurns(folder, count) for owner in owners}
    running: list[str] = []
    seen: list[tuple[str, ...]] = []
    lock = threading.Lock()

    def build(owner: str) -> None:
        """One short build, which notes who runs beside it."""
        with papers[owner].turn():
            with lock:
                running.append(owner)
                seen.append(tuple(running))
            time.sleep(0.01)
            with lock:
                running.remove(owner)

    threads = [threading.Thread(target=build, args=(owner,), daemon=True) for owner in owners]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT_S)
    assert len(seen) == len(owners)
    assert all(len(at_once) <= count and len(set(at_once)) == len(at_once) for at_once in seen)


HOLDER = """
import sys
from pathlib import Path
from limn.platform.build_turns import BuildTurns
with BuildTurns(Path(sys.argv[1]), 1).turn():
    print("begun", flush=True)
    sys.stdin.read()
"""


def holder(folder: Path) -> subprocess.Popen[str]:
    """Another server's process that asks for the only turn."""
    command = [sys.executable, "-c", HOLDER, str(folder)]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def test_a_killed_process_gives_back_its_turn_and_its_place_in_the_line(tmp_path: Path):
    """One server is killed while it builds and one while it waits: the next build begins all the same."""
    with holder(tmp_path) as building:
        assert building.stdout is not None and building.stdout.readline() == "begun\n"
        with holder(tmp_path) as waiting:
            until(lambda: asked(tmp_path) == 2)
            began: list[str] = []
            last = Build(BuildTurns(tmp_path, 1), "last", began)
            until(lambda: asked(tmp_path) == 3)
            waiting.send_signal(signal.SIGKILL)
            time.sleep(0.5)
            assert began == []
            building.send_signal(signal.SIGKILL)
            until(lambda: began == ["last"])
            last.end()
    assert asked(tmp_path) == 0


def test_a_failed_build_gives_back_its_turn(tmp_path: Path):
    """An error inside the turn goes on to the caller, and the turn is free."""
    turns = BuildTurns(tmp_path / "not" / "there", 1)
    with pytest.raises(RuntimeError, match="latexmk"), turns.turn():
        raise RuntimeError("latexmk")
    with turns.turn():
        pass


def test_a_wait_that_is_broken_off_leaves_the_line(tmp_path: Path):
    """A server told to stop while its first build waits for a turn: its signal handler raises in the waiting thread."""
    builds, _ = line_up(tmp_path, 1, "a")
    code = (
        "import signal, sys\nfrom pathlib import Path\nfrom limn.platform.build_turns import BuildTurns\n"
        "def stop(*_):\n    raise SystemExit(3)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "with BuildTurns(Path(sys.argv[1]), 1).turn():\n    pass\n"
    )
    with subprocess.Popen([sys.executable, "-c", code, str(tmp_path)]) as stopped:
        until(lambda: asked(tmp_path) == 2)
        stopped.send_signal(signal.SIGTERM)
        assert stopped.wait(WAIT_S) == 3
    assert asked(tmp_path) == 1
    builds[0].end()


def test_a_free_turn_costs_no_wait(tmp_path: Path):
    """Most builds find the server idle."""
    turns = BuildTurns(tmp_path, 1)

    def build() -> bool:
        """A build that does nothing."""
        with turns.turn():
            return True

    assert least_seconds(build, 0.1) < 0.1


def test_a_server_has_at_least_one_turn(tmp_path: Path):
    """With none, every build would wait for good."""
    with pytest.raises(ValueError):
        BuildTurns(tmp_path, 0)


def test_a_server_of_one_paper_waits_for_nobody():
    """The turn a build has without a front server."""
    with no_turns(), no_turns():
        pass
