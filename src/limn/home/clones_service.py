"""Which repositories a folder of this machine is a clone of (docs/handbook/home.md, §논문을 볼 수 있는 사람): a paper of
the folder and one fetched from GitHub may show the same files."""

import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from limn.platform.git import read_git

GOOD_FOR = 10.0  # seconds an answer holds: the lists ask for one folder many times over
PATIENCE = 5.0
CLONES_MOST = 5  # clones of clones on this machine that are followed
_ADDRESS = re.compile(r"(?:^|[/:])([^/:\s]+)/([^/:\s]+?)(?:\.git)?/*$")
_RAW = ("config", "--get-regexp", r"^remote\..*\.(url|pushurl)$")  # as written: an address may be rewritten on its way
_USED = ("remote", "-v")  # as git goes there, with url.<base>.insteadOf


def named_in(address: str) -> str | None:
    """owner/name at the end of a remote's address, in lower case. Wherever the address leads counts as that repository:
    ssh settings may give github.com another name, and one too many only closes a paper."""
    found = _ADDRESS.search(address.strip())
    return None if found is None else ("%s/%s" % (found[1], found[2])).lower()


def _git_folder(folder: Path) -> Path | None:
    """What git reads for the clone around folder, or for the bare repository that folder is; None where there is none.
    Looked for here and named to git, which would pass over the clone of another account as if it were not there. An
    empty folder named .git is none to git either."""
    if _is_repository(folder):
        return folder
    places = (place / ".git" for place in (folder, *folder.parents))
    return next((place for place in places if place.is_file() or _is_repository(place)), None)


def _is_repository(folder: Path) -> bool:
    """Whether folder is what git keeps of a repository. One that cannot be looked into is taken for one."""
    try:
        (folder / "HEAD").stat()
        (folder / "objects").stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        pass
    return True


def _addresses(git_folder: Path) -> tuple[str, ...] | None:
    """The addresses of the clone's remotes, as they are written and as git uses them. None when git cannot say."""
    found: list[str] = []
    for asked in (_RAW, _USED):
        status, said, _ = read_git(["--git-dir", str(git_folder), *asked], git_folder.parent, PATIENCE)
        if status not in ((0, 1) if asked is _RAW else (0,)):  # 1 is how `config` says that there is none
            return None
        for line in said.splitlines():
            address = line.partition(" " if asked is _RAW else "\t")[2]
            found.append(address if asked is _RAW else address.rpartition(" (")[0])
    return tuple(found)


def _here(addresses: tuple[str, ...], top: Path) -> Iterator[Path]:
    """The folders of this machine among the addresses; top is the clone's own. git finds /srv/paper.git by /srv/paper
    too."""
    for address in addresses:
        path = unquote(address.removeprefix("file://")) if address.startswith("file://") else address
        if path.startswith(("/", "./", "../")):
            place = (top / path).resolve()
            yield place if place.exists() else place.with_name(place.name + ".git")


def repositories_at(folder: Path) -> frozenset[str] | None:
    """The repositories that the remotes of the clone around folder name, and those of a clone on this machine that it was
    cloned from; empty where there is no clone. None when that cannot be said, because git does not, the links go round in
    a circle or the clones are too many: nobody then knows whose files they are. Settings are looked at, and nothing in
    the clone is run."""
    try:
        return _followed(folder.resolve())
    except (OSError, RuntimeError, ValueError):  # a circle of links before Python 3.13, or a name that none can have
        return None


def _followed(folder: Path) -> frozenset[str] | None:
    """repositories_at of a folder without links."""
    waiting, seen, named = [folder], set[Path](), set[str]()
    while waiting:
        git_folder = _git_folder(waiting.pop())
        if git_folder is None or git_folder in seen:
            continue
        if len(seen) == CLONES_MOST:
            return None
        seen.add(git_folder)
        addresses = _addresses(git_folder)
        if addresses is None:
            return None
        named |= {one for one in map(named_in, addresses) if one is not None}
        waiting += _here(addresses, git_folder.parent if git_folder.name == ".git" else git_folder)
    return frozenset(named)


@dataclass
class Clones:
    """repositories_at, remembered for a moment. say takes a line for the log, once for a folder that cannot be read."""

    look: Callable[[Path], frozenset[str] | None] = repositories_at
    clock: Callable[[], float] = time.monotonic
    say: Callable[[str], None] = print
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _held: dict[Path, tuple[float, frozenset[str] | None]] = field(default_factory=dict)
    _told: set[Path] = field(default_factory=set)

    def at(self, folder: Path) -> frozenset[str] | None:
        """The repositories folder is a clone of, or None when git cannot say."""
        now = self.clock()
        with self._lock:
            until, found = self._held.get(folder, (now, None))
        if now < until:
            return found
        found = self.look(folder)
        then = self.clock()  # a slow answer holds as long as a quick one
        with self._lock:
            self._held = {one: held for one, held in self._held.items() if then < held[0]}
            self._held[folder] = (then + GOOD_FOR, found)
            news = found is None and folder not in self._told
            self._told = self._told | {folder} if found is None else self._told - {folder}
        if news:
            self.say(
                "git cannot say which repository %s is a clone of: who may not see a limited paper of it, or of"
                " another, finds no repository to add" % folder
            )
        return found
