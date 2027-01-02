"""Where a pinned file went that is no longer there (docs/adr/0096-a-pin-whose-file-is-gone.md, docs/handbook/domain.md).

The upkeep run asks (look) before it takes the pin lock, with every file the open line pins stand on; the re-sync reads
the answers (whereabouts) under the lock and never searches itself. A file is looked for in two places:

1. git: a rename in the working tree (a staged `git mv`) or in the commit that removed the file, followed on while the
   new name is gone too.
2. The text the file last had, which this run keeps for its re-sync (limn.pins.location.copies_store): the one file of
   the document that holds it (missing_rules.holder) and appeared since the pinned file was last seen. A copy that stood
   beside the file before is another file, not the place it went to.

git is only read, no file is written, and nothing is kept past the run.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import final

from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.missing_rules import Gone, MovedTo, Text, Whereabouts, holder
from limn.platform.files import (
    BadPath,
    ManuscriptFile,
    ManuscriptReadError,
    NotAFile,
    OutsideTree,
    dot_named,
    file_in_tree,
)
from limn.platform.git import read_git
from limn.platform.text import same_name

AGAIN_S = 50.0  # a missing file is looked for again after this long: every periodic pass, not every edit's
GIT_S = 5.0  # one git call
HOPS = 8  # renames followed one after another
CANDIDATES = 200  # files compared by their text; past it the answer would be a guess about the rest
FILE_BYTES = 4 * 2**20
CLOCK_SLACK_S = 2.0  # a file system may stamp a file a little before this process's clock
_RENAMES = ("--name-status", "-z", "-M80%", "--diff-filter=R", "--no-ext-diff")


@dataclass(frozen=True)
class PinnedFile:
    """A file an open line pin stands on, and where the pin could follow it to."""

    path: Path  # below root, there or not
    root: Path  # the manuscript folder
    state: Path  # the state folder, never part of the manuscript
    folder: Path  # the pin's document's folder: a pin never leaves it
    only: Path | None  # the one file a document of a single file has, None for one that reads several
    synced_at: float | None  # the version of the file the pin's lines were last matched on


_Key = tuple[Path, Path]  # the file and the document's folder


@final
class MissingFiles:
    """What one run knows of the pinned files that are gone. look() runs on the upkeep thread alone; whereabouts() may
    be asked from any thread, and sees the answers of one whole look."""

    def __init__(
        self,
        copies: Callable[[], SyncedCopies],
        skipped: Collection[str] = (),
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
    ) -> None:
        """Nothing looked for yet. copies are the texts the re-sync keeps; skipped names folders of generated files,
        which no pinned file goes to; clock paces the searches and now is compared with file times."""
        self._copies = copies
        self._skipped = skipped
        self._clock = clock
        self._now = now
        self._started = now()
        self._seen: dict[Path, float] = {}  # when each file was last there
        self._texts: dict[_Key, Text] = {}  # what a missing file last held
        self._looked: dict[_Key, float] = {}
        self._answers: dict[_Key, Whereabouts] = {}

    def whereabouts(self, path: Path, folder: Path) -> Whereabouts | None:
        """What the last look found out about path for a document whose folder is folder; None when it was there then,
        or was not asked about."""
        return self._answers.get((path, folder))

    def look(self, files: Iterable[PinnedFile]) -> None:
        """Look for each of files that is not there, unless that was done less than AGAIN_S ago. A manuscript folder
        that is not there or holds nothing (a drive that is not mounted) says nothing about its files. What was known
        of a file no longer in files is dropped."""
        answers: dict[_Key, Whereabouts] = {}
        seen: dict[Path, float] = {}
        texts: dict[_Key, Text] = {}
        looked: dict[_Key, float] = {}
        now = self._now()
        for file in files:
            key = (file.path, file.folder)
            if file.path.exists():
                seen[file.path] = now
                continue
            seen[file.path] = self._seen.get(file.path, self._started)
            text = texts.get(key) or self._texts.get(key) or self._copies().get(str(file.path), file.synced_at)
            if text is not None:
                texts[key] = text
            if key in answers or not _holds_something(file.root):
                continue
            last = self._looked.get(key)
            if last is not None and self._clock() - last < AGAIN_S:
                looked[key], answers[key] = last, self._answers[key]
                continue
            looked[key] = self._clock()
            answers[key] = self._search(file, text, seen[file.path])
        self._seen, self._texts, self._looked, self._answers = seen, texts, looked, answers

    def _search(self, file: PinnedFile, text: Text | None, seen: float) -> Whereabouts:
        """Where file went: as git names it, else as its text tells."""
        renamed = _renamed(file)
        if renamed is not None:
            return MovedTo(renamed)
        if text is None:
            return Gone()
        others: dict[Path, Text] = {}
        for path in self._appeared(file, seen - CLOCK_SLACK_S):
            if len(others) >= CANDIDATES:
                return Gone()
            lines = _lines(file, path)
            if lines is not None:
                others[path] = lines
        return holder(text, others)

    def _appeared(self, file: PinnedFile, since: float) -> Iterator[Path]:
        """The files file could have become that came to their place since then: of its suffix, in the document's folder
        and under no dot-named or skipped one. A rename or a new file sets the time a system keeps for a change of the
        entry (st_ctime); a name that is a link is none."""
        for at, folders, names in os.walk(file.folder):
            folders[:] = [name for name in folders if not dot_named(name) and name not in self._skipped]
            for name in names:
                path = Path(at, name)
                if path.suffix.lower() != file.path.suffix.lower():
                    continue
                try:
                    stat = path.lstat()
                except OSError:
                    continue
                if not path.is_symlink() and stat.st_ctime >= since and stat.st_size <= FILE_BYTES:
                    yield path


def _holds_something(folder: Path) -> bool:
    """Whether folder can be listed and has an entry."""
    try:
        with os.scandir(folder) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def _checked(file: PinnedFile, path: Path) -> ManuscriptFile | None:
    """path as a file the pin's document can have a pin on: in the manuscript tree, inside the document's folder, the
    document's one file when it has one, and of the kind the missing file was. None otherwise."""
    match file_in_tree(str(path), file.root, file.state):
        case ManuscriptFile() as found:
            held = found.path.is_relative_to(file.folder) and file.only in (None, found.path)
            return found if held and found.path.suffix.lower() == file.path.suffix.lower() else None
        case BadPath() | OutsideTree() | NotAFile():
            return None


def _lines(file: PinnedFile, path: Path) -> Text | None:
    """The lines of path, or None when the pin could not be there or it cannot be read."""
    found = _checked(file, path)
    if found is None:
        return None
    try:
        return found.snapshot_checked()[0]
    except (ManuscriptReadError, OSError):
        return None


def _git(root: Path, *args: str) -> str | None:
    """What a git command that only reads says in root, None when it fails."""
    code, out, _err = read_git(["-c", "core.quotepath=off", *args], root, GIT_S)
    return out if code == 0 else None


def _new_name(listed: str | None, old: str) -> str | None:
    """The new name of old in a `--name-status -z` list of renames (status, old, new, ...), None when it has none."""
    fields = (listed or "").split("\0")
    renames = zip(fields[1::3], fields[2::3], strict=False)
    return next((new for was, new in renames if same_name(was, old)), None)


def _renamed(file: PinnedFile) -> Path | None:
    """The file git says file is now, or None: outside a repository, never committed, deleted, or renamed to a place the
    pin could not follow it to. A rename is git's own finding at 80 % likeness (_RENAMES), in the working tree when the
    last commit still has the file, else in the newest commit that removed it."""
    prefix = _git(file.root, "rev-parse", "--show-prefix")
    if prefix is None:
        return None
    prefix = prefix.removesuffix("\n")
    name = prefix + file.path.relative_to(file.root).as_posix()
    for _ in range(HOPS):
        if _git(file.root, "cat-file", "-e", "HEAD:" + name) is not None:
            new = _new_name(_git(file.root, "diff", *_RENAMES, "HEAD"), name)
        else:
            removed = _git(
                file.root, "log", "-1", "--format=%H", "--no-renames", "--diff-filter=D", "--", ":(top,literal)" + name
            )
            if removed is None or not removed.strip():
                return None
            new = _new_name(
                _git(file.root, "diff-tree", "-r", "--root", "--no-commit-id", *_RENAMES, removed.strip()), name
            )
        if new is None or not new.startswith(prefix):
            return None
        path = file.root / new[len(prefix) :]
        if path.exists():
            found = _checked(file, path)
            return None if found is None else found.path
        name = new
    return None
