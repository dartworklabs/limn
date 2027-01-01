"""Which repositories a folder of this machine is a clone of (docs/handbook/home.md, §논문을 볼 수 있는 사람): a paper of
the folder and one fetched from GitHub may show the same files."""

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from limn.platform.git import read_git

GOOD_FOR = 10.0  # seconds an answer holds: the list of manuscripts asks for every folder at once
PATIENCE = 5.0
_ADDRESS = re.compile(r"(?:^|[/:])([^/:\s]+)/([^/:\s]+?)(?:\.git)?/*$")


def named_in(address: str) -> str | None:
    """owner/name at the end of a remote's address, in lower case. Wherever the address leads counts as that repository:
    ssh settings may give github.com another name, and one too many only closes a paper."""
    found = _ADDRESS.search(address.strip())
    return None if found is None else ("%s/%s" % (found[1], found[2])).lower()


def repositories_at(folder: Path) -> frozenset[str]:
    """The repositories that the remotes of the clone around folder name; none where there is no clone. One of another
    account's is read too: its settings are looked at, and nothing in it is run."""
    asked = ["-c", "safe.directory=*", "config", "--get-regexp", r"^remote\..*\.(url|pushurl)$"]
    _, said, _ = read_git(asked, folder, PATIENCE)
    named = (named_in(line.partition(" ")[2]) for line in said.splitlines())
    return frozenset(one for one in named if one is not None)


@dataclass
class Clones:
    """repositories_at, remembered for a moment."""

    look: Callable[[Path], frozenset[str]] = repositories_at
    clock: Callable[[], float] = time.monotonic
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _held: dict[Path, tuple[float, frozenset[str]]] = field(default_factory=dict)

    def at(self, folder: Path) -> frozenset[str]:
        """The repositories folder is a clone of."""
        now = self.clock()
        with self._lock:
            until, found = self._held.get(folder, (0.0, frozenset[str]()))
        if now < until:
            return found
        found = self.look(folder)
        with self._lock:
            self._held = {one: held for one, held in self._held.items() if now < held[0]}
            self._held[folder] = (now + GOOD_FOR, found)
        return found
