"""Putting back what a fast-forward wrote before it broke off (docs/handbook/build-sync.md §pull 단계).

git writes the files of a checkout one by one. One it cannot write - a filter that fails (Git LFS without its server), a
full disk, a merge out of time - ends the merge with the files before it already new and HEAD still old. Every later pull
then takes them for somebody's work and stops, although the cause has long gone.

What git wrote is told from what a person wrote by its content: a file goes back only when it holds exactly what the
upstream's commit holds, or is no longer there, and it was there before (Before). So no text is ever lost. A file with
any other content stays, a half written one too.
"""

import contextlib
import hashlib
import os
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TypeAlias

RunGit: TypeAlias = Callable[[Sequence[str], Path | str], tuple[int | None, str, str]]

GROUP = 200  # paths handed to one git command
SUBMODULE = "160000"
NOTHING = "000000"  # the mode of a side on which the file is not there


@dataclass(frozen=True)
class Before:
    """The checkout as a fast-forward finds it, for the files it is about to touch: replaced are the tracked ones that
    were there, with the time each was written; added the ones only the upstream has and nobody had put there; folders
    the folders that were missing for these. arriving is each path's blob in the upstream's commit, without the files
    it removes."""

    head: str
    replaced: Mapping[str, int]
    added: frozenset[str]
    folders: frozenset[str]
    arriving: Mapping[str, str]


def before_merge(git: RunGit, root: str, head: str | None) -> Before | None:
    """What a fast-forward of the repository at root from head to its upstream may write, or None when git cannot tell.
    A submodule is left out, as in the whole pull. Reads names and times only."""
    rc, out, _ = git(
        ["-C", root, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-abbrev", "HEAD", "@{u}"], root
    )
    if rc != 0 or head is None:
        return None
    replaced: dict[str, int] = {}
    added: set[str] = set()
    folders: set[str] = set()
    arriving: dict[str, str] = {}
    fields = out.split("\0")
    for meta, path in zip(fields[::2], fields[1::2], strict=False):
        old, new, _, blob, _ = meta.lstrip(":").split()
        if SUBMODULE in (old, new):
            continue
        written = _written_at(Path(root) / path)
        if new != NOTHING:
            arriving[path] = blob
        if old != NOTHING and written is not None:
            replaced[path] = written
        elif old == NOTHING and written is None:
            added.add(path)
            folders.update(up for up in _folders(path) if not os.path.lexists(Path(root) / up))
    return Before(head, replaced, frozenset(added), frozenset(folders), arriving)


def undo_merge(git: RunGit, root: str, before: Before) -> None:
    """Put the checkout at root back after a fast-forward that merged nothing. Nothing is touched when it wrote nothing,
    when HEAD or the index are not the ones it began with (it did go through, or somebody else is at work), or when git
    cannot tell. The index is only read, and a file gets back the time it had, so that nothing looks edited."""
    base = Path(root)
    appeared = [path for path in sorted(before.added) if os.path.lexists(base / path)]
    status = ["status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"]
    rc, changed, _ = git(["-C", root, *status], root)
    if rc != 0 or not (appeared or changed.strip()):
        return
    rc, now, _ = git(["-C", root, "rev-parse", "HEAD"], root)
    same_index, _, _ = git(["-C", root, "diff-index", "--cached", "--quiet", "--ignore-submodules=all", "HEAD"], root)
    if rc != 0 or now.strip() != before.head or same_index != 0:
        return
    present = [path for path in before.replaced if os.path.lexists(base / path)]
    digits = max(map(len, before.arriving.values()), default=0)
    written = _blobs(git, root, [*appeared, *present], digits)
    ours = {path for path, blob in written if blob == before.arriving.get(path)}
    for path in appeared:
        if path in ours:
            with contextlib.suppress(OSError):
                (base / path).unlink()
    for folder in sorted(before.folders, key=len, reverse=True):
        with contextlib.suppress(OSError):  # something else is in it
            (base / folder).rmdir()
    back = [path for path in before.replaced if path in ours or not os.path.lexists(base / path)]
    _check_out(git, root, back)
    for path in back:
        with contextlib.suppress(OSError, NotImplementedError):
            os.utime(base / path, ns=(before.replaced[path], before.replaced[path]), follow_symlinks=False)


def _written_at(path: Path) -> int | None:
    """When the file or link at path was last written, in nanoseconds; None when there is none."""
    try:
        found = os.lstat(path)
    except (OSError, ValueError):
        return None
    return None if stat.S_ISDIR(found.st_mode) else found.st_mtime_ns


def _folders(path: str) -> Iterator[str]:
    """The folders path lies in, below the repository's own."""
    return (up.as_posix() for up in PurePosixPath(path).parents if up.name)


def _groups(paths: Sequence[str]) -> Iterator[Sequence[str]]:
    """paths in their order, at most GROUP together."""
    return (paths[at : at + GROUP] for at in range(0, len(paths), GROUP))


def _blobs(git: RunGit, root: str, paths: Iterable[str], digits: int) -> Iterator[tuple[str, str]]:
    """Each path with the id of the blob git would make of what it holds now, filters applied. One git cannot read is
    left out. digits is how long the ids of the repository are."""
    files: list[str] = []
    for path in paths:
        at = Path(root) / path
        with contextlib.suppress(OSError):
            mode = os.lstat(at).st_mode
            if stat.S_ISLNK(mode):
                yield path, _link_blob(os.readlink(at), digits)
            elif stat.S_ISREG(mode):
                files.append(path)
    for group in _groups(files):
        rc, out, _ = git(["-C", root, "hash-object", "--", *group], root)
        if rc == 0 and len(out.split()) == len(group):
            yield from zip(group, out.split(), strict=True)
            continue
        for path in group:  # one that fails hides the others' answers
            rc, out, _ = git(["-C", root, "hash-object", "--", path], root)
            if rc == 0:
                yield path, out.strip()


def _link_blob(target: str, digits: int) -> str:
    """The id of the blob that a symbolic link to target is, in a repository whose ids have so many digits: 64 are of
    SHA-256, any other number of SHA-1."""
    data = os.fsencode(target)
    make = hashlib.sha256 if digits == 64 else hashlib.sha1
    return make(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _check_out(git: RunGit, root: str, paths: Sequence[str]) -> None:
    """Write paths as the index has them. One git cannot write does not keep the others back."""
    for group in _groups(paths):
        rc, _, _ = git(["-C", root, "checkout-index", "--force", "--", *group], root)
        if rc != 0:
            for path in group:
                git(["-C", root, "checkout-index", "--force", "--", path], root)
