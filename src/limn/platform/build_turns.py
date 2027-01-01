"""The builds that may run at once on a server of many papers (docs/handbook/build-sync.md §봉인한 빌드).

Each paper is served by a process of its own, and the processes share their turns through files in one folder. A build
that wants a turn puts a ticket at the end of the line: an empty file with the next number, which it keeps locked
(flock) for as long as it waits and builds. It builds once fewer papers than there are turns stand before it, so the
line moves in the order of asking and nobody waits for good. The system lets go of the locks of a process that ends,
however it ends, and whoever looks at the line next takes the ticket it left away.
"""

import contextlib
import fcntl
import os
import re
import secrets
import time
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from limn.platform.effects import require_writer

LOOK_S = 0.2  # seconds between two looks at the line
LINE_LOCK = "line.lock"  # held while the line is read or a ticket is added: never for longer than that
TICKET = re.compile(r"(\d{12})-([0-9a-f]{16})\.turn")


class BuildTurns:
    """One paper's share of a server's turns. A paper has one turn at a time, and those of its builds that wait for
    each other take no turn from another paper."""

    _folder: Path
    _count: int
    _paper: str

    def __init__(self, folder: Path, count: int) -> None:
        """Share `count` turns with every process that names the same folder and count. The folder is made when a build
        first wants a turn. Raises ValueError when there is no turn to share."""
        if count < 1:
            raise ValueError("a server needs at least one build turn, not %d" % count)
        self._folder = folder
        self._count = count
        self._paper = secrets.token_hex(8)

    @contextmanager
    def turn(self) -> Generator[None, None, None]:
        """Hold one turn: waits for it, without a limit, and gives it back at the end, as it gives up the place in the
        line when the wait is broken off by an exception. Raises OSError when the folder cannot be used."""
        require_writer()
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        ticket, fd = self._join()
        try:
            while not self._is_due(ticket):
                time.sleep(LOOK_S)
            yield
        finally:
            with contextlib.suppress(FileNotFoundError):
                ticket.unlink()
            os.close(fd)

    def busy(self) -> bool:
        """Whether any build waits or runs now."""
        if not self._folder.is_dir():
            return False
        with self._line() as line:
            return bool(line)

    @contextmanager
    def _line(self) -> Generator[list[Path], None, None]:
        """The tickets of the builds that wait or run, first come first, while no other process changes the line."""
        lock = os.open(self._folder / LINE_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            found = sorted(entry for entry in self._folder.iterdir() if TICKET.fullmatch(entry.name))
            yield [ticket for ticket in found if _is_kept(ticket)]
        finally:
            os.close(lock)

    def _join(self) -> tuple[Path, int]:
        """Add a ticket to the end of the line: its path, and the descriptor that keeps it locked."""
        with self._line() as line:
            last = int(line[-1].name.partition("-")[0]) if line else 0
            ticket = self._folder / ("%012d-%s.turn" % (last + 1, self._paper))
            fd = os.open(ticket, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except BaseException:
                os.close(fd)
                raise
            return ticket, fd

    def _is_due(self, ticket: Path) -> bool:
        """Whether the build that holds the ticket may run: none of its own paper stands before it, and fewer other
        papers than there are turns. A paper counts once, since its later tickets wait for its first. Papers before a
        ticket only ever become fewer, so a build that runs stays due."""
        with self._line() as line:
            before = {_paper_of(other) for other in line if other.name < ticket.name}
        return self._paper not in before and len(before) < self._count


def _paper_of(ticket: Path) -> str:
    """The paper whose build holds a ticket."""
    return ticket.stem.partition("-")[2]


def _is_kept(ticket: Path) -> bool:
    """Whether a build still holds the ticket; one that nobody holds is removed. Asked while the line is locked, so no
    ticket is met between its making and its lock."""
    try:
        fd = os.open(ticket, os.O_RDWR)
    except FileNotFoundError:  # given back since the folder was listed
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        ticket.unlink(missing_ok=True)
        return False
    finally:
        os.close(fd)


def no_turns() -> AbstractContextManager[None]:
    """The turn of a build on a server of one paper, which waits for nobody."""
    return contextlib.nullcontext()
