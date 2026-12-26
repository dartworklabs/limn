"""The version of a file its pins were last matched on, taken from a build or from git when this run did not keep it
(docs/handbook/domain.md §줄 번호 재동기화).

The re-sync follows an edit by a line diff from that version (limn.pins.location.copies_store). A run that has just
started has none, and the manuscript may have been edited while no server ran. The upkeep asks (recall) before it takes
the pin lock, for each file that changed since its pins were matched. A build keeps the lines it read: when it read the
manuscript as it was saved at the pins' moment, those are the version. Else the kept builds and the commits of the file
around that moment are looked at, and the version its pins stand on (synced_rules.version_matched) is taken, one of a later
moment first. Had the server run, it would have matched the pins on that one too, and what an earlier one holds may have
changed around them before that moment. It is put with the copies.

Builds and git are only read, and no file is written.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.synced_rules import Stood, Text, stands_on, version_matched
from limn.pins.needs import VersionBuilt
from limn.platform.files import text_lines
from limn.platform.git import read_git
from limn.platform.paragraph_parts import Unreadable, holds_paragraphs
from limn.platform.paragraphs import paragraph_lines

GIT_S = 5.0  # one git call
RECALL_S = 10.0  # all files of one pass: a server that starts waits for it
AROUND = 2  # commits of the file read before the moment, and as many after it
BLOB_BYTES = 4 * 2**20  # of a text file: about what a copy may hold (copies_store.VERSION_CHARS)
DOCUMENT_BYTES = 32 * 2**20  # of a HWP or Word document, which holds its pictures too
SAME_MOMENT_S = 0.001  # a build's record of an mtime may be rounded to the microsecond


@dataclass(frozen=True)
class MatchedPin:
    """An open line pin that is not lost: its file, the mtime that file had when the pin was matched, its place, and what
    answers how the kept builds of the pin's document read the file."""

    path: Path  # below root, there or not
    root: Path  # the manuscript folder
    synced_at: float
    stood: Stood
    built: Callable[[], Sequence[VersionBuilt]]


def recall(pins: Iterable[MatchedPin], copies: SyncedCopies, clock: Callable[[], float] = time.monotonic) -> None:
    """Put into copies the version each of pins was matched on, for a file that changed since and whose version is not
    kept, when a build or a commit tells it. Pins of one file matched at one moment are answered together. Past RECALL_S
    no more are looked for: their pins are found by their anchors, as without any version."""
    moments: dict[tuple[Path, Path, float], list[MatchedPin]] = {}
    for pin in pins:
        moments.setdefault((pin.root, pin.path, pin.synced_at), []).append(pin)
    until = clock() + RECALL_S
    for (root, path, synced_at), matched in moments.items():
        if clock() >= until:
            return
        if _mtime(path) == synced_at or copies.get(str(path), synced_at) is not None:
            continue
        stood = [pin.stood for pin in matched]
        built = matched[0].built()
        text = _built_then(built, synced_at, stood)
        if text is None:
            later, earlier = _versions(root, path, synced_at)
            of_later = [version.lines for version in built if (version.src_mtime or 0) > synced_at]
            of_earlier = [version.lines for version in built if (version.src_mtime or 0) <= synced_at]
            text = version_matched([*of_later, *later, *earlier, *of_earlier], stood)
        if text is not None:
            copies.put(str(path), synced_at, text)


def _built_then(built: Iterable[VersionBuilt], at: float, stood: Sequence[Stood]) -> Text | None:
    """The version a build read when the manuscript had last been saved at the moment at, and on which the pins of that
    moment stand; None when no kept build is of that moment. It needs no line that is known by itself: the moment says
    which version it is."""
    for version in built:
        moment = version.src_mtime
        if moment is not None and abs(moment - at) <= SAME_MOMENT_S and stands_on(stood, version.lines):
            return version.lines
    return None


def _mtime(path: Path) -> float | None:
    """When path was last written, None when it is not there."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _versions(root: Path, path: Path, at: float) -> tuple[list[Text], list[Text]]:
    """The file's text in the first commits after the moment at, and in the last ones up to it, those nearest to it first. A
    file checked out has the time of the checkout, after its commit; one edited in place has a time before its commit."""
    prefix = _git(root, "rev-parse", "--show-prefix")
    if prefix is None:
        return [], []
    name = prefix.removesuffix("\n") + path.relative_to(root).as_posix()
    log = ("log", "--format=%H", "--no-renames", "--diff-filter=AM")
    here = ("--", ":(top,literal)" + name)
    before = _git(root, *log, "-%d" % AROUND, "--until=@%d" % int(at), *here) or ""
    after = _git(root, *log, "--since=@%d" % (int(at) + 1), *here) or ""
    most = DOCUMENT_BYTES if holds_paragraphs(path) else BLOB_BYTES
    seen: set[str] = set()  # each text once
    found: tuple[list[Text], list[Text]] = [], []
    for texts, commits in zip(found, (after.split()[: -AROUND - 1 : -1], before.split()), strict=True):
        for commit in commits:
            size = _git(root, "cat-file", "-s", "%s:%s" % (commit, name))
            blob = _git(root, "cat-file", "blob", "%s:%s" % (commit, name)) if size and int(size) <= most else None
            if blob is None or blob in seen:
                continue
            seen.add(blob)
            lines = _lines(path, blob.encode("utf-8", "surrogateescape"))
            if lines is not None:
                texts.append(lines)
    return found


def _lines(path: Path, raw: bytes) -> Text | None:
    """The lines of the file at path when it held raw: of a HWP or Word document its paragraphs. None when it held
    nothing that can be read."""
    if not holds_paragraphs(path):
        return text_lines(path, raw)
    try:
        return paragraph_lines(path, raw)
    except Unreadable:
        return None


def _git(root: Path, *args: str) -> str | None:
    """What a git command that only reads says in root, None when it fails."""
    code, out, _err = read_git(args, root, GIT_S)
    return out if code == 0 else None
