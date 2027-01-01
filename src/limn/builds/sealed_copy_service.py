"""The sealed build copy: a paper's own files and nothing else (docs/handbook/build-sync.md §봉인한 빌드).

A server that holds many papers and the keys to their repositories builds each in a container that sees the paper's
build copy alone, so what the copy holds is what the paper's code can read. The copy therefore has no repository (.git,
whose config may hold a key), and no link that leads out of the paper. It is made here and not by rsync, whether or not
that is installed: rsync copies a link as it is, and decides by name what it then opens.

What is read is what was checked. Every folder is held open and every name in it opened below that folder without
following a link, in the paper and in the copy, so a link put in the place of a checked file is refused and never read
through or written through. The paper's own folder is opened the same way where it is settled (hold_root). The copy is written by the paper's code as well, which may have left links of its own there.
"""

import contextlib
import errno
import os
import stat
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from limn.builds.source_list_queries import BUILD_EXCLUDE_DIRS
from limn.platform.files import folder_below, in_folder

DEPTH_MAX = 64  # folders in folders that are copied; each level holds two open folders of the whole server's
CHUNK = 1 << 20  # bytes copied between two looks at the clock
FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# O_NONBLOCK: a pipe put in the place of a listed file opens at once, and is then seen to be none
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
# What an open says of a name that was listed as something else: gone, a link now, or a folder no more.
CHANGED = frozenset((errno.ENOENT, errno.ELOOP, errno.ENOTDIR, errno.ENXIO))


def sealed_copy(src: Path, dest: Path, state: Path, keep: Sequence[str], seconds: float) -> list[str]:
    """Make dest the sealed copy of the folder src, and return the files and folders, below src, that were listed and
    then gone or something else when their turn came; the rest of the copy is whole then.

    Left out are every .git, in any letter case, the folders and files every build copy leaves out (BUILD_EXCLUDE_DIRS,
    *.synctex.gz, the state folder `state`), what is neither a file, a folder nor a link, and each link that leads
    nowhere, out of src or to something left out. Any other link becomes a relative one to the place its target has in
    the copy. keep are paths below dest (POSIX) that stay as they are when they are files.

    Raises OSError when a file cannot be read or written, and TimeoutError, which is one, past `seconds`."""
    until = time.monotonic() + seconds
    with folder_below(src, src) as source, _opened(dest, FOLDER_FLAGS) as copy:
        base = Path(os.path.realpath(src))
        closed = {_identity(os.fstat(copy))}
        with contextlib.suppress(FileNotFoundError):
            closed.add(_identity(os.stat(state)))
        work = _Copying(base, _inside(base, state), frozenset(closed), frozenset(keep), until)
        work.clear(copy, ())
        work.fill(source, copy, ())
    return work.gone


@contextmanager
def _opened(name: str | Path, flags: int, below: int | None = None) -> Generator[int, None, None]:
    """The descriptor of a file or folder, `name` being taken from the open folder `below`; closed afterwards. A file
    that the flags make is this account's alone."""
    fd = os.open(name, flags, 0o600, dir_fd=below)
    try:
        yield fd
    finally:
        os.close(fd)


def _identity(info: os.stat_result) -> tuple[int, int]:
    """What tells one folder from every other, by whatever name it was opened."""
    return info.st_dev, info.st_ino


def _inside(base: Path, state: Path) -> Callable[[Path], bool]:
    """Whether a path with its links resolved lies in the paper at base and not in the state folder. A state folder that
    holds the paper itself takes nothing away."""
    in_state = in_folder(state.resolve())
    holds_paper = in_state(base)

    def asked(path: Path) -> bool:
        """Does the path lie there?"""
        return path != base and path.is_relative_to(base) and (holds_paper or not in_state(path))

    return asked


def _skipped(name: str, folder: bool) -> bool:
    """Is this name one that no sealed copy takes? A folder that stands for a repository or a result of Limn's, or a
    file of the kind."""
    if name.casefold() == ".git":
        return True
    return name in BUILD_EXCLUDE_DIRS if folder else name.endswith(".synctex.gz")


@dataclass
class _Copying:
    """One pass of sealed_copy."""

    base: Path  # the paper's folder, links resolved
    inside: Callable[[Path], bool]  # is this path, links resolved, one of the paper's
    closed: frozenset[tuple[int, int]]  # the folders never entered: the state folder and the copy itself
    keep: frozenset[str]
    until: float  # on the steady clock
    gone: list[str] = field(default_factory=list)

    def clear(self, folder: int, at: tuple[str, ...]) -> None:
        """Remove everything in the open folder of the copy, `at` below its top, but the kept files and the folders that
        lead to them."""
        self._look_at_the_clock(at)
        os.fchmod(folder, 0o700)
        for name in os.listdir(folder):
            here = (*at, name)
            path = "/".join(here)
            mode = os.lstat(name, dir_fd=folder).st_mode
            if not stat.S_ISDIR(mode):
                if path not in self.keep or not stat.S_ISREG(mode):
                    os.unlink(name, dir_fd=folder)
                continue
            with _opened(name, FOLDER_FLAGS, folder) as below:
                self.clear(below, here)
                left = os.listdir(below)
            if not left:
                os.rmdir(name, dir_fd=folder)

    def fill(self, source: int, copy: int, at: tuple[str, ...]) -> None:
        """Copy what the open folder `source` of the paper holds into the open folder `copy`, `at` below the top."""
        self._look_at_the_clock(at)
        for name in sorted(os.listdir(source)):
            here = (*at, name)
            if "/".join(here) in self.keep:
                continue
            try:
                mode = os.lstat(name, dir_fd=source).st_mode
                if _skipped(name, stat.S_ISDIR(mode)):
                    continue
                if stat.S_ISDIR(mode):
                    self._folder(source, copy, here)
                elif stat.S_ISREG(mode):
                    self._file(source, copy, here)
                elif stat.S_ISLNK(mode):
                    self._link(copy, here)
            except (_Changed, FileNotFoundError):
                self.gone.append("/".join(here))
        _settle(copy, os.fstat(source), 0o700)

    def _folder(self, source: int, copy: int, here: tuple[str, ...]) -> None:
        """Copy one folder of the paper, unless it is the state folder or the copy itself."""
        with _unchanged(source, here[-1], FOLDER_FLAGS) as below:
            if _identity(os.fstat(below)) in self.closed:
                return
            with contextlib.suppress(FileExistsError):  # it leads to a kept file
                os.mkdir(here[-1], 0o700, dir_fd=copy)
            with _opened(here[-1], FOLDER_FLAGS, copy) as into:
                self.fill(below, into, here)

    def _file(self, source: int, copy: int, here: tuple[str, ...]) -> None:
        """Copy one file of the paper, with the times and the run permission it has."""
        with _unchanged(source, here[-1], READ_FLAGS) as read:
            info = os.fstat(read)
            if not stat.S_ISREG(info.st_mode):
                raise _Changed
            with _opened(here[-1], WRITE_FLAGS, copy) as written:
                while data := os.read(read, CHUNK):
                    self._look_at_the_clock(here)
                    left = memoryview(data)
                    while left:
                        left = left[os.write(written, left) :]
                _settle(written, info, 0o600)

    def _link(self, copy: int, here: tuple[str, ...]) -> None:
        """Make the link of the copy for one of the paper, when it leads to something the copy may hold. The paper is
        not read through it: the copy has its target by the target's own name. Raises _Changed when the name is a link no
        more: what it leads to is then itself."""
        try:
            target = Path(os.path.realpath(self.base.joinpath(*here), strict=True))
            folder = stat.S_ISDIR(os.lstat(target).st_mode)
        except OSError:
            return
        if target == self.base.joinpath(*here):
            raise _Changed
        if not self.inside(target):
            return
        *above, last = target.relative_to(self.base).parts
        if _skipped(last, folder) or any(_skipped(name, folder=True) for name in above):
            return
        os.symlink(os.path.relpath(target, self.base.joinpath(*here[:-1])), here[-1], dir_fd=copy)

    def _look_at_the_clock(self, at: tuple[str, ...]) -> None:
        """Raise TimeoutError when the copy took too long, and OSError when it went too deep."""
        if time.monotonic() > self.until:
            raise TimeoutError(errno.ETIMEDOUT, "the copy took too long", "/".join(at))
        if len(at) > DEPTH_MAX:
            raise OSError(errno.ELOOP, "folders nested too deep", "/".join(at))


class _Changed(Exception):
    """A name of the paper is not what it was listed as a moment ago."""


@contextmanager
def _unchanged(source: int, name: str, flags: int) -> Generator[int, None, None]:
    """A name of the open folder `source`, opened as what it was listed as. Raises _Changed when it is that no more."""
    try:
        fd = os.open(name, flags, dir_fd=source)
    except OSError as error:
        if error.errno in CHANGED:
            raise _Changed from error
        raise
    try:
        yield fd
    finally:
        os.close(fd)


def _settle(fd: int, info: os.stat_result, own: int) -> None:
    """Give a file or folder of the copy the modes of its original, with this account's own rights `own` added, and its
    times. Set-user-ID and its kind do not come along."""
    os.fchmod(fd, stat.S_IMODE(info.st_mode) & 0o777 | own)
    os.utime(fd, ns=(info.st_atime_ns, info.st_mtime_ns))
