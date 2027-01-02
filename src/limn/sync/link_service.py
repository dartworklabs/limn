"""Where a path of a commit leads before it is checked out (docs/handbook/build-sync.md §pull 단계)."""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

LINK = "120000"  # the mode git gives a symbolic link
LINKS_MOST = 40  # followed for one path, as many as the system follows


class Git(Protocol):
    """Runs git: its exit status (None when it could not), and what it wrote."""

    def __call__(self, args: Sequence[str], cwd: Path | str) -> tuple[int | None, str, str]:
        """Run one git command."""
        ...


@dataclass(frozen=True)
class Confined:
    """What a pull may not lead elsewhere, as it was when the server started: the top folder of the repository, the
    folder of the manuscript in it, without links, and the places within that which are read and built."""

    repository: Path
    manuscript: Path
    within: Sequence[Path] = ()

    def is_at(self, top: str) -> bool:
        """Whether the repository that git found at top is that one still. git looks further up when it is gone, and
        follows a link in its place."""
        try:
            return self.repository.resolve() == self.repository and os.path.samefile(top, self.repository)
        except (OSError, RuntimeError):
            return False


def confine(manuscript: Path, within: Sequence[Path]) -> Confined:
    """The same for a manuscript, without links, as it is now: its repository is the folder that holds what git leaves
    there. Where there is none the manuscript's own folder is named, and no pull finds a repository at it."""
    places = (at for at in (manuscript, *manuscript.parents) if (at / ".git").exists())
    return Confined(next(places, manuscript), manuscript, within)


def lands_at(git: Git, root: str, commit: str, path: Path) -> tuple[str, ...] | None:
    """Where path, below the repository at root, leads once commit is checked out, below root too: the links of the
    commit are followed as the system will follow them. None when that is out of the repository or into its .git, when
    git cannot say, and when a link goes on upwards from a folder that the commit does not have: one may stand on this
    disk. Any other path that the commit does not have stays where it is."""
    waiting, at, links = list(reversed(path.parts)), list[str](), 0
    while waiting:
        part = waiting.pop()
        if part in ("", "."):
            continue
        if part == "..":
            if not at:
                return None
            at.pop()
            continue
        if part.casefold() == ".git":
            return None
        name = "/".join((*at, part))
        rc, listed, _ = git(["-C", root, "--literal-pathspecs", "ls-tree", "-z", commit, "--", name], root)
        if rc != 0 or (not listed and ".." in waiting):
            return None
        if listed.partition(" ")[0] != LINK:
            at.append(part)
            continue
        links += 1
        rc, target, _ = git(["-C", root, "cat-file", "blob", "%s:%s" % (commit, name)], root)
        # git's words are read as UTF-8: a name that is not cannot be followed
        if rc != 0 or links > LINKS_MOST or target.startswith("/") or "\ufffd" in target:
            return None
        waiting += reversed(target.split("/"))
    return tuple(at)


def leads_astray(git: Git, root: str, commit: str, confined: Confined) -> bool:
    """Whether commit, checked out in the repository at root, would make of the manuscript's folder a link to another
    place, or lead one of the places within it out of it: what the paper's server would then no longer open
    (limn.runtime.documents.Doc.strays)."""
    top, own = confined.repository, confined.manuscript.relative_to(confined.repository)
    if lands_at(git, root, commit, own) != own.parts:
        return True
    for path in confined.within:
        place = lands_at(git, root, commit, path.relative_to(top)) if path.is_relative_to(top) else None
        if place is None or place[: len(own.parts)] != own.parts:
            return True
    return False
