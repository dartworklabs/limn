"""A disk that forgets: what a loss of power, a kill or a failing call at every point of an operation leaves behind.

Disk watches the calls that make a file last (os.fsync) and those that change names (os.replace, os.rename, os.link,
os.unlink) below one folder while an operation runs. A file's content lasts from its fsync on. A name lasts once the
folder that holds it was flushed, and until then each change of a name may be on the disk or not, in any order but that
of the changes of one name. This is what POSIX promises and less than ext4 or XFS keep (ALICE, OSDI 2014). states()
gives every folder that a loss of power can leave at every point; the ones with every change in them are what a killed
process leaves. A name of a temporary file is left out: nothing reads one (limn.platform.files.unfinished_writes).
"""

import errno
import itertools
import os
import sys
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from limn.platform.files import UNFINISHED_FILE_RE, WORKING_FOLDER_RE

if sys.platform == "darwin":
    import fcntl

Tree = dict[str, bytes]  # the files of a folder by their path in it


def tree_of(root: Path) -> Tree:
    """Every regular file below root with its content, without the temporary ones."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and not _temporary(path.relative_to(root))
    }


def lay_out(tree: Tree, root: Path) -> None:
    """Make the files of tree below root, which has none of them yet."""
    for name, content in tree.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def _temporary(name: Path) -> bool:
    """Whether name is one that only a running write uses."""
    return any(UNFINISHED_FILE_RE.fullmatch(part) or WORKING_FOLDER_RE.fullmatch(part) for part in name.parts)


def _path_of(descriptor: int) -> Path:
    """The real path of the open file or folder: Linux has it in /proc, macOS answers F_GETPATH."""
    if sys.platform == "darwin":
        answer = fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024))
        return Path(unicodedata.normalize("NFC", os.fsdecode(answer.split(b"\0", 1)[0])))
    return Path(os.readlink("/proc/self/fd/%d" % descriptor))


@dataclass(frozen=True)
class Change:
    """One change of names that the disk may still lose: name has content now (None: it is gone), and the name it came
    from, if that was a real one, is gone."""

    name: str
    content: bytes | None
    source: str | None = None

    def names(self) -> set[str]:
        """The names this change touches."""
        return {self.name} | ({self.source} if self.source else set())

    def apply(self, tree: Tree) -> None:
        """Make this change in tree."""
        if self.source:
            tree.pop(self.source, None)
        if self.content is None:
            tree.pop(self.name, None)
        else:
            tree[self.name] = self.content


class Disk:
    """The watched folder root; watching() runs the operation. fail=(n, code) makes the n-th watched call fail with that
    errno, and failed then says which kind of call it was: file, folder or name."""

    def __init__(self, root: Path, fail: tuple[int, int] | None = None):
        """Everything below root now is on the disk."""
        self.root, self.fail, self.failed, self.calls = root, fail, "", 0
        self.lasting = tree_of(root)
        self.waiting: list[Change] = []
        self.flushed: dict[int, bytes] = {}
        self.moments: list[tuple[Tree, tuple[Change, ...]]] = []
        self._note()

    def _note(self) -> None:
        """Keep the moment after a watched call."""
        self.moments.append((dict(self.lasting), tuple(self.waiting)))

    def _name(self, path: object) -> str | None:
        """path below root, or None for a path elsewhere."""
        given = Path(os.path.abspath(os.fsdecode(path)))  # type: ignore[arg-type]
        return self._below(given.parent.resolve() / given.name)

    def _below(self, path: Path) -> str | None:
        """The name below root of a path whose folder is spelled without links, as macOS spells none of its temporary
        ones; None for a path elsewhere."""
        root = self.root.resolve()
        return str(path.relative_to(root)) if path.is_relative_to(root) else None

    def _call(self, kind: str) -> None:
        """Count one watched call of this kind; the one to fail raises."""
        self.calls += 1
        if self.fail is not None and self.calls - 1 == self.fail[0]:
            self.failed = kind
            raise OSError(self.fail[1], os.strerror(self.fail[1]))

    def _flush(self, descriptor: int) -> None:
        """Stand in for os.fsync: the content of a file lasts now, or the names in a folder do."""
        path = _path_of(descriptor)
        name = self._below(path)
        if name is None:
            return
        if path.is_dir():
            self._call("folder")
            mine = [c for c in self.waiting if Path(c.name).parent == Path(name)]
            for change in mine:
                change.apply(self.lasting)
            self.waiting = [c for c in self.waiting if c not in mine]
        else:
            self._call("file")
            content = path.read_bytes()
            self.flushed[path.stat().st_ino] = content
            if name in self.lasting:
                self.lasting[name] = content
            elif not _temporary(Path(name)):
                self.waiting.append(Change(name, content))
        self._note()

    def _moves(self, real: Callable[..., None], keeps_source: bool) -> Callable[..., None]:
        """Stand in for os.replace, os.rename or os.link."""

        def move(source: object, target: object, **how: object) -> None:
            """Move or link a file, and keep the change of names. A file that was not flushed is empty after a loss."""
            name, came_from = self._name(target), self._name(source)
            if name is None or _temporary(Path(name)):
                return real(source, target, **how)
            self._call("name")
            real(source, target, **how)
            path = self.root / name
            assert path.is_file(), "only files are watched"
            content = path.read_bytes()
            lasts = self.flushed.get(path.stat().st_ino) == content or came_from in self.lasting
            real_source = came_from if came_from and not keeps_source and not _temporary(Path(came_from)) else None
            self.waiting.append(Change(name, content if lasts else b"", real_source))
            self._note()

        return move

    def _unlink(self, real: Callable[..., None]) -> Callable[..., None]:
        """Stand in for os.unlink."""

        def unlink(path: object, **how: object) -> None:
            """Remove a name, and keep that change."""
            name = None if how.get("dir_fd") is not None else self._name(path)
            if name is None or _temporary(Path(name)) or not os.path.lexists(self.root / name):
                return real(path, **how)
            self._call("name")
            real(path, **how)
            self.waiting.append(Change(name, None))
            self._note()

        return unlink

    @contextmanager
    def watching(self) -> Iterator["Disk"]:
        """Watch the calls of this process. The flushes themselves are left out: the model says what they mean. The
        methods of Path are led through os here, because those of Python 3.10 kept its functions when pathlib was
        loaded and would pass the watch by."""

        def unlink(path: Path, missing_ok: bool = False) -> None:
            """Path.unlink, by the os.unlink of now."""
            with suppress(FileNotFoundError) if missing_ok else nullcontext():
                os.unlink(path)

        def moved(name: str) -> Callable[[Path, object], Path]:
            """Path.replace or Path.rename, by the function of os of now."""

            def move(path: Path, target: object) -> Path:
                """Move path, and answer where it is."""
                getattr(os, name)(path, target)
                return Path(target)  # type: ignore[arg-type]

            return move

        with (
            mock.patch.object(Path, "unlink", unlink),
            mock.patch.object(Path, "replace", moved("replace")),
            mock.patch.object(Path, "rename", moved("rename")),
            mock.patch.object(os, "fsync", self._flush),
            mock.patch.object(os, "replace", self._moves(os.replace, False)),
            mock.patch.object(os, "rename", self._moves(os.rename, False)),
            mock.patch.object(os, "link", self._moves(os.link, True)),
            mock.patch.object(os, "unlink", self._unlink(os.unlink)),
        ):
            yield self

    def states(self) -> Iterator[tuple[bool, Tree]]:
        """(whether the operation had ended, the files) for every folder a loss of power can leave, each one once."""
        seen = set()
        last = len(self.moments) - 1
        for number, (lasting, waiting) in enumerate(self.moments):
            for count in range(len(waiting) + 1):
                for kept in itertools.combinations(range(len(waiting)), count):
                    if not _in_order(waiting, kept):
                        continue
                    tree = dict(lasting)
                    for index in kept:
                        waiting[index].apply(tree)
                    key = (number == last, frozenset(tree.items()))
                    if key not in seen:
                        seen.add(key)
                        yield number == last, tree


def _in_order(waiting: tuple[Change, ...], kept: tuple[int, ...]) -> bool:
    """Whether kept has, for each of its changes, every earlier change of the same names."""
    return all(
        earlier in kept or not (waiting[earlier].names() & waiting[later].names())
        for later in kept
        for earlier in range(later)
    )


class Flushes:
    """Which files and folders were flushed (os.fsync) as they are now, for a step that must come after it."""

    def __init__(self):
        """Nothing was flushed yet."""
        self.seen: dict[int, object] = {}

    @staticmethod
    def _look(path: Path) -> object:
        """What a flush of path keeps: the bytes of a file, the names in a folder."""
        return sorted(os.listdir(path)) if path.is_dir() else path.read_bytes()

    def _flush(self, descriptor: int) -> None:
        """Stand in for os.fsync."""
        path = _path_of(descriptor)
        self.seen[os.fstat(descriptor).st_ino] = self._look(path)

    @contextmanager
    def watching(self) -> Iterator["Flushes"]:
        """Watch the flushes of this process."""
        with mock.patch.object(os, "fsync", self._flush):
            yield self

    def missing(self, *paths: Path) -> list[str]:
        """The names of those of paths, and of everything below a folder among them, that a loss of power could take."""
        every = [entry for path in paths for entry in (path, *(path.rglob("*") if path.is_dir() else ()))]
        return [
            entry.name
            for entry in every
            if not entry.is_symlink() and self.seen.get(entry.stat().st_ino) != self._look(entry)
        ]


REFUSALS = (errno.ENOSPC, errno.EIO)  # a full disk, a failing one
