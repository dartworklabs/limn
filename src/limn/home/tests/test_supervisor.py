"""The papers' servers as processes: one that dies comes back alone, one that keeps dying is given up, and none is left
when its home is gone, however the home went."""

import errno
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from limn.home import supervisor_service
from limn.home.contracts import CannotLaunch, Launched, Listening, Starting, Stopped
from limn.home.rules import RestartAfter, Seconds
from limn.home.supervisor_service import Supervisor
from limn.home.values import (
    Branch,
    BuildRoot,
    GithubSource,
    Login,
    MainFile,
    Moment,
    Paper,
    PaperId,
    Ready,
    ReasonCode,
    RepositoryName,
    RepositoryNumber,
    ServeArg,
    Title,
    Words,
)
from limn.platform.files import FolderHold, hold_exclusively

CANNOT_START = Stopped(Words("다른 서버가 맡았습니다."), ReasonCode("cannot_start"))

# A stand-in for a paper's server: it listens, writes its process number and ends when its input does.
SERVER = textwrap.dedent(
    """
    import os, pathlib, socket, sys, threading
    where = pathlib.Path(sys.argv[1])
    s = socket.socket(socket.AF_UNIX)
    (where / "sock").unlink(missing_ok=True)
    s.bind(str(where / "sock")); s.listen()
    (where / "pid").write_text(str(os.getpid()))
    print("listening", flush=True)
    def take():
        while True:
            s.accept()[0].close()
    threading.Thread(target=take, daemon=True).start()
    while sys.stdin.read(1): pass
    """
)


def paper(name: str) -> Paper:
    """A paper of this name."""
    source = GithubSource(RepositoryNumber(1), RepositoryName("example/x"), Branch("main"))
    when = Moment("2027-01-01 09:00:00")
    return Paper(
        PaperId(name), Ready(), source, MainFile("m.tex"), BuildRoot("."), Title("t"), Login("a@example.com"), when
    )


def until(true: Callable[[], bool], within: float = 15) -> None:
    """Wait for true, or fail."""
    end = time.monotonic() + within
    while not true():
        assert time.monotonic() < end, "it did not happen in %d seconds" % within
        time.sleep(0.01)


def gone(process: int) -> bool:
    """Whether no process of this number is left."""
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return True
    return False


class Bench:
    """A supervisor whose papers are stand-ins in folders of their own."""

    def __init__(self, folder: Path) -> None:
        """Nothing started."""
        self.folder = folder
        self.code = SERVER
        self.said: list[str] = []
        self.supervisor = Supervisor(self.launch, self.said.append)

    def launch(self, wanted: Paper) -> Launched | CannotLaunch:
        """The stand-in's command line."""
        where = self.folder / wanted.id
        where.mkdir(exist_ok=True)
        command = tuple(ServeArg(a) for a in (sys.executable, "-c", self.code, str(where)))
        return Launched(command, where / "sock", where / "state")

    def listening(self, name: str) -> bool:
        """Whether the paper's server takes requests."""
        return isinstance(self.supervisor.condition(PaperId(name)), Listening)

    def process(self, name: str) -> int:
        """The process number of the paper's server."""
        return int((self.folder / name / "pid").read_text())


@pytest.fixture
def place() -> Iterator[Path]:
    """A folder whose path is short enough for sockets; pytest's own is too long on macOS."""
    with tempfile.TemporaryDirectory(prefix="lh") as made:
        yield Path(made)


@pytest.fixture
def bench(place: Path) -> Iterator[Bench]:
    """A bench whose servers are ended afterwards."""
    made = Bench(place)
    yield made
    made.supervisor.close()


def test_a_server_that_is_long_in_listening_does_not_hold_up_another_home(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It has its state folder long before, and that is what the other home looks at."""
    lock = bench.folder / "homes.lock"
    monkeypatch.setattr(supervisor_service, "TAKES_FOLDER", 0.2)
    bench.code = "import sys; sys.stdin.read()"
    shared = Supervisor(bench.launch, bench.said.append, lambda _paper: lock)
    shared.start(paper("slow"))

    def free() -> bool:
        """Whether the turn is over, though the server does not listen."""
        match hold_exclusively(lock):
            case FolderHold() as turn:
                turn.release()
                return True
            case _:
                return False

    until(lambda: (bench.folder / "slow" / "state" / ".serve.lock").exists())
    until(free)
    assert isinstance(shared.condition(PaperId("slow")), Starting)
    shared.close()


def test_a_server_that_is_killed_comes_back_and_the_others_do_not_notice(bench: Bench) -> None:
    """Only the dead one is started again."""
    for name in ("a", "b"):
        bench.supervisor.start(paper(name))
    until(lambda: bench.listening("a") and bench.listening("b"))
    first, other = bench.process("a"), bench.process("b")
    os.kill(first, signal.SIGKILL)
    until(lambda: bench.process("a") != first and bench.listening("a"))
    assert bench.process("b") == other
    assert "[a] listening" in bench.said


def test_a_server_that_keeps_dying_is_given_up_with_its_last_words(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fifth death ends it, and a person's start tries again."""
    rule = supervisor_service.after_death
    monkeypatch.setattr(
        supervisor_service,
        "after_death",
        lambda deaths: RestartAfter(Seconds(0)) if isinstance(rule(deaths), RestartAfter) else rule(deaths),
    )
    bench.code = "print('no room on the disk'); raise SystemExit(1)"
    bench.supervisor.start(paper("a"))
    until(lambda: isinstance(bench.supervisor.condition(PaperId("a")), Stopped))
    condition = bench.supervisor.condition(PaperId("a"))
    assert isinstance(condition, Stopped)
    assert "no room on the disk" in condition.words
    assert bench.said.count("[a] no room on the disk") == 5
    bench.code = SERVER
    bench.supervisor.start(paper("a"))
    until(lambda: bench.listening("a"))


def test_a_stopped_server_is_gone_when_stop_returns(bench: Bench) -> None:
    """Its folders can then be moved."""
    bench.supervisor.start(paper("a"))
    until(lambda: bench.listening("a"))
    process = bench.process("a")
    bench.supervisor.stop(PaperId("a"))
    assert gone(process)
    assert bench.supervisor.condition(PaperId("a")) == Stopped(Words(""))


def test_a_server_that_is_started_anew_is_never_said_to_have_stopped(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody has to do anything about it."""
    bench.supervisor.start(paper("a"))
    until(lambda: bench.listening("a"))
    seen: list[object] = []
    end = bench.supervisor._end

    def ended(kept: object) -> None:
        """The moment between the two servers."""
        end(kept)
        seen.append(bench.supervisor.condition(PaperId("a")))

    monkeypatch.setattr(bench.supervisor, "_end", ended)
    bench.supervisor.restart(paper("a"))
    assert seen == [Starting()]
    until(lambda: bench.listening("a"))


def test_a_paper_that_may_not_be_served_says_why(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing is started for it."""
    monkeypatch.setattr(bench.supervisor, "_launch", lambda _: CannotLaunch(Words("다른 서버가 맡았습니다.")))
    bench.supervisor.start(paper("a"))
    until(lambda: bench.supervisor.condition(PaperId("a")) == CANNOT_START)


def test_a_fault_while_a_server_is_prepared_stops_that_paper_alone(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk without room for the launch file: the list says so instead of "starting" for ever, and a restart is a
    new try."""
    whole = bench.supervisor._launch

    def launch(wanted: Paper) -> Launched | CannotLaunch:
        """What the home would do with a full disk while it prepares a."""
        if wanted.id == "a":
            raise OSError(errno.ENOSPC, "No space left on device")
        return whole(wanted)

    monkeypatch.setattr(bench.supervisor, "_launch", launch)
    bench.supervisor.start(paper("a"))
    bench.supervisor.start(paper("b"))
    until(lambda: bench.listening("b") and isinstance(bench.supervisor.condition(PaperId("a")), Stopped))
    stopped = bench.supervisor.condition(PaperId("a"))
    assert isinstance(stopped, Stopped)
    assert stopped.reason == "cannot_start"
    assert "No space left on device" in stopped.words
    monkeypatch.setattr(bench.supervisor, "_launch", whole)
    bench.supervisor.restart(paper("a"))
    until(lambda: bench.listening("a"))


def test_a_folder_still_held_is_waited_for(bench: Bench) -> None:
    """The server of a home that was killed may still be writing: the next one starts once it let go."""
    state = bench.folder / "a" / "state"
    state.mkdir(parents=True)
    held = hold_exclusively(state / ".serve.lock")
    bench.supervisor.start(paper("a"))
    time.sleep(0.5)
    assert not (bench.folder / "a" / "pid").exists()
    held.release()
    until(lambda: bench.listening("a"))


def test_no_server_outlives_a_home_that_is_killed(place: Path) -> None:
    """SIGKILL leaves the home no time for anything; its servers end all the same."""
    home = textwrap.dedent(
        """
        import sys, time
        from pathlib import Path
        from test_supervisor import Bench, paper
        bench = Bench(Path(sys.argv[1]))
        bench.supervisor.start(paper("a"))
        time.sleep(60)
        """
    )
    path = os.pathsep.join([str(Path(__file__).parent), *sys.path])
    process = subprocess.Popen([sys.executable, "-c", home, str(place)], env=dict(os.environ, PYTHONPATH=path))
    try:
        until(lambda: (place / "a" / "pid").exists() and (place / "a" / "pid").read_text() != "")
        server = int((place / "a" / "pid").read_text())
    finally:
        process.kill()
        process.wait()
    until(lambda: gone(server))


def test_closing_ends_all_side_by_side(place: Path) -> None:
    """A home with many papers does not stop them one after another."""
    bench = Bench(place)
    names = ["p%d" % n for n in range(6)]
    for name in names:
        bench.supervisor.start(paper(name))
    until(lambda: all(bench.listening(name) for name in names))
    bench.supervisor.close()
    assert all(gone(bench.process(name)) for name in names)
    assert not [t for t in threading.enumerate() if t.name.startswith("limn-paper-")]
