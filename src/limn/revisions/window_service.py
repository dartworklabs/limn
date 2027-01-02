"""The history window: the most recent commits of a document's pathspec, the one list every revision path reads, kept
per HEAD, and the answers of GET /api/revisions from it."""

import os
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import final

from limn.platform.git import GIT_TIMEOUT, git
from limn.revisions.git_service import git_exec, read_git
from limn.revisions.history_parse import (
    LOG_FORMAT,
    LOG_FORMAT_NO_TEXTS,
    REVISION_ID_RE,
    REVISION_RECENT,
    HistoryPage,
    HistoryRow,
    Json,
    history_page,
    parse_log_row,
)
from limn.revisions.image_service import ImageReads
from limn.revisions.pathspec_service import HISTORY_PATHS_MAX, RevisionDoc, revision_scope
from limn.revisions.refusal_values import (
    UNREAD_REASONS,
    CommitNotRecent,
    DiffFailed,
    HistoryDamaged,
    HistoryNotFetched,
    HistoryTooSlow,
    HistoryUnread,
    NoHistory,
    RepositoryUnreadable,
    StepFailed,
    TooManyFiles,
)
from limn.revisions.side_service import REVISION_SOURCE_MAX
from limn.runtime.documents import Doc

REVISION_ANSWERS_KEEP = 64  # answers about unlisted commits and close references kept with one history window
REVISION_HISTORY_MAX = 500  # the history window: the commits a request may name (issue #188, ADR-0014)
HISTORY_ROWS_MAX = 16 * 1024 * 1024  # bytes of `git log` read for the rows of one history window


class WindowCache:
    """History windows already read, keyed by (repository, pathspec) and valid for the HEAD they were read at - a
    comparison's status poll asks every second and HEAD rarely moves. Holds at most keep windows (oldest out first), each
    with the latest REVISION_ANSWERS_KEEP answers worked out from it (answer). The revision assembly makes one per server
    run (RevisionContext.windows)."""

    def __init__(self, keep: int = 8) -> None:
        """An empty cache of at most keep windows."""
        self._rows: dict[tuple[str, ...], tuple[str, list[HistoryRow], dict[tuple[str, ...], str]]] = {}
        self._lock: threading.Lock = threading.Lock()
        self.keep: int = keep

    def rows(
        self, repo: Path, paths: Sequence[str], images: ImageReads | None = None
    ) -> list[HistoryRow] | HistoryUnread:
        """The window of paths in repo (_log_rows of REVISION_HISTORY_MAX commits) at the current HEAD: read again only
        when HEAD moved or the window is not held. No rows for a repository without a commit; HistoryUnread when git
        cannot tell HEAD or list the history. Neither that nor the window of a clone that is shallow, or may be, is
        stored."""
        rc, out, _ = git(["rev-parse", "--verify", "-q", "HEAD"], repo)
        head = out.strip()
        if rc != 0 or not REVISION_ID_RE.fullmatch(head):
            return [] if _without_commits(repo) else HistoryDamaged()
        key = (str(repo), *paths)
        if images is not None:
            key += ("images", str(images.doc.registered_manuscript), str(images.doc.paths.state))
        with self._lock:
            hit = self._rows.get(key)
        if hit is not None and hit[0] == head:
            return hit[1]
        # git fetch --unshallow brings older commits and leaves HEAD where it is, and git fetch --depth takes them away.
        # Asked before the list is read and after it: a fetch beside the reading changes the clone and not the list.
        whole = _is_shallow(repo) is False
        match _log_rows(repo, paths, REVISION_HISTORY_MAX, head):
            case HistoryUnread() as why:
                return why
            case list() as rows:
                pass
        if images is not None:
            source = {row["id"] for row in rows}
            recent = images.recent(repo, head, paths, source)
            match _commit_rows(repo, [sha for sha, referenced in recent if referenced and sha not in source]):
                case HistoryUnread():
                    images.limited = images.unread = True
                    pictures = []
                case list() as pictures:
                    pass
            rows = _with_pictures(rows, recent, {row["id"]: row for row in pictures})
            if images.limited:
                return rows
        if not whole or _is_shallow(repo) is not False:
            return rows
        with self._lock:
            self._rows.pop(key, None)
            if len(self._rows) >= self.keep:
                self._rows.pop(next(iter(self._rows)))
            self._rows[key] = (head, rows, {})
        return rows

    def answer(
        self, rows: Sequence[HistoryRow], question: tuple[str, ...], read: Callable[[str], str | None]
    ) -> str | None:
        """What read(head) finds for question about the window rows, read again only when rows is no window held here
        (HEAD moved since) or the answer is not. head is the commit the window was read at - "HEAD" for rows not held -
        so an answer kept with the window never comes from another HEAD. One read() cannot give (None: git failed) is
        not stored."""
        with self._lock:
            unheld: tuple[str, Sequence[HistoryRow], dict[tuple[str, ...], str]] = ("HEAD", rows, {})
            head, _, answers = next((held for held in self._rows.values() if held[1] is rows), unheld)
            known = answers.get(question)
        if known is not None:
            return known
        found = read(head)
        if found is not None:
            with self._lock:
                if len(answers) >= REVISION_ANSWERS_KEEP:
                    answers.pop(next(iter(answers)))
                answers[question] = found
        return found


@final
class ImageWindow:
    """An opt-in view of the shared history cache, with request-local limits for Git pictures."""

    def __init__(self, cache: WindowCache, doc: Doc) -> None:
        """Use only the Markdown history file and keep the text and image cache keys distinct."""
        self.cache = cache
        self.images = ImageReads(doc, read_git, REVISION_SOURCE_MAX)
        self.listed: list[HistoryRow] = []

    def rows(self, repo: Path, paths: Sequence[str]) -> list[HistoryRow] | HistoryUnread:
        """Remember the current window for range counts without issuing another discovery scan."""
        match self.cache.rows(repo, paths, self.images):
            case HistoryUnread() as why:
                self.listed = []
                return why
            case list() as rows:
                self.listed = rows
                return rows

    def answer(
        self, rows: Sequence[HistoryRow], question: tuple[str, ...], read: Callable[[str], str | None]
    ) -> str | None:
        """The shared cache's answer about these rows (WindowCache.answer)."""
        return self.cache.answer(rows, question, read)

    def range_ids(self, repo: Path, span: str, ids: list[str]) -> tuple[list[str], int]:
        """Add just the authorized image-only ids in the range, keeping diff paths source-only."""
        pictures = {row["id"] for row in self.listed if row.get("images_only")}
        if not pictures:
            return ids, 0
        pictures.intersection_update(self.images.span(repo, span))
        selected = pictures.union(ids)
        ordered = [row["id"] for row in self.listed if row["id"] in selected]
        return (ordered + [sha for sha in ids if sha not in ordered])[:REVISION_HISTORY_MAX], len(pictures)


def pictures_unread(windows: WindowCache | ImageWindow | None) -> bool:
    """Whether the rows windows gave this request may lack a picture change because git did not give all that was asked of
    it: a commit that is not among them is then not known to be outside the history."""
    match windows:
        case ImageWindow(images=images):
            return images.unread
        case WindowCache() | None:
            return False


def _with_pictures(
    source: list[HistoryRow], recent: Sequence[tuple[str, bool]], pictures: Mapping[str, HistoryRow]
) -> list[HistoryRow]:
    """Insert proved picture changes (ImageReads.recent), whose rows by commit id are pictures, in Git topology order
    and preserve all older source history."""
    remaining = {row["id"]: row for row in source}
    rows: list[HistoryRow] = []
    for sha, referenced in recent:
        original = remaining.pop(sha, None)
        if original is not None:
            rows.append(original)
        elif referenced and sha in pictures:
            rows.append({**pictures[sha], "images_only": True})
    return [*rows, *remaining.values()]


def _without_commits(repo: Path) -> bool | None:
    """Whether HEAD of repo names no commit because none was made yet: it is on a branch that is not there, None when git
    cannot tell. git lists a branch wherever it keeps it, a packed one without a file of its own too; it leaves out a
    branch whose file it cannot read a commit from, and that one, whose file is there, was damaged."""
    rc, branch, _ = git(["symbolic-ref", "-q", "HEAD"], repo)
    if rc != 0:
        return False if rc == 1 else None  # 1: HEAD is a commit itself, on no branch
    name = branch.strip()
    rc, listed, _ = git(["for-each-ref", "--format=%(refname)", name], repo)
    if rc != 0:
        return None
    if name in listed.split("\n"):
        return False
    rc, at, _ = git(["rev-parse", "--git-path", name], repo)
    return not os.path.lexists(repo / at.removesuffix("\n")) if rc == 0 else None


def _why_unread(repo: Path) -> HistoryDamaged | HistoryNotFetched:
    """Why git ended with an error while it listed the history of repo: a partial clone lacks what it did not fetch, and
    in any other repository an object is missing or damaged."""
    rc, _, _ = git(["config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$"], repo)
    return HistoryNotFetched() if rc == 0 else HistoryDamaged()


def _log_rows(repo: Path, paths: Sequence[str], count: int, head: str = "HEAD") -> list[HistoryRow] | HistoryUnread:
    """The count most recent commits of the pathspec paths in repo as history rows (_read_rows), in ancestry order
    (--topo-order: newest first, no parent before its children, a merged line's commits together below its merge), or
    why git did not list them."""
    return _read_rows(repo, ["-%d" % count, "--topo-order"], [head, "--", *paths])


def _commit_rows(repo: Path, ids: Sequence[str]) -> list[HistoryRow] | HistoryUnread:
    """The commits ids, and none of their ancestors, as history rows (_read_rows), or why git did not list them."""
    return _read_rows(repo, ["--no-walk=unsorted"], [*ids, "--"]) if ids else []


def _read_rows(repo: Path, options: Sequence[str], commits: Sequence[str]) -> list[HistoryRow] | HistoryUnread:
    """What `git log` with options lists for commits (revisions, then a pathspec) as rows (parse_log_row), or why it did
    not. A row is made only of what git printed for one commit: read as bytes and split at NUL, the one byte a
    commit cannot hold, so no text of a commit starts a row, whatever line ends are in it. The texts are asked for in
    UTF-8 and a byte that is not is replaced, whatever the repository's own settings of git log. When git prints more
    than HISTORY_ROWS_MAX bytes, the rows are read again without subject and author: which commits the history has does
    not depend on what is written in one of them. Rows that do not parse are left out."""
    cmd = ["log", *options, "--no-show-signature", "--encoding=UTF-8", "-z"]
    for log_format in (LOG_FORMAT, LOG_FORMAT_NO_TEXTS):
        match git_exec([*cmd, log_format, *commits], repo, GIT_TIMEOUT, HISTORY_ROWS_MAX):
            case (code, data, _):
                if code != 0:
                    return _why_unread(repo)
                rows = map(parse_log_row, data.decode("utf-8", "replace").split("\0"))
                return [row for row in rows if row is not None]
            case StepFailed("tool_start"):
                return RepositoryUnreadable()
            case StepFailed("timeout"):
                return HistoryTooSlow()
            case StepFailed():  # more than HISTORY_ROWS_MAX: read again without the texts
                continue
    return HistoryDamaged()


def revision_window(
    D: RevisionDoc,
    files: Sequence[Path] | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
) -> tuple[Path, list[str], list[HistoryRow]] | NoHistory:
    """The document's history window - the one list every revision path reads: its repository, pathspec
    (revision_scope) and its REVISION_HISTORY_MAX most recent commits as history rows in ancestry order (_log_rows). The
    lists of GET /api/revisions are its first rows and its pages, a request may name only its commits (a range's base
    also their first parents; one commit alone also a merge that brought them in, in_history), and a pin's close_ref is
    resolved among them (referenced_commit). NoHistory for a document without history: TooManyFiles for one with too many
    history files, HistoryUnread for one whose history git did not list.
    windows, when given, keeps the rows per HEAD. apart are the files a LaTeX document's history leaves out
    (revision_scope)."""
    found = revision_scope(D, files, apart)
    if found is None:
        return NoHistory()
    if isinstance(found, NoHistory):
        return found
    repo, paths = found
    match (windows or WindowCache()).rows(repo, paths):
        case HistoryUnread() as why:
            return why
        case list() as rows:
            return repo, paths, rows


def revision_history(
    D: RevisionDoc,
    files: Sequence[Path] | None = None,
    page: HistoryPage | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
) -> Json | CommitNotRecent | DiffFailed:
    """GET /api/revisions: the document's manuscript commits from its history window (revision_window, ancestry order),
    each {id, date, subject, author, time, parents}, or available: false when it has no history. Without page, the
    first REVISION_RECENT rows and the two keys {available, revisions}; with page, that page of the window
    (history_page) with `more` added, or CommitNotRecent for a before outside it (DiffFailed when it may be a picture
    change git could not read). A document with more history files than HISTORY_PATHS_MAX (TooManyFiles) answers
    available false with reason too_many_files and that limit, so the viewer can say why, and one whose history git did
    not list (HistoryUnread) with the reason of UNREAD_REASONS - so does an empty window of which git cannot tell whether
    the repository has commits at all. shallow (true) is added when the window ends where the repository was cut off (a
    clone with --depth): older commits exist, and the last ones here show every line as new. files are a figure or
    Markdown document's history files (revision_scope); None for a LaTeX document, whose history leaves out apart
    (revision_scope). windows keeps the window per HEAD."""
    window = revision_window(D, files, windows, apart)
    none: Json = {"available": False, "revisions": []}
    match window:
        case TooManyFiles():
            return {**none, "reason": "too_many_files", "limit": HISTORY_PATHS_MAX}
        case HistoryUnread():
            return {**none, "reason": UNREAD_REASONS[type(window)]}
        case NoHistory():
            return none
        case (repo, _, rows):
            unborn = False if rows else _without_commits(repo)
            if unborn is None:
                return {**none, "reason": UNREAD_REASONS[HistoryDamaged]}
            if unborn:
                return none
    cut: Json = {"shallow": True} if len(rows) < REVISION_HISTORY_MAX and _is_shallow(repo) else {}
    if page is None:
        return {"available": True, "revisions": rows[:REVISION_RECENT], **cut}
    paged = history_page(rows, page)
    if isinstance(paged, CommitNotRecent):
        return DiffFailed() if pictures_unread(windows) else paged
    return {"available": True, **paged, **cut}


def _is_shallow(repo: Path) -> bool | None:
    """Whether the history of repo was cut off when it was fetched, so that commits lack parents they have elsewhere;
    None when git cannot tell."""
    rc, out, _ = git(["rev-parse", "--is-shallow-repository"], repo)
    return out.strip() == "true" if rc == 0 else None
