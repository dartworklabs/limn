"""One file as one commit holds it: its bytes, or why there are none. Bounded Git reads that write nothing."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.platform.git import GIT_TIMEOUT
from limn.platform.text import same_name
from limn.revisions.image_service import GitRead

TREE_ENTRY_MAX = 64 * 1024  # bytes of `git ls-tree` read for one path
# The most bytes of one side GET /api/revision-source reads and sends: GET /api/source's limit
# (limn.documents.source.SOURCE_MAX_BYTES, ADR-0025 D7), so a side the viewer could not draw as the current source is never
# read either. tests/contracts keep the two equal.
REVISION_SOURCE_MAX = 1_048_576
# A regular file. A symlink (120000), a submodule (160000) and a folder have no content of their own.
_FILE_RE = re.compile(rb"(100(?:644|755)) blob ([0-9a-f]{40,64})")


@dataclass(frozen=True)
class FileAt:
    """The file is there: its Git mode, the id of its content and that content."""

    mode: str
    oid: str
    raw: bytes = field(repr=False)


@dataclass(frozen=True)
class NotThere:
    """The commit has nothing at that path."""


@dataclass(frozen=True)
class NotAFile:
    """The commit has something else at that path: a symlink, a submodule or a folder."""


@dataclass(frozen=True)
class NotRead:
    """Git could not read it. In a partial clone that includes a content that was never fetched: an HTTP read does not
    fetch it (limn.platform.git)."""


@dataclass(frozen=True)
class FileTooLarge:
    """Its size in bytes is past the limit, so its content was not read."""

    size: int
    limit: int


FileSide: TypeAlias = FileAt | NotThere | NotAFile | NotRead | FileTooLarge


def file_at(read: GitRead, repo: Path, sha: str, rel: str, limit: int) -> FileSide:
    """The file rel (repository-relative) as it is at commit sha, a whole commit id the caller checked against the history
    window. `ls-tree` names the entry, `cat-file -s` its size, and `cat-file blob` reads it when it has at most limit
    bytes. rel goes to ls-tree as the history names it, a ':(literal)' pathspec: bare, a name such as ':plan.md' or
    ':(glob)*.md' would read as pathspec magic. Only the entry of that name is taken, which git on macOS
    spells composed whatever rel is (limn.platform.text.same_name)."""
    listed = read(["ls-tree", "-z", "--full-tree", sha, "--", ":(literal)" + rel], repo, GIT_TIMEOUT, TREE_ENTRY_MAX)
    if listed is None:
        return NotRead()
    entry = None
    for item in listed.split(b"\0"):
        meta, _, name = item.partition(b"\t")
        if same_name(name.decode("utf-8", errors="replace"), rel):
            entry = meta
    if entry is None:
        return NotThere()
    named = _FILE_RE.fullmatch(entry)
    if named is None:
        return NotAFile()
    mode, oid = named[1].decode("ascii"), named[2].decode("ascii")
    size = read(["cat-file", "-s", oid], repo, GIT_TIMEOUT, 64)
    if size is None or not size.strip().isdigit():
        return NotRead()
    if int(size) > limit:
        return FileTooLarge(int(size), limit)
    raw = read(["cat-file", "blob", oid], repo, GIT_TIMEOUT, limit + 4096)
    return NotRead() if raw is None else FileAt(mode, oid, raw)
