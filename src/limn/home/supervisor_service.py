"""The papers' servers as processes of the home (docs/handbook/home.md, §프로세스): started, watched, started again after
a death, and ended with the home.

Each server reads a pipe whose other end only the home holds (limn.runtime.home_start.end_with_home), so none outlives
it. What a server prints is printed with the paper's id in front."""

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from limn.home.contracts import CannotLaunch, Condition, Launch, Launched, Listening, Starting, Stopped
from limn.home.rules import GiveUp, RestartAfter, Seconds, after_death
from limn.home.values import Paper, PaperId, ReasonCode, Words
from limn.platform.files import FolderHold, HeldElsewhere, hold_exclusively
from limn.platform.process import end_group
from limn.platform.unix_connection import UnixConnection
from limn.runtime.paths import SERVE_LOCK_FILE

AT_ONCE = 4  # how many servers start side by side
LAST_LINES = 12  # of what a server printed, kept for the reason of its death
STOP_WAIT = 20.0  # a server that ends finishes a pin write and what it was answering
TAKES_FOLDER = 15.0  # a server takes its state folder first thing, and listens once its first build has begun
LOCK_WAIT = 30.0  # a server of a home that was killed lets its folder go within this
# What the home's own process is told by systemd, which its servers must not answer.
NOT_FOR_A_PAPER = ("NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID", "LIMN_READINESS_INSTANCE")


@dataclass
class _Kept:
    """One paper's server and the thread that keeps it."""

    paper: Paper
    ended: threading.Event = field(default_factory=threading.Event)  # nobody wants it any more
    condition: Condition = field(default_factory=Starting)
    process: "subprocess.Popen[str] | None" = None
    lines: "deque[str]" = field(default_factory=lambda: deque(maxlen=LAST_LINES))
    thread: threading.Thread | None = None


class _NoTurn:
    """What a paper that no other home lists has instead of a turn."""

    def release(self) -> None:
        """Nobody waits."""


def listens(socket: Path) -> bool:
    """Whether a server takes connections at socket."""
    connection = UnixConnection(str(socket), timeout=2)
    try:
        connection.connect()
    except OSError:
        return False
    finally:
        connection.close()
    return True


def _environment() -> dict[str, str]:
    """A paper server's environment: the home's, without what systemd says to the home."""
    return {name: value for name, value in os.environ.items() if name not in NOT_FOR_A_PAPER}


class Supervisor:
    """The servers of the papers a home serves. Every method may be called from any thread."""

    def __init__(
        self,
        launch: Launch,
        say: Callable[[str], None] = print,
        shared: Callable[[Paper], Path | None] = lambda _paper: None,
    ) -> None:
        """Start nothing yet. launch answers how a paper is started, each time it is; say takes each line for the log;
        shared names the lock file under which a paper starts that another home may start at the same moment."""
        self._launch: Launch = launch
        self._say: Callable[[str], None] = say
        self._shared: Callable[[Paper], Path | None] = shared
        self._lock: threading.Lock = threading.Lock()
        self._kept: dict[PaperId, _Kept] = {}
        self._renewed: set[PaperId] = set()
        self._turns: threading.BoundedSemaphore = threading.BoundedSemaphore(AT_ONCE)
        self._closing: bool = False

    def start(self, paper: Paper) -> None:
        """Keep a server for paper from now on. One that runs is left alone; one that was given up is tried again."""
        with self._lock:
            held = self._kept.get(paper.id)
            if self._closing or (held is not None and held.thread is not None and held.thread.is_alive()):
                return
            kept = self._kept[paper.id] = _Kept(paper)
            kept.thread = threading.Thread(
                target=self._watched, args=(kept,), name="limn-paper-" + paper.id, daemon=True
            )
            kept.thread.start()

    def stop(self, paper: PaperId) -> None:
        """End the server of paper, if any, and wait until it is gone: its folders are then nobody's."""
        with self._lock:
            kept = self._kept.pop(paper, None)
        if kept is not None:
            self._end(kept)

    def restart(self, paper: Paper) -> None:
        """Start the server of paper anew."""
        with self.renewing(paper.id):
            self.start(paper)

    @contextlib.contextmanager
    def renewing(self, paper: PaperId) -> Generator[None, None, None]:
        """End the server of paper, which whoever asks starts again before the end: until then it is starting, and nobody
        is told that it stopped."""
        with self._lock:
            self._renewed.add(paper)
        try:
            self.stop(paper)
            yield
        finally:
            with self._lock:
                self._renewed.discard(paper)

    def close(self) -> None:
        """End every server, all at the same time."""
        with self._lock:
            self._closing = True
            every = list(self._kept.values())
        for kept in every:
            self._let_go(kept)
        for kept in every:
            self._end(kept)

    def condition(self, paper: PaperId) -> Condition:
        """How the server of paper is doing."""
        with self._lock:
            kept, renewed = self._kept.get(paper), paper in self._renewed
        if kept is None:
            return Starting() if renewed else Stopped(Words(""))
        return kept.condition

    @staticmethod
    def _let_go(kept: _Kept) -> None:
        """Tell a server to end: no more starts, and the pipe closed."""
        kept.ended.set()
        process = kept.process
        if process is not None and process.stdin is not None:
            with contextlib.suppress(OSError):
                process.stdin.close()

    def _end(self, kept: _Kept) -> None:
        """End a server and its thread; one that does not end by itself is killed."""
        self._let_go(kept)
        if kept.thread is None:
            return
        kept.thread.join(STOP_WAIT)
        if kept.thread.is_alive():
            self._let_go(kept)  # one that was being started just then
            process = kept.process
            if process is not None and process.poll() is None:
                self._say("[%s] did not end in %d seconds, so it is killed" % (kept.paper.id, STOP_WAIT))
                end_group(process)
            kept.thread.join(STOP_WAIT)

    def _watched(self, kept: _Kept) -> None:
        """Keep the server; a fault of the home's own, such as a disk without room for the launch file, stops this paper
        and says why, as the server's own end would."""
        try:
            self._keep(kept)
        except Exception as error:  # noqa: BLE001 - whatever it is, the list must not say "starting" for ever
            kept.condition = Stopped(Words("서버를 띄우지 못했습니다: %s" % error), ReasonCode("cannot_start"))
            self._say("[%s] not started: %s: %s" % (kept.paper.id, type(error).__name__, error))

    def _keep(self, kept: _Kept) -> None:
        """Run the server of a paper until nobody wants it or it has died too often."""
        deaths: list[Seconds] = []
        while not kept.ended.is_set():
            turn = self._turn_of(kept)
            try:
                match self._launch(kept.paper):
                    case CannotLaunch(words=words, reason=reason):
                        kept.condition = Stopped(words, reason)
                        self._say("[%s] not started: %s" % (kept.paper.id, words))
                        return
                    case Launched() as launched:
                        pass
                if not deaths and not self._folder_free(kept, launched.state):
                    return
                self._run(kept, launched, turn.release)
            finally:
                turn.release()
            if kept.ended.is_set():
                return
            deaths.append(Seconds(time.monotonic()))
            match after_death(deaths):
                case GiveUp():
                    last = " / ".join(line for line in list(kept.lines)[-3:] if line)
                    kept.condition = Stopped(Words("서버가 여러 번 멈췄습니다: %s" % last[:400]))
                    self._say(
                        "[%s] died %d times in ten minutes, so it is not started again" % (kept.paper.id, len(deaths))
                    )
                    return
                case RestartAfter(wait=wait):
                    kept.condition = Starting()
                    self._say("[%s] ended; starting it again in %d s" % (kept.paper.id, wait.count))
                    kept.ended.wait(wait.count)

    def _turn_of(self, kept: _Kept) -> "FolderHold | _NoTurn":
        """Wait for the turn to start a paper that another home lists too. It lasts until the server has its state
        folder, by which the other home then knows that the manuscript is served."""
        place = self._shared(kept.paper)
        while place is not None and not kept.ended.is_set():
            match hold_exclusively(place):
                case FolderHold() as turn:
                    return turn
                case HeldElsewhere():
                    kept.ended.wait(0.1)
        return _NoTurn()

    def _folder_free(self, kept: _Kept, state: Path) -> bool:
        """Wait until no server holds the state folder: one of a home that was killed is still ending."""
        until = time.monotonic() + LOCK_WAIT
        while not kept.ended.is_set():
            try:
                state.mkdir(mode=0o700, parents=True, exist_ok=True)
                held = hold_exclusively(state / SERVE_LOCK_FILE)
            except OSError as error:
                words = Words("핀 폴더를 열 수 없습니다: %s" % (error.strerror or error))
                kept.condition = Stopped(words, ReasonCode("cannot_start"))
                return False
            match held:
                case FolderHold() as free:
                    free.release()
                    return True
                case HeldElsewhere():
                    if time.monotonic() > until:
                        words = Words("다른 Limn 서버가 이 논문의 핀 폴더를 쓰고 있습니다.")
                        kept.condition = Stopped(words, ReasonCode("cannot_start"))
                        return False
                    kept.ended.wait(0.2)
        return False

    def _run(self, kept: _Kept, launched: Launched, started: Callable[[], None]) -> None:
        """Start the server and stay until it ends; started is called, more than once perhaps, when it
        must have its state folder: it takes connections, is gone, or had the time. Its start has
        a turn: the home's machine starts a few at a time."""
        with self._turns:
            if kept.ended.is_set():
                return
            try:
                process = subprocess.Popen(
                    launched.command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding="utf-8",
                    errors="replace",
                    env=_environment(),
                    start_new_session=True,
                )
            except OSError as error:
                kept.lines.append(str(error))
                return
            kept.process = process
            reader = threading.Thread(target=self._read, args=(kept, process), daemon=True)
            reader.start()
            if kept.ended.is_set():
                self._let_go(kept)
            has_folder = time.monotonic() + TAKES_FOLDER
            while process.poll() is None and not kept.ended.is_set():
                if time.monotonic() > has_folder:
                    started()
                if listens(launched.socket):
                    kept.condition = Listening(launched.socket)
                    break
                time.sleep(0.05)
        started()
        process.wait()
        if not kept.ended.is_set():
            kept.condition = Starting()
        reader.join(5)
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                with contextlib.suppress(OSError, ValueError):
                    stream.close()

    def _read(self, kept: _Kept, process: "subprocess.Popen[str]") -> None:
        """Print what the server prints, the paper's id in front, until it ends."""
        printed: IO[str] | None = process.stdout
        if printed is None:
            return
        with contextlib.suppress(OSError, ValueError):
            for line in printed:
                text = line.rstrip()
                kept.lines.append(text)
                self._say("[%s] %s" % (kept.paper.id, text))


def python_command(*args: str) -> tuple[str, ...]:
    """The command line that runs this very Limn with args."""
    return (sys.executable, "-m", "limn", *args)
