"""Where a path of a commit leads before it is checked out (docs/handbook/build-sync.md §pull 단계)."""

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol

LINK = "120000"  # the mode git gives a symbolic link
LINKS_MOST = 40  # followed for one path, as many as the system follows


class Git(Protocol):
    """Runs git: its exit status (None when it could not), and what it wrote."""

    def __call__(self, args: Sequence[str], cwd: Path | str) -> tuple[int | None, str, str]:
        """Run one git command."""
        ...


def leads_outside(git: Git, root: str, commit: str, path: Path) -> bool:
    """Whether path, below the repository at root, would lead out of it or into its .git once commit is checked out. The
    links of the commit are followed as the system will follow them. What git cannot say counts as outside; a path that
    the commit does not have leads nowhere."""
    waiting, at, links = list(reversed(path.parts)), list[str](), 0
    while waiting:
        part = waiting.pop()
        if part in ("", "."):
            continue
        if part == "..":
            if not at:
                return True
            at.pop()
            continue
        if part.casefold() == ".git":
            return True
        name = "/".join((*at, part))
        rc, listed, _ = git(["-C", root, "--literal-pathspecs", "ls-tree", "-z", commit, "--", name], root)
        if rc != 0:
            return True
        if not listed:
            return False
        if listed.partition(" ")[0] != LINK:
            at.append(part)
            continue
        links += 1
        rc, target, _ = git(["-C", root, "cat-file", "blob", "%s:%s" % (commit, name)], root)
        # git's words are read as UTF-8: a name that is not cannot be followed
        if rc != 0 or links > LINKS_MOST or target.startswith("/") or "\ufffd" in target:
            return True
        waiting += reversed(target.split("/"))
    return False


def any_leads_outside(git: Git, root: str, commit: str, paths: Iterable[Path]) -> bool:
    """Whether one of these paths of the machine does (leads_outside); one outside the repository is not the commit's to
    move."""
    return any(leads_outside(git, root, commit, path.relative_to(root)) for path in paths if path.is_relative_to(root))
