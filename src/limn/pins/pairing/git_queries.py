"""What git says for a translation pair's lag list (spec §6): which repository holds the manuscript, which commit last
changed each line of a translation file, the order of HEAD's history, how the source files changed from a commit to
HEAD and from HEAD to the working tree, and a commit's names and time.

Every call goes through limn.platform.git.read_git - the read-only environment named explicitly, since the maintenance
run reads outside any read scope - with literal pathspecs, core.quotepath off (a file named with spaces or Hangul is
listed under its own name) and paths relative to the repository's top, so a manuscript in a folder of the repository
or a linked worktree is read right. One Budget bounds a whole computation: each call may take what is left of it, and
none starts when nothing is left. Line numbers are git's here: LF alone ends a line, so output is split on it and a CR
stays where git wrote it (read_git). A failure is a LagError value, never an exception: a folder git does not take as a
repository (or no git at all) is no_git, a git that fails is git_failed, the budget spent is timeout. Never writes.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from limn.pins.pairing.block_rules import may_bound_block
from limn.pins.pairing.model import (
    Base,
    BlobId,
    Changed,
    CommitId,
    Count,
    FileRel,
    FileVersions,
    Hunk,
    LagError,
    LineNo,
    Rank,
    Since,
    SourceLine,
    Wording,
    Worktree,
)
from limn.pins.pairing.wording_rules import wording
from limn.platform.git import read_git
from limn.platform.text import name_among, same_name, split_lines

BASES_MAX = 256  # base commits one pair's list measures the source from; past them the list is too_much_history
GIT_SECONDS = 20.0  # seconds of git one pair's list may take in all

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_BLAME_LINE = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64}) \d+ (\d+)(?: \d+)?$")
_TAKEN_OUT = re.compile(r"-(?!-- (?:a/|/dev/null))")  # a removed line of a patch, not the line that names its file
_NOT_READ = re.compile("[\udc80-\udcff]|\r(?!\n)")  # a byte that was no UTF-8 (as run_git keeps it), or a lone CR
_UNCOMMITTED = re.compile(r"^0+$")
_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


class Budget:
    """The seconds of git a computation has left, by a monotonic clock."""

    def __init__(self, seconds: float = GIT_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        """A budget of seconds from now."""
        self._clock: Callable[[], float] = clock
        self._end: float = clock() + seconds

    def left(self) -> float:
        """Seconds left; zero or less when spent."""
        return self._end - self._clock()

    def share(self, seconds: float) -> Budget:
        """A budget of seconds of this one, less when less is left."""
        return Budget(min(seconds, self.left()), self._clock)


@dataclass(frozen=True)
class Repository:
    """The repository that holds a manuscript: its top folder, its git folder (a linked worktree's own) and the common
    git folder the refs live in, the ref HEAD names (None when detached), the commit HEAD is (None on a branch with no
    commit yet), and the manuscript root's path below the top ("" or ending in "/")."""

    top: Path
    git_dir: Path
    common_dir: Path
    head_ref: str | None
    head: CommitId | None
    prefix: str

    def ref_files(self) -> tuple[Path, ...]:
        """The files a commit, a checkout or a ref update changes: HEAD, the branch file it names, packed-refs, and a
        reftable repository's table list. Stat'ing them notices a commit without running git."""
        files = [self.git_dir / "HEAD", self.common_dir / "packed-refs", self.common_dir / "reftable" / "tables.list"]
        if self.head_ref is not None:
            files.append(self.common_dir / self.head_ref)
        return tuple(files)

    def path(self, file: FileRel) -> str:
        """A manuscript file's path below the top."""
        return self.prefix + file

    def file(self, path: str, asked: Iterable[FileRel] = ()) -> FileRel | None:
        """A path below the top as git names it, as a manuscript file: under the name asked has it by, since git on macOS
        spells every path composed whatever the disk has (limn.platform.text.name_among), and under git's own when asked
        has none. None when it is outside the manuscript root."""
        depth = self.prefix.count("/")
        parts = path.split("/")
        if len(parts) <= depth or not same_name("/".join([*parts[:depth], ""]) if depth else "", self.prefix):
            return None
        own = "/".join(parts[depth:])
        return FileRel(name_among(own, asked) or own)


def _run(cwd: Path, args: Sequence[str], budget: Budget) -> tuple[int, str] | LagError:
    """git args in cwd within what is left of budget: (exit status, stdout), or why it gave none - timeout when the
    budget is spent, no_git when git could not start."""
    left = budget.left()
    if left <= 0:
        return "timeout"
    code, out, _err = read_git(["--literal-pathspecs", "-c", "core.quotepath=off", *args], cwd, left)
    if code is None:
        return "timeout" if budget.left() <= 0 else "no_git"
    return code, out


def repository(root: Path, budget: Budget) -> Repository | LagError:
    """The repository that holds the manuscript root: no_git when git does not take root as inside a working tree
    (no repository, a bare one, one git refuses to read), or the root is not below the top git names. top is spelled as
    the root is: git on macOS answers it composed. The two git folders come relative to root where git spells them so
    (--path-format=absolute needs git 2.31)."""
    got = _run(root, ["rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir"], budget)
    match got:
        case str() as error:
            return error
        case (code, out):
            pass
    names = out.removesuffix("\n").split("\n")  # a folder name may hold U+2028, where str.splitlines() ends a line
    if code != 0 or len(names) < 3:
        return "no_git"
    top, git_dir, common_dir = Path(names[0]), (root / names[1]).resolve(), (root / names[2]).resolve()
    real, named = root.resolve(), top.resolve()
    top = next((at for at in (real, *real.parents) if same_name(str(at), str(named))), None)
    if top is None:
        return "no_git"
    below = real.relative_to(top).as_posix()
    head = head_names(top, budget)
    match head:
        case str() as error:
            return error
        case (commit, head_ref):
            return Repository(top, git_dir, common_dir, head_ref, commit, "" if below == "." else below + "/")


def head_names(top: Path, budget: Budget) -> tuple[CommitId | None, str | None] | LagError:
    """The commit HEAD is in the repository whose top is top (None on a branch with no commit yet) and the ref it names
    (None when detached): read again after the ref files are stamped, it tells whether HEAD moved in between."""
    head = _run(top, ["rev-parse", "-q", "--verify", "HEAD^{commit}"], budget)
    match head:
        case str() as error:
            return error
        case (0, out):
            commit: CommitId | None = CommitId(out.strip())
        case (1, _out):
            commit = None
        case (_code, _out):
            return "git_failed"
    ref = _run(top, ["symbolic-ref", "-q", "HEAD"], budget)
    match ref:
        case str() as error:
            return error
        case (0, out):
            return commit, out.strip()
        case (1, _out):
            return commit, None
        case (_code, _out):
            return "git_failed"


def _names(repo: Repository, out: str, asked: Sequence[FileRel]) -> frozenset[FileRel]:
    """The manuscript files of a NUL-separated list of paths below the top, git's answer about the files asked."""
    found = (repo.file(path, asked) for path in out.split("\0") if path)
    return frozenset(file for file in found if file is not None)


def tracked(repo: Repository, files: Sequence[FileRel], budget: Budget) -> frozenset[FileRel] | LagError:
    """The files of files that git tracks (in its index): a diff sees no other."""
    if not files:
        return frozenset()
    got = _run(repo.top, ["ls-files", "-z", "--", *(repo.path(f) for f in files)], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            return _names(repo, out, files)
        case (_code, _out):
            return "git_failed"


def in_head(repo: Repository, files: Sequence[FileRel], budget: Budget) -> frozenset[FileRel] | LagError:
    """The files of files that HEAD's commit holds: git blames no other (none on a branch with no commit yet)."""
    if repo.head is None or not files:
        return frozenset()
    got = _run(
        repo.top, ["ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD", "--", *map(repo.path, files)], budget
    )
    match got:
        case str() as error:
            return error
        case (0, out):
            return _names(repo, out, files)
        case (_code, _out):
            return "git_failed"


def blame(repo: Repository, file: FileRel, budget: Budget, at: CommitId | None = None) -> tuple[Base, ...] | LagError:
    """The base of each line of today's file (in HEAD's commit), or of the file as the commit at has it: the commit that
    last changed it, or the working tree for a line not committed. A configured list of revisions to ignore is reset, so every commit counts, and no text
    conversion driver is run, so the lines blamed are the file's own."""
    got = _run(
        repo.top,
        [
            "-c",
            "blame.ignoreRevsFile=",
            "blame",
            "--porcelain",
            "--no-textconv",
            *([] if at is None else [at]),
            "--",
            repo.path(file),
        ],
        budget,
    )
    match got:
        case str() as error:
            return error
        case (0, out):
            pass
        case (_code, _out):
            return "git_failed"
    by_line: dict[int, Base] = {}
    current: tuple[str, int] | None = None
    for line in out.split("\n"):
        if line.startswith("\t"):
            if current is not None:
                commit, number = current
                by_line[number] = Worktree() if _UNCOMMITTED.match(commit) else CommitId(commit)
                current = None
            continue
        header = _BLAME_LINE.match(line)
        if header is not None:
            current = (header.group(1), int(header.group(2)))
    last = max(by_line, default=0)
    return tuple(by_line.get(n, Worktree()) for n in range(1, last + 1))


def order(repo: Repository, budget: Budget) -> Mapping[CommitId, Rank] | LagError:
    """Each commit of HEAD's history by its place in topological order, newest first (HEAD is 0); none on a branch
    with no commit yet."""
    if repo.head is None:
        return {}
    got = _run(repo.top, ["rev-list", "--topo-order", "HEAD"], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            return {CommitId(name): Rank(i) for i, name in enumerate(out.split())}
        case (_code, _out):
            return "git_failed"


def _code(line: str) -> SourceLine:
    """git's line for whether it changed: the text (_text) of each line split_lines ends in it, as the blocks are
    numbered - a comment ends at a lone CR, for TeX too - joined with a space, those with none left out."""
    return SourceLine(" ".join(text for text in map(_text, split_lines(line)) if text))


def _text_lines(line: str) -> int:
    """How many lines with text (_text) git's line holds, by the line ends split_lines knows."""
    return sum(1 for own in split_lines(line) if _text(own))


def _text(line: str) -> str:
    """A line as TeX reads it: without its comment (from a % no backslash escapes) and the white space around."""
    slashes = 0
    for i, char in enumerate(line):
        if char == "%" and slashes % 2 == 0:
            return line[:i].strip()
        slashes = slashes + 1 if char == "\\" else 0
    return line.strip()


def _unquote(name: str) -> str:
    """A path git wrote in C quotes (a name with a quote, a backslash or a control character), as the name."""
    if not (name.startswith('"') and name.endswith('"') and len(name) >= 2):
        return name
    body, out, i = name[1:-1], bytearray(), 0
    while i < len(body):
        char = body[i]
        if char == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in _ESCAPES:
                out.append(_ESCAPES[nxt])
                i += 2
                continue
            digits = body[i + 1 : i + 4]
            if len(digits) == 3 and all(d in "01234567" for d in digits):
                out.append(int(digits, 8) & 0xFF)
                i += 4
                continue
        out += char.encode("utf-8", "surrogateescape")
        i += 1
    return out.decode("utf-8", "surrogateescape")


@dataclass
class _Found:
    """What one diff output says, as it is read."""

    lines: set[tuple[FileRel, LineNo]]
    removed_after: set[tuple[FileRel, LineNo]]
    removed_in_text: set[tuple[FileRel, LineNo]]
    removed_running: set[tuple[FileRel, LineNo]]
    hunks: list[Hunk]


def _hunk(
    found: _Found, file: FileRel, at: tuple[int, int, int, int], removed: Sequence[str], added: Sequence[str]
) -> None:
    """Add one hunk of file - at: its old first line and count, its new first line and count (git's -U0 header) - to
    found. Every hunk is kept for carrying lines across it; one that says the same (wording) once comments are set aside
    - lines wrapped or indented anew, a blank line more - counts for no change. An added line with text is changed. Lines with text removed may have been a
    paragraph that went while the one beside it was edited (git gives the two as one hunk), and where in the hunk
    cannot be told: the removal stands after every line from the one before the hunk to its last. Only when no text
    line took their place or the hunk lost text lines or blank lines does it also stand right at the two ends, and
    only when no blank line went with them (the first or last sentence of a paragraph went): marking the ends of
    every rewritten line would list the block beside each edited first or last line. Text lines are counted as the
    blocks are numbered (_text_lines): a sentence may share git's line with the next paragraph, which keeps the line.
    Lines that went without a blank line or a command that may make a block among them were running text
    (removed_running). All of them are asked, not those at the ends alone: git may show the same removal shifted by lines
    that repeat, and the lines it then names are the same ones in another order."""
    old, old_n, start, count = at
    found.hunks.append(Hunk(file, LineNo(old), Count(old_n), LineNo(start), Count(count)))
    gone, came = [_code(line) for line in removed], [_code(line) for line in added]
    if wording(gone) == wording(came):
        return
    for i, code in enumerate(came):
        if code:
            found.lines.add((file, LineNo(start + i)))
    text_gone, text_came = (sum(map(_text_lines, side)) for side in (removed, added))
    blank_gone = sum(1 for line in removed if not line.strip())
    blank_came = sum(1 for line in added if not line.strip())
    if text_gone == 0:
        return
    first, last = (start, start) if count == 0 else (start - 1, start + count - 1)
    after = {(file, LineNo(k)) for k in range(first, last + 1)}
    found.removed_after.update(after)
    own = [part for line in removed for part in split_lines(line) or [""]]
    if all(part.strip() and not may_bound_block(SourceLine(_text(part))) for part in own):
        found.removed_running.update(after)
    lost = text_came == 0 or text_gone > text_came or blank_gone > blank_came
    if lost and blank_gone == 0:
        found.removed_in_text.update(((file, LineNo(first)), (file, LineNo(last))))


class _HunkReader:
    """One hunk of a diff as it is read: the old and new lines it is at, and the run of removed and added lines not yet
    given to _hunk. A line of context (git may give some inside a hunk: diff.interHunkContext) ends a run."""

    def __init__(self, found: _Found, file: FileRel | None, old: int, old_n: int, new: int, new_n: int) -> None:
        """A hunk whose header says old,old_n and new,new_n (a count of 0 names the line before)."""
        self.found: _Found = found
        self.file: FileRel | None = file
        self.minus: int = old_n  # old lines still to come
        self.plus: int = new_n  # new lines still to come
        self.old_at: int = old if old_n > 0 else old + 1  # the next old line
        self.new_at: int = new if new_n > 0 else new + 1  # the next new line
        self.run_old: int = self.old_at  # where the run not yet given to _hunk starts
        self.run_new: int = self.new_at
        self.removed: list[str] = []
        self.added: list[str] = []

    def open(self) -> bool:
        """Whether the hunk has lines still to come."""
        return self.minus > 0 or self.plus > 0

    def take(self, line: str) -> None:
        """Read the hunk's next output line."""
        if line.startswith("\\"):
            return
        if line.startswith("-") and self.minus > 0:
            self.removed.append(line[1:])
            self.old_at, self.minus = self.old_at + 1, self.minus - 1
        elif line.startswith("+") and self.plus > 0:
            self.added.append(line[1:])
            self.new_at, self.plus = self.new_at + 1, self.plus - 1
        elif line.startswith(" ") and self.minus > 0 and self.plus > 0:
            self.flush()
            self.old_at, self.minus = self.old_at + 1, self.minus - 1
            self.new_at, self.plus = self.new_at + 1, self.plus - 1
            self.run_old, self.run_new = self.old_at, self.new_at
        else:
            self.minus = self.plus = 0
        if not self.open():
            self.flush()

    def flush(self) -> None:
        """Give the run read so far to _hunk, with -U0's header for it."""
        if self.file is not None and (self.removed or self.added):
            old_n, new_n = len(self.removed), len(self.added)
            at = (
                self.run_old if old_n else self.run_old - 1,
                old_n,
                self.run_new if new_n else self.run_new - 1,
                new_n,
            )
            _hunk(self.found, self.file, at, self.removed, self.added)
        self.removed, self.added = [], []


def _read_diff(repo: Repository, out: str, files: Sequence[FileRel]) -> Changed:
    """The changes a `diff -U0` output of files names, by the newer version's lines of the manuscript files."""
    found = _Found(set(), set(), set(), set(), [])
    file: FileRel | None = None
    hunk: _HunkReader | None = None
    for line in out.split("\n"):
        if hunk is not None and hunk.open():
            hunk.take(line)
            continue
        if line.startswith("diff --git "):
            file = None
        elif line.startswith("+++ "):
            name = _unquote(line[4:].rstrip("\t"))
            file = None if name == "/dev/null" or not name.startswith("b/") else repo.file(name[2:], files)
        elif (header := _HUNK.match(line)) is not None:
            hunk = _HunkReader(
                found,
                file,
                int(header.group(1)),
                int(header.group(2) or "1"),
                int(header.group(3)),
                int(header.group(4) or "1"),
            )
    return Changed(
        frozenset(found.lines),
        frozenset(found.removed_after),
        frozenset(found.removed_in_text),
        hunks=tuple(found.hunks),
        removed_running=frozenset(found.removed_running),
    )


_DIFF = (
    "diff",
    "--no-ext-diff",
    "--no-renames",
    "--no-color",
    "--no-textconv",
    "--text",
    "--inter-hunk-context=0",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)


def _diff(repo: Repository, revisions: Sequence[str], files: Sequence[FileRel], budget: Budget) -> Changed | LagError:
    """`git diff -U0 <revisions> -- <files>` read as Changed."""
    got = _run(repo.top, [*_DIFF, "-U0", *revisions, "--", *map(repo.path, files)], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            return _read_diff(repo, out, files)
        case (_code, _out):
            return "git_failed"


def uncommitted(
    repo: Repository, files: Sequence[FileRel], untracked: Iterable[FileRel], budget: Budget
) -> Changed | LagError:
    """How today's files differ from HEAD's commit, in today's lines. A file git does not track (untracked) is new
    whole, and so is every file on a branch with no commit yet."""
    new = frozenset(untracked)
    if repo.head is None:
        return Changed(frozenset(), frozenset(), frozenset(), frozenset(files))
    asked = [f for f in files if f not in new]
    if not asked:
        return Changed(frozenset(), frozenset(), frozenset(), new)
    read = _diff(repo, ["HEAD"], asked, budget)
    match read:
        case str() as error:
            return error
        case Changed():
            return replace(read, whole=new)


def committed_since(repo: Repository, base: CommitId, files: Sequence[FileRel], budget: Budget) -> Changed | LagError:
    """How HEAD's commit differs from the commit base for files, in HEAD's lines: the part of a change since base that
    no edit of the working tree moves, so it can be kept while HEAD stays (lag_service)."""
    if repo.head is None or not files:
        return Changed(frozenset(), frozenset(), frozenset())
    return _diff(repo, [base, repo.head], files, budget)


def edits_since(
    repo: Repository, base: CommitId, file: FileRel, budget: Budget
) -> tuple[tuple[CommitId, CommitId], ...] | LagError:
    """The commits of HEAD's history made on top of base that changed file, newest first, each with the commit whose file
    it changed: the one before it that changed file too, or base. A commit of a branch that left before base is not one:
    history does not say which of the two came first. Merges are left out, as is a file's life under another name."""
    if repo.head is None:
        return ()
    asked = [
        "rev-list",
        "--topo-order",
        "--no-merges",
        "--ancestry-path",
        "--parents",
        "%s..%s" % (base, repo.head),
        "--",
        repo.path(file),
    ]
    got = _run(repo.top, asked, budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            named = [line.split() for line in out.splitlines()]
            return tuple((CommitId(n[0]), CommitId(n[1]) if len(n) > 1 else base) for n in named if n)
        case (_code, _out):
            return "git_failed"


def taken_out(
    repo: Repository, commits: Iterable[CommitId], files: Sequence[FileRel], budget: Budget
) -> Mapping[CommitId, tuple[CommitId, Wording]] | LagError:
    """For each of commits with one parent: that parent, and what the lines the commit took out of files said, one after
    another. A merge and a first commit are left out."""
    asked = sorted(set(commits))
    if not asked or not files:
        return {}
    diff = [option for option in _DIFF if option != "diff"]
    got = _run(
        repo.top,
        ["log", "--no-walk=unsorted", "--format=%x00%H %P", *diff, "-U0", *asked, "--", *map(repo.path, files)],
        budget,
    )
    match got:
        case str() as error:
            return error
        case (0, out):
            pass
        case (_status, _out):
            return "git_failed"
    found: dict[CommitId, tuple[CommitId, Wording]] = {}
    for part in out.split("\0")[1:]:
        head, _, patch = part.partition("\n")
        names = head.split()
        if len(names) == 2:
            gone = [_code(line[1:]) for line in patch.split("\n") if _TAKEN_OUT.match(line)]
            found[CommitId(names[0])] = (CommitId(names[1]), wording(gone))
    return found


def versions_apart(
    repo: Repository, old: CommitId, new: CommitId, budget: Budget
) -> tuple[FileVersions, ...] | LagError:
    """The manuscript files that differ between two commits, each with its version in both. A renamed file is two: one
    that went and one that came."""
    got = _run(repo.top, ["diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-abbrev", old, new, "--"], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            pass
        case (_code, _out):
            return "git_failed"
    fields = out.split("\0")
    found: list[FileVersions] = []
    for entry, path in zip(fields[::2], fields[1::2], strict=False):
        names, file = entry.split(), repo.file(path)
        if len(names) == 5 and file is not None:
            before, after = (None if _UNCOMMITTED.match(name) else BlobId(name) for name in names[2:4])
            found.append(FileVersions(file, before, after))
    return tuple(found)


def version_at(repo: Repository, commit: CommitId, file: FileRel, budget: Budget) -> FileVersions | LagError:
    """The version of file commit has, as one that nothing after it changed."""
    got = _run(repo.top, ["rev-parse", "--verify", "-q", "--end-of-options", f"{commit}:{repo.path(file)}"], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            return FileVersions(file, BlobId(out.strip()), BlobId(out.strip()))
        case (_code, _out):
            return FileVersions(file, None, None)


def lines_at(repo: Repository, blob: BlobId, budget: Budget) -> tuple[SourceLine, ...] | LagError:
    """The lines of one version of a file. None of them when it is no UTF-8 text, or when a lone CR ends one: git counts
    such lines otherwise (git_lines_of), and what is said of old versions is by git's lines."""
    got = _run(repo.top, ["cat-file", "blob", blob], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            if _NOT_READ.search(out):
                return ()
            return tuple(SourceLine(line) for line in split_lines(out))
        case (_code, _out):
            return "git_failed"


def commit_facts(repo: Repository, commits: Iterable[CommitId], budget: Budget) -> Mapping[CommitId, Since] | LagError:
    """Each commit's full name, short name and committer time (ISO 8601 with its offset)."""
    asked = sorted(set(commits))
    if not asked:
        return {}
    got = _run(repo.top, ["log", "--no-walk=unsorted", "--format=%H%x00%h%x00%cI", *asked, "--"], budget)
    match got:
        case str() as error:
            return error
        case (0, out):
            pass
        case (_code, _out):
            return "git_failed"
    found: dict[CommitId, Since] = {}
    for line in out.splitlines():
        parts = line.split("\0")
        if len(parts) == 3:
            found[CommitId(parts[0])] = Since(CommitId(parts[0]), parts[1], parts[2])
    return found
