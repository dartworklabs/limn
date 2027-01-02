"""github.json and what GitHub's API answers, as the home uses them."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from limn.home.values import Branch, Moment, RepositoryName, RepositoryNumber
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int

# owner/name as GitHub allows them: part of the address git fetches from.
REPOSITORY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
BRANCH = re.compile(r"(?![-/.])(?!.*(?:\.\.|//|@\{|/\.|\.lock(?:/|$)))[^\s~^:?*\[\\]+(?<![/.])")


@dataclass(frozen=True)
class GithubToken:
    """A token the administrator gave, for the repositories of one owner. secret is never printed: no repr shows it."""

    id: str
    owner: str
    secret: str
    added_at: str

    def __repr__(self) -> str:
        """Which token, and not what it is."""
        return "GithubToken(%r, %r)" % (self.id, self.owner)


@dataclass(frozen=True)
class Repository:
    """A repository a token can read. size is GitHub's, in KiB; pushed the last push, this server's time."""

    number: RepositoryNumber
    name: RepositoryName
    branch: Branch
    pushed: Moment | None
    private: bool
    size: int


@dataclass(frozen=True)
class TreeFile:
    """A file of the repository's last commit: its path, its size and the name of its content."""

    path: str
    size: int
    sha: str


@dataclass(frozen=True)
class Tree:
    """The files GitHub listed; truncated when there were more than it lists."""

    files: tuple[TreeFile, ...]
    truncated: bool


def tokens_in(document: object) -> tuple[GithubToken, ...] | None:
    """The tokens of github.json; None for a file this version cannot use."""
    if not is_object(document) or document.get("version") != 1 or not is_list(held := document.get("tokens")):
        return None
    found: list[GithubToken] = []
    for entry in held:
        if not is_object(entry):
            return None
        given = [entry.get(name) for name in ("id", "owner", "token", "added_at")]
        texts = [value for value in given if is_text(value) and value]
        if len(texts) != len(given):
            return None
        found.append(GithubToken(*texts))
    return tuple(found)


def tokens_document(tokens: Sequence[GithubToken]) -> dict[str, object]:
    """github.json's document."""
    rows = [{"id": t.id, "owner": t.owner, "token": t.secret, "added_at": t.added_at} for t in tokens]
    return {"version": 1, "tokens": rows}


def moment_in(value: object) -> Moment | None:
    """GitHub's time (2027-01-01T00:00:00Z) as this server's."""
    if not is_text(value):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return Moment(when.astimezone().strftime("%Y-%m-%d %H:%M:%S"))


def repository_in(answer: object) -> Repository | None:
    """One repository of an answer, None for anything that lacks what the home needs."""
    if not is_object(answer):
        return None
    number, name, branch = answer.get("id"), answer.get("full_name"), answer.get("default_branch")
    if not is_int(number) or not is_text(name) or not is_text(branch) or not branch:
        return None
    if REPOSITORY_NAME.fullmatch(name) is None:
        return None
    size = answer.get("size")
    return Repository(
        RepositoryNumber(number),
        RepositoryName(name),
        Branch(branch),
        moment_in(answer.get("pushed_at")),
        answer.get("private") is not False,
        size if is_int(size) else 0,
    )


def branch_in(value: object) -> Branch | None:
    """A branch's name, None for what git would not take as one or would read as an option."""
    if not is_text(value) or not 0 < len(value) <= 250 or not value.isprintable() or BRANCH.fullmatch(value) is None:
        return None
    return Branch(value)


def branches_in(answer: object) -> tuple[Branch, ...] | None:
    """A page of GET …/branches; None for anything else."""
    if not is_list(answer):
        return None
    names = (branch_in(one.get("name")) for one in answer if is_object(one))
    return tuple(name for name in names if name is not None)


def repositories_in(answer: object) -> tuple[Repository, ...] | None:
    """A page of GET /user/repos; None for anything else."""
    if not is_list(answer):
        return None
    return tuple(found for one in answer if (found := repository_in(one)) is not None)


def tree_in(answer: object) -> Tree | None:
    """The files of GET …/git/trees/…?recursive=1; None for anything else."""
    if not is_object(answer) or not is_list(held := answer.get("tree")):
        return None
    files: list[TreeFile] = []
    for entry in held:
        if not is_object(entry) or entry.get("type") != "blob" or entry.get("mode") == "120000":
            continue
        path, size, sha = entry.get("path"), entry.get("size"), entry.get("sha")
        if is_text(path) and is_int(size) and is_text(sha) and sha.isalnum():
            files.append(TreeFile(path, size, sha))
    return Tree(tuple(files), answer.get("truncated") is True)
