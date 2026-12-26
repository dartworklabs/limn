"""Ending a child process that ran out of time, with everything it started (docs/handbook/build-sync.md §git 프로세스).

A child Limn starts with start_new_session=True leads its own process group: the ssh or remote helper a git fetch
starts, and the pdflatex or bibtex latexmk starts, are in that group. Killing only the child would orphan them, still
holding locks (.git/index.lock) and the child's output pipes. end_group() kills the group, then reads what is left of
the output for a bounded time: a process that left the group (its own session) can keep the pipes open for as long as
it runs, and nothing may wait for it.

Such a group does not hear what ends Limn either - Ctrl+C and a closed terminal reach Limn's own group only - and
nobody would be left to end it when its time is up. What runs under ends_with_limn() is killed when Limn exits, and
when Limn is killed.
"""

import atexit
import contextlib
import os
import select
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from types import FrameType
from typing import TypeAlias, final

# Seconds the output of a group that is over - killed, or its leader ended - is still read before the pipes are closed
DRAIN_S = 5.0


def end_group(process: subprocess.Popen[str] | subprocess.Popen[bytes], drain_s: float = DRAIN_S) -> tuple[str, str]:
    """Kill the process group `process` leads (it was started with start_new_session=True) and reap it.

    Returns what it wrote to its piped stdout and stderr ("" for a stream not piped; the output of a process not in
    text mode as UTF-8, a byte that is not as U+FFFD), read for at most drain_s seconds after the kill; when a process
    outside the group still holds a pipe by then, the pipes are closed and ("", "") is returned. So is ("", "") when
    the output cut off by the kill cannot be decoded (a multibyte character split in text mode): the caller is ending
    the process for its own reason, which a decoding error must not hide. A group that already ended is reaped the
    same way. Never raises for the process's state or output."""
    with contextlib.suppress(OSError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        out, err = process.communicate(timeout=drain_s)
    except (subprocess.TimeoutExpired, ValueError):
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
        process.wait()
        return "", ""
    return _as_text(out), _as_text(err)


def _as_text(output: str | bytes | None) -> str:
    """One stream's output as end_group returns it."""
    match output:
        case bytes():
            return output.decode("utf-8", "replace")
        case str():
            return output
        case None:
            return ""


_running: set[subprocess.Popen[str]] = set()  # the leaders of the groups that ends_with_limn() holds now
_starting = threading.RLock()  # held from before a group starts until _running has it, and for good once Limn exits


@contextlib.contextmanager
def signals_later(patience: float | None = None) -> Generator[None]:
    """In the main thread, which is where Python answers signals, keep Ctrl+C, SIGTERM and SIGHUP until the body has
    ended, and answer them then. With patience, for a body that may take long, a signal is answered at once when it
    comes again, and that many seconds after the first one came (SIGALRM tells).
    Elsewhere, and for a signal that has no Python handler, nothing changes."""
    came: list[int] = []
    handlers: dict[signal.Signals, Callable[[int, FrameType | None], object] | int | None] = {}

    def give_back() -> None:
        """Give the signals back to their handlers, with no alarm left that nobody would hear."""
        if signal.SIGALRM in handlers:
            signal.setitimer(signal.ITIMER_REAL, 0)
        for name, handler in handlers.items():
            signal.signal(name, handler)

    def answer(number: int) -> None:
        """Answer the signal now, and with it whatever came before."""
        came.clear()
        give_back()
        signal.raise_signal(number)

    def keep(number: int, _frame: FrameType | None) -> None:
        """Note the signal, and with patience start to count at the first one or answer the second."""
        came.append(number)
        if patience is None:
            return
        if came.count(number) > 1:
            answer(number)
        elif len(came) == 1:
            signal.setitimer(signal.ITIMER_REAL, patience)

    def too_long(_number: int, _frame: FrameType | None) -> None:
        """Answer the signal that has waited for as long as the patience lasts."""
        if came:
            answer(came[0])

    try:
        if threading.current_thread() is threading.main_thread():
            for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                if callable(signal.getsignal(name)):
                    handlers[name] = signal.signal(name, keep)
            if patience is not None:
                handlers[signal.SIGALRM] = signal.signal(signal.SIGALRM, too_long)
        yield
    finally:
        give_back()
        for number in came:
            signal.raise_signal(number)


# A shell that hears nothing until its input ends. The input is a pipe that only Limn holds: a line on it says that the
# group needs no watching any more, and its end without one that Limn is gone.
OUTLIVED = 'read -r _ || kill -9 "-$1"'


@contextlib.contextmanager
def _outlived(group: int) -> Generator[None]:
    """While the body runs, a process of its own kills the process group `group` as soon as Limn is gone without having
    ended it: killed, or out of memory. Where no shell can be started the body runs all the same, unwatched."""
    try:
        watch = subprocess.Popen(
            ["/bin/sh", "-c", OUTLIVED, "limn-watch", str(group)],
            cwd="/",
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        yield
        return
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            watch.communicate(b"\n")


@contextlib.contextmanager
def ends_with_limn(start: Callable[[], subprocess.Popen[str]]) -> Generator[subprocess.Popen[str]]:
    """The process that `start` starts as the leader of its own group. While the body runs, the group does not outlive
    Limn: it is killed when an exception leaves the body (Ctrl+C in the main thread) and when Limn exits (end_running).
    That holds from the moment it runs: what ends Limn while `start` is still at work waits until it is done. After a
    SIGKILL of Limn itself, _outlived ends the group. An error of `start` is raised as it is."""
    with _starting, signals_later():
        process = start()
        _running.add(process)
    try:
        with _outlived(process.pid):
            yield process
    except BaseException:
        end_group(process)
        raise
    finally:
        _running.discard(process)


@atexit.register
def end_running() -> None:
    """Kill every group held by ends_with_limn() whose leader still runs, for a Limn that is about to exit: from now on
    no other thread starts one. Waits for one that is starting, at most DRAIN_S, and for nothing else; nobody is left to
    read their output."""
    _starting.acquire(timeout=DRAIN_S)
    for process in list(_running):
        if process.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)


OUTPUT_END = 4 * 1024 * 1024  # bytes kept of each end of a build's output; an ordinary one is shorter
INTERRUPT_S = 2.0  # seconds a command that is being ended gets to say where it stood
ASK_EVERY_S = 1.0  # seconds between two questions whether a running command is to be ended before its time

# Whether to end a running command now, given for how many seconds it has got nowhere (_Output.still_s).
GiveUp: TypeAlias = Callable[[float], bool]


def _patient(_still_s: float) -> bool:
    """The GiveUp of a command that has all its time."""
    return False


@final
class _Output:
    """What a command prints, as it arrives. A manuscript stuck in a printing loop writes many MB a second until the
    time limit, so only the first and the last OUTPUT_END bytes are kept."""

    def __init__(self) -> None:
        """Nothing printed yet."""
        self._head = bytearray()
        self._tail = bytearray()
        self._size = 0
        self._got_on = time.monotonic()

    def add(self, data: bytes) -> None:
        """Take what was printed next."""
        self._size += len(data)
        if self._size <= 2 * OUTPUT_END:
            self._got_on = time.monotonic()
        room = OUTPUT_END - len(self._head)
        self._head += data[:room]
        self._tail += data[room:]
        if len(self._tail) > 2 * OUTPUT_END:
            del self._tail[:-OUTPUT_END]

    def still_s(self) -> float:
        """For how many seconds the command has got nowhere: since it last printed something, or since it had printed
        more than any ordinary one does. Endless printing is no more of a sign of progress than silence."""
        return time.monotonic() - self._got_on

    def _drain(self, process: subprocess.Popen[str], deadline: float, give_up: GiveUp) -> bool:
        """Take what process prints on its piped stdout until the pipe closes, or until DRAIN_S after process itself has
        ended: what it started and left behind can hold the pipe for as long as it likes. Whether one of the two came,
        or process at least had ended, before the deadline and before give_up, asked every ASK_EVERY_S, said to end
        it."""
        assert process.stdout is not None, "stdout is piped"
        source = process.stdout.fileno()
        ready = select.poll()  # select() fails on a descriptor past 1023, which a long-lived server may hold
        ready.register(source, select.POLLIN)
        ask_at = time.monotonic() + ASK_EVERY_S
        while (now := time.monotonic()) < deadline:
            if now >= ask_at:
                if process.poll() is not None:  # over, so no time limit and no give_up applies any more
                    return self._drain_rest(source, ready, now + DRAIN_S)
                if give_up(self.still_s()):
                    return False
                ask_at = time.monotonic() + ASK_EVERY_S
            if ready.poll(max(0.0, min(deadline, ask_at) - now) * 1000):
                data = os.read(source, 1 << 16)
                if not data:
                    return True
                self.add(data)
        return process.poll() is not None

    def _drain_rest(self, source: int, ready: select.poll, deadline: float) -> bool:
        """Take what is still written to source, the output of a process that has ended, until it closes or the deadline
        passes. True: the process was in time either way."""
        while (now := time.monotonic()) < deadline:
            if ready.poll((deadline - now) * 1000):
                data = os.read(source, 1 << 16)
                if not data:
                    break
                self.add(data)
        return True

    def read(self, process: subprocess.Popen[str], timeout: float, give_up: GiveUp) -> bool:
        """Take all that process prints on its piped stdout until process has ended and the pipe has closed (_drain says
        how long a pipe held by others is read). Whether process ended within timeout seconds, and before give_up said to
        end it. When not, the process group has been interrupted, as Ctrl+C does, and had INTERRUPT_S to print what it
        has to say to that; the caller ends it."""
        deadline = time.monotonic() + timeout
        if self._drain(process, deadline, give_up):
            try:
                process.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                return False
            return True
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGINT)
        self._drain(process, time.monotonic() + INTERRUPT_S, _patient)
        return False

    def text(self) -> str:
        """What is kept of it, a line telling of the bytes dropped between the two ends when there are any. Bytes that are
        not UTF-8 are replaced, and every line end reads as a line feed."""
        tail = self._tail[-OUTPUT_END:]
        dropped = self._size - len(self._head) - len(tail)
        gap = ("\n[… %d바이트를 줄였습니다 …]\n" % dropped).encode() if dropped else b""
        text = (self._head + gap + tail).decode("utf-8", "replace")
        return text.replace("\r\n", "\n").replace("\r", "\n")


def run_logged(
    cmd: list[str],
    cwd: Path,
    timeout: int,
    *,
    env: Mapping[str, str] | None = None,
    stdin: int | None = None,
    give_up: GiveUp = _patient,
) -> tuple[int | None, str, bool]:
    """Runs the whole process group, and ends the whole group on timeout (including pdflatex spawned by latexmk): first
    an interrupt, to which TeX answers by writing the log it still holds and naming the line it is at, then a kill. The
    output left after the kill is read for a bounded time only (end_group), so a process that
    left the group cannot hold the build open. The group ends with the server too (ends_with_limn). give_up can end it
    the same way before its time; whoever passes it knows that it did, and the answer is that of a timeout.

    The command is over when the process started here has ended: what it left running, a preview server or a browser say,
    neither keeps the answer waiting for more than DRAIN_S nor turns it into a timeout, and is killed with the rest of
    the group. Only a process in a session of its own goes on.

    env is the process's environment (None: the server's own, as latexmk gets it) and stdin its standard input (None:
    inherited; subprocess.DEVNULL closes it, as a figure document's build command gets it; subprocess.PIPE keeps it open
    and empty until the command is over or Limn is gone). Returns (returncode or
    None, combined output, timed out); of a long output the two ends are kept (_Output). A program that is not there
    answers None and a sentence; any other failure to start it (no permission, not an executable format) raises
    OSError."""
    output = _Output()
    try:
        with ends_with_limn(
            lambda: subprocess.Popen(
                cmd,
                cwd=str(cwd),
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
                env=env,
            )
        ) as p:
            ended = output.read(p, timeout, give_up)
    except FileNotFoundError:
        return None, "%s 를 찾지 못했습니다." % cmd[0], False
    if ended:
        for pipe in (p.stdin, p.stdout):
            if pipe is not None:
                pipe.close()
        with contextlib.suppress(OSError):  # as a rule nobody is left in the group
            os.killpg(p.pid, signal.SIGKILL)
        return p.returncode, output.text(), False
    rest, _ = end_group(p)
    output.add(rest.encode("utf-8"))
    return None, output.text() + "\n[시간 초과 %d초 — 빌드를 중단했습니다]" % timeout, True
