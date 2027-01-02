"""The commit a pin's close reference names - a hash or a pull request's number - among the history window rows, else
among the merges they leave out."""

import re
from collections.abc import Sequence
from pathlib import Path

from limn.platform.git import GIT_TIMEOUT, git
from limn.revisions.git_service import read_git
from limn.revisions.history_access_service import MainLine, merged_source, unanswered, whole_history
from limn.revisions.history_parse import REVISION_ID_RE, REVISION_RECENT, HistoryRow
from limn.revisions.window_service import REVISION_HISTORY_MAX, ImageWindow, WindowCache

# Merges asked about for one close reference, the newest that hold its number: a tracker's number can be in the name of
# every branch, and each merge is up to five git calls. As many as the rows a number may find (REVISION_RECENT); the
# subject GitHub gives a pull request's own merge is asked about first and is hardly ever in a second one.
REVISION_MERGES_TRIED = 12
MERGE_SUBJECTS_MAX = 4 * 1024 * 1024  # bytes of `git log` read for the subjects of the newest merges
_REF_SHA_RE = re.compile(r"\b[0-9a-f]{7,64}\b", re.ASCII)
_REF_PR_RE = re.compile(r"#(\d+)", re.ASCII)


def ref_commit(ref: str | None, revisions: Sequence[HistoryRow]) -> str | None:
    """The commit a close reference names, among revisions (the history window rows, in their order): a 7-64 digit hash
    is looked for in every row, a PR number only in the first REVISION_RECENT - a hash names one commit wherever it is, a
    #N deeper in the history is another PR's. A number is first looked for as the subject of its own merge has it, then
    anywhere in a subject (_pull_forms). The viewer's matchRevision applies the same rule (tests compare the two).
    Pure."""
    text = ref or ""
    for token in (match[0] for match in _REF_SHA_RE.finditer(text)):
        for revision in revisions:
            if revision["id"].startswith(token):
                return revision["id"]
    for forms in _pull_forms(text):
        for form in forms:
            found = _recent_subject(form, revisions)
            if found is not None:
                return found
    return None


def _recent_subject(form: re.Pattern[str], revisions: Sequence[HistoryRow]) -> str | None:
    """The first of the REVISION_RECENT newest revisions whose subject has form. Pure."""
    for revision in revisions[:REVISION_RECENT]:
        if form.search(revision["subject"]):
            return revision["id"]
    return None


def _pull_forms(text: str) -> list[tuple[re.Pattern[str], re.Pattern[str]]]:
    """What finds each pull request number of a close reference in a commit's subject, in the reference's order: first
    the subject GitHub gives the merge itself (`Merge pull request #N` at its start, a squash's `(#N)` at its end), then
    the number anywhere, which a branch name, a revert or a later commit may hold too. Pure."""
    return [
        (
            re.compile(r"^Merge pull request #%s\b|\(#%s\)$" % (number, number), re.ASCII),
            re.compile(r"#%s\b" % number, re.ASCII),
        )
        for number in (match[1] for match in _REF_PR_RE.finditer(text))
    ]


def referenced_commit(
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[HistoryRow],
    ref: str | None,
    windows: WindowCache | ImageWindow | None,
) -> str | None:
    """The commit a pin's close_ref names in the document's history, "" for none, None when git cannot tell. windows keeps
    the answer with the rows, an answer of none too, so a status poll does not walk the history for it again."""
    text = ref or ""

    def read(head: str) -> str | None:
        """Look among the rows, then ask git."""
        return read_referenced_commit(MainLine(repo, head), paths, rows, text, windows)

    return read("HEAD") if windows is None else windows.answer(rows, ("ref", text), read)


def read_referenced_commit(
    line: MainLine,
    paths: Sequence[str],
    rows: Sequence[HistoryRow],
    text: str,
    windows: WindowCache | ImageWindow | None,
) -> str | None:
    """referenced_commit's search, among the rows and the history of line.head: "" when text names no commit, None when
    git cannot tell. A hash comes first: a window row's (ref_commit's rule), else a merge the list leaves out
    (merged_source). Then each pull request number, in the form its own merge has before any other (_pull_forms): among
    the first REVISION_RECENT rows, else the newest such merge that brought one of those rows. git runs only for a hash
    or a form of the number the rows do not answer, and asks about REVISION_MERGES_TRIED merges at most for the numbers
    of text: a merge past them is not found. A window without rows, as before the first commit, names none."""
    if not rows:
        return ""
    repo = line.repo
    tokens = [match[0] for match in _REF_SHA_RE.finditer(text)]
    if tokens:
        found = ref_commit(" ".join(tokens), rows)
        if found is not None:
            return found
        for token in tokens:
            commit = _hash_commit(line, token)
            source = merged_source(repo, paths, rows, commit, windows, line) if commit else commit
            if source is None:
                return None
            if source:
                return commit
    recent = {row["id"] for row in rows[:REVISION_RECENT]}
    merges: list[tuple[str, str]] | None = None
    asked: set[str] = set()
    for forms in _pull_forms(text):
        for form in forms:
            found = _recent_subject(form, rows)
            if found is not None:
                return found
            merges = _merge_subjects(repo, line.head) if merges is None else merges
            if merges is None:
                return None
            holding = [commit for commit, subject in merges if commit not in asked and form.search(subject)]
            for commit in holding[: REVISION_MERGES_TRIED - len(asked)]:
                asked.add(commit)
                source = merged_source(repo, paths, rows, commit, windows, line)
                if source is None:
                    return None
                if source in recent:
                    return commit
    return ""


def _hash_commit(line: MainLine, token: str) -> str | None:
    """The commit that token, the first digits of a commit id or all of them, names: "" for none, None when git cannot
    tell. git ends a hash it does not know, one that fits several objects and one whose commit it cannot read alike, so
    after an error the history of line.head is read: token names the one commit there that starts with it, and none when
    several do or the repository has anything else that does."""
    rc, out, _ = git(["rev-parse", "--verify", "--quiet", token + "^{commit}"], line.repo)
    if rc == 0:
        commit = out.strip()
        # a branch named like the hash would answer for it: only an id that starts with the token is its commit
        return commit if commit.startswith(token) else ""
    history = None if unanswered(rc) else whole_history(line.repo, line.head)
    if history is None:
        return None
    fitting = [commit for commit in history if commit.startswith(token)]
    if len(fitting) != 1:
        return ""
    rc, out, _ = git(["rev-parse", "--disambiguate=" + token], line.repo)
    if rc != 0:
        return None
    return fitting[0] if set(out.split()) <= set(fitting) else ""


def _merge_subjects(repo: Path, head: str) -> list[tuple[str, str]] | None:
    """The (id, subject) of head's REVISION_HISTORY_MAX newest merges, newest first, or None when git cannot tell. Read
    as bytes and split at NUL, the one byte a commit message cannot hold: a carriage return in a subject starts no row
    of its own, and a byte that is not UTF-8 is replaced."""
    cmd = ["log", "--merges", "--topo-order", "--no-show-signature", "-%d" % REVISION_HISTORY_MAX, "-z"]
    log = read_git([*cmd, "--format=%H %s", head, "--"], repo, GIT_TIMEOUT, MERGE_SUBJECTS_MAX)
    if log is None:
        return None
    found = (row.decode("utf-8", "replace").partition(" ") for row in log.split(b"\0"))
    return [(commit, subject) for commit, _, subject in found if REVISION_ID_RE.fullmatch(commit)]
