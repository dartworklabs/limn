"""A HWP or Word document as a commit holds it: its paragraphs, one line each, so that line N is paragraph N.

Git sees a binary file. Its two versions are compared through these lines
(limn.revisions.paragraph_compare.paragraph_change).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.platform.paragraph_parts import (
    FILE_LIMIT,
    HasPassword,
    HasPasswordOrIsOld,
    IsDistributionCopy,
    PastLimit,
    Unreadable,
)
from limn.platform.paragraphs import read_paragraphs
from limn.revisions.image_service import GitRead
from limn.revisions.side_service import FileAt, FileTooLarge, NotAFile, NotRead, NotThere, file_at


@dataclass(frozen=True)
class ParagraphsAt:
    """The document's paragraphs in one commit as lines that each end in a newline, with the file's Git mode and the id of
    its content: two contents can hold the same paragraphs."""

    mode: str
    oid: str
    lines: tuple[bytes, ...] = field(repr=False)


# Why a commit's document gives no paragraphs. An Unreadable is a value here: its class is the reason.
Unread: TypeAlias = NotAFile | NotRead | FileTooLarge | Unreadable
ParagraphSide: TypeAlias = ParagraphsAt | NotThere | Unread


def paragraphs_at(read: GitRead, repo: Path, sha: str, rel: str) -> ParagraphSide:
    """The paragraphs of the document rel (repository-relative) as it is at commit sha, read within the limits of
    limn.platform.paragraph_parts."""
    match file_at(read, repo, sha, rel, FILE_LIMIT):
        case FileAt(mode, oid, raw):
            try:
                found = read_paragraphs(rel, raw)
            except Unreadable as refused:
                return refused
            except RecursionError:
                return PastLimit("the document nests too deep")
            return ParagraphsAt(mode, oid, tuple(paragraph.text.encode() + b"\n" for paragraph in found))
        case NotThere() | NotAFile() | NotRead() | FileTooLarge() as without:
            return without


def unread_json(why: Unread) -> dict[str, str | int]:
    """Why a side has no paragraphs, as the API says it: `reason`, and the two sizes of a file that is too large."""
    match why:
        case NotAFile():
            return {"reason": "not_a_file"}
        case NotRead():
            return {"reason": "source_unreadable"}
        case FileTooLarge(size, limit):
            return {"reason": "source_too_large", "bytes": size, "limit": limit}
        case PastLimit():
            return {"reason": "source_too_large"}
        case HasPassword():
            return {"reason": "document_password"}
        case HasPasswordOrIsOld():
            return {"reason": "document_password_or_old"}
        case IsDistributionCopy():
            return {"reason": "document_distribution"}
        case Unreadable():
            return {"reason": "document_damaged"}
