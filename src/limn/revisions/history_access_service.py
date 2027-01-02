"""What a request may read beside the rows of the history window: a merge the list leaves out, a merge's folder, and
the old side of a range that git chose. Each is read only when its text is in the document's own history."""

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import final

from limn.platform.files import NO_STATE_NAMES, StateNames
from limn.platform.git import GIT_TIMEOUT, git
from limn.revisions.git_service import read_git, revision_first_parent
from limn.revisions.history_parse import REVISION_ID_RE, HistoryRow
from limn.revisions.pathspec_service import dot_excludes, dot_named, state_excludes
from limn.revisions.window_service import ImageWindow, WindowCache, pictures_unread

FOLDER_FILES_MAX = 2 * 1024 * 1024  # bytes of `git ls-tree` read for one side of a comparison, as for its snapshot
READABLE_FILES_MAX = 16 * 1024 * 1024  # bytes of object ids read for the folders of a whole history window
# What a TeX build reads only when something names it: finished PDFs and pictures. A build root past the limits has those no
# other file names stand as blank files (execution.revision_snapshot) - a manuscript folder that keeps its past comparison
# PDFs holds 350 MB of them beside 6 MB it builds from.
REVISION_NAMED_FILES = frozenset(
    (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps", ".mps", ".svg", ".gif", ".tif", ".tiff", ".webp")
)


def in_history(
    repo: Path, paths: Sequence[str], rows: Sequence[HistoryRow], commit: str, windows: WindowCache | ImageWindow | None
) -> bool | None:
    """Whether a request may read commit alone (a whole commit id): a commit of the window rows, or a merge the list leaves
    out that brought the document a change (merged_source). None when git cannot tell."""
    if any(row["id"] == commit for row in rows):
        return True
    brought = merged_source(repo, paths, rows, commit, windows)
    return None if brought is None or (not brought and pictures_unread(windows)) else bool(brought)


@final
class MainLine:
    """The first-parent line of head, the commit a history window was read at (its SHA-1, or "HEAD" for rows no cache
    holds): the commits main itself went through. git lists it at most once, however many merges are held against it."""

    def __init__(self, repo: Path, head: str) -> None:
        """The line of head in repo, not read yet."""
        self.repo = repo
        self.head = head
        self._ids: frozenset[str] | None = None

    def ids(self) -> frozenset[str] | None:
        """The commits of the line, or None when git cannot tell (asked again next time)."""
        if self._ids is None:
            rc, out, _ = git(["rev-list", "--first-parent", self.head, "--"], self.repo)
            self._ids = frozenset(out.split()) if rc == 0 else None
        return self._ids


def merged_source(
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[HistoryRow],
    commit: str,
    windows: WindowCache | ImageWindow | None,
    line: MainLine | None = None,
) -> str | None:
    """The row whose text a merge outside rows brought the document (read_merged_source): its id, "" when commit is no
    such merge, None when git cannot tell. windows keeps the answer with the rows, so a status poll does not work it out
    again. line is the line of the rows' HEAD, given by a caller that asks about several merges."""

    def read(head: str) -> str | None:
        """Ask git."""
        return read_merged_source(line or MainLine(repo, head), paths, rows, commit)

    return read("HEAD") if windows is None else windows.answer(rows, ("merge", commit), read)


def read_merged_source(line: MainLine, paths: Sequence[str], rows: Sequence[HistoryRow], commit: str) -> str | None:
    """merged_source's git reads. `git log -- <paths>` leaves out a merge whose files equal one parent's - every merged
    pull request whose document the main line did not touch meanwhile - and lists the merged commits instead.

    commit is such a merge only when all of these hold, so nothing outside the document's own history is read: it is the
    whole commit id of a commit itself (git answers for the hash of an annotated tag with the commit it names, and any other
    word could be an option of git's); it has more than one parent and is an ancestor of line.head; no parent after the
    first lies on line (a merge of the main line into a topic branch brought the main line nothing); the files of paths
    differ from the first parent's; and the commit that gave the document its text is one of rows on both sides, in the
    merge and in its first parent (which may have no text of it yet). A merge that dropped the main line's edit fails
    the last one: the list does not hold that edit, so its text is not shown as the old side either. So does any merge
    when there are no rows, as before the first commit, where git could not even name line.head."""
    if not rows or not REVISION_ID_RE.fullmatch(commit):
        return ""
    repo = line.repo
    held = is_ancestor(repo, commit, line.head)
    if not held:
        return None if held is None else ""
    rc, out, _ = git(["rev-list", "--parents", "-n", "1", commit], repo)
    ids = out.split()
    if rc != 0:  # the history has commit, so git could not read it or a parent
        return None
    if len(ids) < 3 or ids[0] != commit or not all(map(REVISION_ID_RE.fullmatch, ids)):
        return ""
    parents = ids[1:]
    main = line.ids()
    if main is None:
        return None
    if not main.isdisjoint(parents[1:]):
        return ""
    rc, _, _ = git(["diff", "--quiet", "--no-ext-diff", "--no-textconv", parents[0], commit, "--", *paths], repo)
    if rc != 1:
        return "" if rc == 0 else None
    listed = {row["id"] for row in rows}
    brought, told = _text_source(repo, paths, commit), _text_source(repo, paths, parents[0])
    if brought is None or told is None:
        return None
    return brought if brought in listed and (not told or told in listed) else ""


def unanswered(rc: int | None) -> bool:
    """Whether git ended without an answer: it ran out of time (None) or a signal killed it (a negative status). An error
    status of its own can stand for an answer, as for a commit the repository does not have; whole_history tells."""
    return rc is None or rc < 0


def whole_history(repo: Path, head: str) -> frozenset[str] | None:
    """The commits of head's history, or None when git did not read it to its end."""
    rc, out, _ = git(["rev-list", head, "--"], repo)
    return frozenset(out.split()) if rc == 0 else None


def is_ancestor(repo: Path, old: str, new: str) -> bool | None:
    """Whether the whole commit id old is of new's history, None when git cannot tell. git ends an id it never heard of
    with the status and the words it has for a commit whose object is gone, and git 2.25.1 and 2.34.1 say no, beside an
    error, after a read that failed. So only a yes and a silent no are taken from it. After any other end, but for a git
    that was stopped (unanswered), the history is read: a commit missing from one that git lists to its end is not of it."""
    rc, _, said = git(["merge-base", "--is-ancestor", old, new], repo)
    if rc == 0:
        return True
    if rc == 1 and not said:
        return False
    history = None if unanswered(rc) else whole_history(repo, new)
    return None if history is None or old in history else False


def _text_source(repo: Path, paths: Sequence[str], commit: str) -> str | None:
    """The commit that gave the files of paths the text they have in commit, "" when its history has none of them, None
    when git cannot tell."""
    rc, out, _ = git(["rev-list", "-1", commit, "--", *paths], repo)
    return out.strip() if rc == 0 else None


def folder_in_history(
    repo: Path,
    source: str,
    rows: Sequence[HistoryRow],
    commit: str,
    windows: WindowCache | ImageWindow | None,
    left_out: StateNames = NO_STATE_NAMES,
    alone: bool = False,
) -> bool | None:
    """Whether the comparison PDF of commit prints only text a reader may see already. commit is a merge outside rows
    (merged_source) or, alone, the old side of a range that no request may name (old_side_text).

    The PDF is built from the whole build root source of the merge and of its first parent - of a range's old side
    alone, for its other side is a listed commit - and a manuscript can read a file of any name there (table.txt);
    merged_source and old_side_text judge only the suffixes the history lists. So each file of these folders must be,
    byte for byte, in the folder of a listed commit or of its first parent - what the comparisons of listed commits are
    built from - or of the HEAD the window was read at, the manuscript on screen. A range's old side may also hold what
    a commit of the folder's own history made of a file (_history_files): it is where two lines parted, and what
    neither dropped may have changed on both since. Not looked for are pictures (REVISION_NAMED_FILES), taken as they
    are for a listed commit, and files under a dot-named part or in the state folder (left_out, RevisionSpec), which no
    snapshot copies. None when git cannot tell. windows keeps the answer with the rows, for this source: two documents
    of one folder share the rows, not always the build root."""

    def read(head: str) -> str | None:
        """Ask git."""
        return _read_folder_in_history(repo, source, rows, commit, head, left_out, alone)

    question = ("old folder" if alone else "folder", source, commit, *left_out.names)
    found = read("HEAD") if windows is None else windows.answer(rows, question, read)
    return None if found is None else bool(found)


def _read_folder_in_history(
    repo: Path, source: str, rows: Sequence[HistoryRow], commit: str, head: str, left_out: StateNames, alone: bool
) -> str | None:
    """folder_in_history's git reads: commit when every file is found, "" when one is not, None when git cannot tell."""
    base = commit if alone else revision_first_parent(repo, commit)
    if not base:
        return None
    shown: set[bytes] = set()
    for side in dict.fromkeys((base, commit)):
        files = _folder_files(repo, source, side, left_out)
        if files is None:
            return None
        shown |= files
    prefix = "" if source == "." else source + "/"
    parents: list[list[str]] = [row["parents"][:1] for row in rows]
    commits = dict.fromkeys([row["id"] for row in rows] + [first for old in parents for first in old])
    # --full-history --sparse: git drops a commit whose folder is the same as a parent's, a merge above all, from a list
    # limited to paths - in some versions (2.34, 2.56) even from one that walks nothing - and its files with it.
    cmd = ["rev-list", "--objects", "--no-object-names", "--no-walk", "--full-history", "--sparse"]
    folder = [":(literal)" + source] if prefix else []
    folder += dot_excludes(prefix) + state_excludes(repo, left_out)
    readable = read_git([*cmd, *commits, head, "--", *folder], repo, GIT_TIMEOUT, READABLE_FILES_MAX)
    if readable is None:
        return None
    shown.difference_update(readable.split())
    if shown and alone:
        ids = _history_ids(repo, folder, head)
        made = None if ids is None else _history_files(repo, folder, head, ids)
        if made is None:
            return None
        shown -= made
    return "" if shown else commit


def _folder_files(repo: Path, source: str, commit: str, left_out: StateNames) -> set[bytes] | None:
    """The object ids of the files a comparison's snapshot copies from the folder source of commit, but for pictures;
    None when git cannot tell."""
    prefix = "" if source == "." else source + "/"
    cmd = ["ls-tree", "-r", "-z", commit, *(["--", ":(literal)" + source] if prefix else [])]
    tree = read_git(cmd, repo, GIT_TIMEOUT, FOLDER_FILES_MAX)
    if tree is None:
        return None
    found: set[bytes] = set()
    for row in tree.split(b"\0"):
        meta, _, name = row.partition(b"\t")
        named = name.decode("utf-8", "surrogateescape")
        path = named[len(prefix) :]
        if (
            path
            and not left_out.hold(named)
            and not dot_named(path)
            and Path(path).suffix.lower() not in REVISION_NAMED_FILES
        ):
            found.add(meta.split()[2])
    return found


OLD_SIDE_TEXT = "text"  # old_side_text: the history has the text of a merge base, but not the commit
# git's id of a tree without files, known to every repository, by the length of the repository's ids
_EMPTY_TREE = {
    40: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    64: "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}


def window_base(rows: Sequence[HistoryRow], base: str) -> bool:
    """Whether base may be a range's base: a commit of the window rows, or the first parent of one (what "from this
    commit" sends, even when that parent did not touch the manuscript). Pure."""
    return any(row["id"] == base or row["parents"][:1] == [base] for row in rows)


def old_side_text(
    repo: Path, paths: Sequence[str], rows: Sequence[HistoryRow], commit: str, windows: WindowCache | ImageWindow | None
) -> str | None:
    """Whether a range may start at commit, a merge base that git chose and no request named: commit itself when it is of
    the document's history or a request may name it (window_base), OLD_SIDE_TEXT when only what its files of paths hold
    is in that history, "" when a file of it is not, None when git cannot tell (read_old_side_text). windows keeps the
    answer with the rows, as for merged_source."""
    if window_base(rows, commit):
        return commit

    def read(head: str) -> str | None:
        """Ask git."""
        return read_old_side_text(repo, paths, commit, head)

    return read("HEAD") if windows is None else windows.answer(rows, ("old side", commit), read)


def read_old_side_text(repo: Path, paths: Sequence[str], commit: str, head: str) -> str | None:
    """old_side_text's git reads, in the history `git log head -- <paths>` lists, however old: the window bounds what a
    request may name, not how long ago two lines parted. An edit that every line dropped in its merges is in no such
    list although it is an ancestor of both ends, and only as their merge base would its text be read. The files are
    judged by what they hold, each byte for byte that of a commit of the history: a squashed or restored text is the
    same text in a commit the history leaves out. A commit without a file of paths has nothing to print."""
    ids = _history_ids(repo, paths, head)
    if ids is None:
        return None
    if commit.encode() in ids:
        return commit
    files = read_git(
        ["diff-tree", "-r", "--no-renames", _EMPTY_TREE[len(commit)], commit, "--", *paths],
        repo,
        GIT_TIMEOUT,
        FOLDER_FILES_MAX,
    )
    readable = None if files is None else _history_files(repo, paths, head, ids)
    if files is None or readable is None:
        return None
    return OLD_SIDE_TEXT if all(file in readable for _, file in _new_files(files)) else ""


_HISTORY = ("log", "--format=%H", "--no-show-signature", "--encoding=UTF-8")


def _history_ids(repo: Path, paths: Sequence[str], head: str) -> frozenset[bytes] | None:
    """The commits `git log head -- <paths>` lists, all of them, or None when git cannot tell."""
    listed = read_git([*_HISTORY, head, "--", *paths], repo, GIT_TIMEOUT, READABLE_FILES_MAX)
    return None if listed is None else frozenset(listed.split())


def _history_files(repo: Path, paths: Sequence[str], head: str, ids: frozenset[bytes]) -> frozenset[bytes] | None:
    """The object ids of every file of paths that the commits ids (_history_ids) hold, or None when git cannot tell.

    That is what these commits made of the files: a file a listed commit did not change came from a parent, whose line
    the list follows. Two git options read it wrong: a diff of merges against each parent also walks the commits the
    list leaves out, so only the files under a listed id count, and `rev-list --objects` leaves out what a pathspec with
    a wildcard matches in a subfolder."""
    changes = ["--raw", "--no-abbrev", "-m", "--root", "--no-renames"]
    walked = read_git([*_HISTORY, *changes, head, "--", *paths], repo, GIT_TIMEOUT, READABLE_FILES_MAX)
    return None if walked is None else frozenset(file for source, file in _new_files(walked) if source in ids)


def _new_files(listed: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Each file of a raw diff read without -z, as the commit id above it (b"" when none is) and its object id after the
    change. A file is one line, ":<mode> <mode> <before> <after> <letter>", a tab and its path, where git quotes a line
    end; any other line is a commit id."""
    source = b""
    for line in listed.split(b"\n"):
        if line.startswith(b":"):
            yield source, line.split(maxsplit=4)[3]
        elif line:
            source = line
