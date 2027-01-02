"""What a folder of this machine follows at GitHub: its repository, its branch, and what was not sent there yet
(docs/handbook/home.md, §GitHub로 바꾸기). Everything is read, and nothing of the folder changes."""

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from limn.home.clones_service import named_in
from limn.home.github_parse import branch_in
from limn.home.values import Branch, Inside, RepositoryName
from limn.platform.git import read_git

PATIENCE = 10.0
PICTURES = frozenset((".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg"))
TEXTS = frozenset((".tex", ".typ", ".bib", ".csv", ".dat"))
MOST = 4 << 20  # bytes of a manuscript file that is read for the names in it
_USED = re.compile(r"[{,]\s*([^{}\\,\n]{1,300}?)\s*(?=[,}])|\"([^\"\n]{1,300})\"")  # {name} in TeX, "name" in Typst


@dataclass(frozen=True)
class Unsent:
    """What the folder has and GitHub does not. commits is None for a branch that was never sent; changed are files with
    changes that no commit has; new are files git does not know, and of those it was told to ignore the ones that the
    manuscript names."""

    commits: int | None = 0
    changed: tuple[str, ...] = ()
    new: tuple[str, ...] = ()


@dataclass(frozen=True)
class Tracked:
    """A folder's repository at GitHub, where the folder is inside it, and the branch its work is sent to, None for one
    that was never sent."""

    name: RepositoryName
    inside: Inside
    branch: Branch | None
    unsent: Unsent


def _said(folder: Path, *args: str) -> str | None:
    """What git prints, None when it fails."""
    status, said, _ = read_git(["-C", str(folder), *args], folder, PATIENCE)
    return said.strip("\n") if status == 0 else None


def _files(folder: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The changed files of the folder and the new ones, as they are called from it."""
    changed, new = list[str](), list[str]()
    said = _said(folder, "status", "--porcelain=v1", "-z", "--no-renames", "--ignore-submodules=all", "--", ".") or ""
    above = _said(folder, "rev-parse", "--show-prefix") or ""
    for entry in said.split("\0"):
        if entry:
            (new if entry.startswith("??") else changed).append(entry[3:].removeprefix(above))
    return tuple(changed), (*new, *_ignored_but_used(folder))


def _ignored_but_used(folder: Path) -> tuple[str, ...]:
    """The files git was told to ignore that a .tex or .typ file names, as figures made by a script often are. A name
    counts by its last part, with or without its ending: TeX looks for it in folders of its own. Where git has a file
    of that name too, that is the one the manuscript gets."""
    ignored = _said(folder, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", ".") or ""
    tracked = [PurePosixPath(name) for name in (_said(folder, "ls-files", "-z", "--", ".") or "").split("\0") if name]
    used = set[str]()
    for path in tracked:
        if path.suffix not in (".tex", ".typ"):
            continue
        try:
            with (folder / path).open(encoding="utf-8", errors="replace") as file:
                used |= {PurePosixPath(found[1] or found[2]).name for found in _USED.finditer(file.read(MOST))}
        except OSError:
            continue
    used -= {path.name for path in tracked} | {path.stem for path in tracked if path.suffix in PICTURES}
    paths = (PurePosixPath(name) for name in ignored.split("\0") if name)
    return tuple(str(path) for path in paths if path.suffix in PICTURES | TEXTS and {path.name, path.stem} & used)


def untouched(checkout: Path) -> bool:
    """Whether nobody worked in a checkout of the home: no file is changed and no commit was made there."""
    changed = _said(checkout, "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=all")
    made = _said(checkout, "log", "--walk-reflogs", "--format=%gs", "HEAD")
    return changed == "" and made is not None and not any(line.startswith("commit") for line in made.splitlines())


def tracked_at(folder: Path) -> Tracked | None:
    """What the clone around folder follows; None where there is none, or none of GitHub. A remote is GitHub's when its
    address says so, in whatever way ssh's settings name it."""
    top = _said(folder, "rev-parse", "--show-toplevel")
    if not top:
        return None
    here = _said(folder, "symbolic-ref", "--quiet", "--short", "HEAD")
    remote = None if here is None else _said(folder, "config", "--get", "branch.%s.remote" % here)
    address = _said(folder, "config", "--get", "remote.%s.url" % (remote or "origin")) or ""
    name = named_in(address) if "github" in address.lower() else None
    try:
        inside = folder.resolve().relative_to(Path(top).resolve()).as_posix()
    except (OSError, ValueError):
        return None
    if name is None:
        return None
    changed, new = _files(folder)
    sent = None if here is None else _said(folder, "config", "--get", "branch.%s.merge" % here)
    ahead = None if sent is None else _said(folder, "rev-list", "--count", "@{upstream}..HEAD")
    branch = None if sent is None or ahead is None else branch_in(sent.removeprefix("refs/heads/"))
    commits = int(ahead) if branch is not None and ahead is not None and ahead.isdigit() else None
    return Tracked(RepositoryName(name), Inside(inside), branch, Unsent(commits, changed, new))
