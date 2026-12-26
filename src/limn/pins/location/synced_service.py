"""The version of a file its pins were last matched on, taken from git when this run did not keep it
(docs/handbook/domain.md §줄 번호 재동기화).

The re-sync follows an edit by a line diff from that version (limn.pins.location.copies_store). A run that has just
started has none, and the manuscript may have been edited while no server ran. Most such versions are commits. The upkeep
asks (recall) before it takes the pin lock: for each file that changed since its pins were matched, the commits of the
file around that moment are read, and the one its pins stand on (synced_rules.version_matched) is put with the copies.

git is only read, and no file is written.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.synced_rules import Stood, Text, version_matched
from limn.platform.files import text_lines
from limn.platform.git import read_git
from limn.platform.paragraph_parts import holds_paragraphs

GIT_S = 5.0  # one git call
RECALL_S = 10.0  # all files of one pass: a server that starts waits for it
AROUND = 2  # commits of the file read before the moment, and as many after it
BLOB_CHARS = 4 * 2**20  # what a copy may hold (copies_store.VERSION_CHARS)


@dataclass(frozen=True)
class MatchedPin:
    """An open line pin that is not lost: its file, the mtime that file had when the pin was matched, and its place."""

    path: Path  # below root, there or not
    root: Path  # the manuscript folder
    synced_at: float
    stood: Stood


def recall(pins: Iterable[MatchedPin], copies: SyncedCopies, clock: Callable[[], float] = time.monotonic) -> None:
    """Put into copies the version each of pins was matched on, for a file that changed since and whose version is not
    kept, when a commit tells it. Pins of one file matched at one moment are answered together. Past RECALL_S no more
    are looked for: their pins are found by their anchors, as without git."""
    moments: dict[tuple[Path, Path, float], list[Stood]] = {}
    for pin in pins:
        moments.setdefault((pin.root, pin.path, pin.synced_at), []).append(pin.stood)
    until = clock() + RECALL_S
    for (root, path, synced_at), stood in moments.items():
        if clock() >= until:
            return
        if holds_paragraphs(path) or _mtime(path) == synced_at or copies.get(str(path), synced_at) is not None:
            continue
        text = version_matched(_versions(root, path, synced_at), stood)
        if text is not None:
            copies.put(str(path), synced_at, text)


def _mtime(path: Path) -> float | None:
    """When path was last written, None when it is not there."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _versions(root: Path, path: Path, at: float) -> list[Text]:
    """The file's text in its last commits up to the moment at, the newest first, then in the first commits after it. A
    file checked out has the time of the checkout, after its commit; one edited in place has a time before its commit."""
    prefix = _git(root, "rev-parse", "--show-prefix")
    if prefix is None:
        return []
    name = prefix.removesuffix("\n") + path.relative_to(root).as_posix()
    log = ("log", "--format=%H", "--no-renames", "--diff-filter=AM")
    here = ("--", ":(top,literal)" + name)
    before = _git(root, *log, "-%d" % AROUND, "--until=@%d" % int(at), *here) or ""
    after = _git(root, *log, "--since=@%d" % (int(at) + 1), *here) or ""
    texts: dict[str, None] = {}  # each text once, in order
    for commit in (*before.split(), *after.split()[: -AROUND - 1 : -1]):
        blob = _git(root, "cat-file", "blob", "%s:%s" % (commit, name))
        if blob is not None and len(blob) <= BLOB_CHARS:
            texts.setdefault(blob)
    read = (text_lines(path, blob.encode("utf-8", "surrogateescape")) for blob in texts)
    return [lines for lines in read if lines is not None]


def _git(root: Path, *args: str) -> str | None:
    """What a git command that only reads says in root, None when it fails."""
    code, out, _err = read_git(args, root, GIT_S)
    return out if code == 0 else None
