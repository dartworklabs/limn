"""Rows of a document's history: a whole commit id, what `git log` prints for one commit, and one page of the rows.
Everything here takes values and returns values: no git, files or clock."""

import re
from collections.abc import Sequence
from typing import NamedTuple, TypeAlias, TypedDict

from limn.revisions.refusal_values import CommitNotRecent

Json: TypeAlias = dict[str, object]  # an answer of a revision route
# A whole object id: 40 hexadecimal digits, or 64 in a repository made with --object-format=sha256.
REVISION_ID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
REVISION_RECENT = 12  # rows of GET /api/revisions without paging; a pin's close_ref is resolved among these
REVISION_PAGE_MAX = 50  # rows of one page of GET /api/revisions?limit=


class _LoggedRow(TypedDict):
    """What git's log says of one commit."""

    id: str
    date: str
    subject: str
    author: str
    time: str
    parents: list[str]


class HistoryRow(_LoggedRow, total=False):
    """One commit of a document's history as GET /api/revisions gives it (parse_log_row). images_only is on a commit that
    changed no text of a Markdown document, only its pictures."""

    images_only: bool


class HistoryPage(NamedTuple):
    """One page of GET /api/revisions: the rows after commit before (None: from the newest), at most limit of them."""

    before: str | None
    limit: int


# The author's name and the subject are padded with spaces to 300 and 400 columns, and a longer one is cut there by git
# itself, so that a long message does not use up what is read of all rows. A character takes two columns at most, so the
# cut lies behind the characters a row keeps (parse_log_row). git does not cut a text whose characters have no width or
# whose bytes are not UTF-8; LOG_FORMAT_NO_TEXTS, with the same fields and both texts empty, is for a history that
# passes the bound for that reason.
# The fields end in a line feed: git keeps none in a name and makes a space of one in a subject, and keeps any other
# control character.
LOG_FORMAT = "--format=%H%n%P%n%<(300,trunc)%an%n%cI%n%cs%n%<(400,trunc)%s"
LOG_FORMAT_NO_TEXTS = "--format=%H%n%P%n%n%cI%n%cs%n"


def parse_log_row(printed: str) -> HistoryRow | None:
    """What `git log` prints for one commit in LOG_FORMAT as a history row {id, date, subject, author, time, parents},
    or None when it does not parse (the id or a parent is not a whole commit id). The subject is cut to 180 characters and
    the author's name to 120, both without the spaces LOG_FORMAT pads them with. Pure."""
    parts = printed.split("\n", 5)
    if len(parts) != 6 or not REVISION_ID_RE.fullmatch(parts[0]):
        return None
    parents = parts[1].split()
    if not all(REVISION_ID_RE.fullmatch(p) for p in parents):
        return None
    return {
        "id": parts[0],
        "date": parts[4],
        "subject": parts[5].rstrip(" ")[:180],
        "author": parts[2].rstrip(" ")[:120],
        "time": parts[3],
        "parents": parents,
    }


def history_page(rows: Sequence[HistoryRow], page: HistoryPage) -> Json | CommitNotRecent:
    """The page of rows (newest first) after the row page.before, at most page.limit of them, and whether more rows
    follow: {revisions, more}; CommitNotRecent when before is not one of rows. Pure."""
    at = 0
    if page.before is not None:
        ids = [row["id"] for row in rows]
        if page.before not in ids:
            return CommitNotRecent()
        at = ids.index(page.before) + 1
    return {"revisions": list(rows[at : at + page.limit]), "more": len(rows) > at + page.limit}
