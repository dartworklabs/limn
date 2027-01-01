"""What a paper's server says of it (limn.documents.home_service, limn.pins.home_answer), as the home reads it."""

from collections.abc import Mapping
from dataclasses import dataclass

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int


@dataclass(frozen=True)
class Summary:
    """One paper now. updated and by are the version on screen's, cover its first page's image below the paper's address,
    opens whether there is something to read: a Markdown document has no pages.
    phase is the running build's, failed why the last one made no PDF (empty when it did), sync the reason why the
    remote is not followed (empty when it is). review is by login."""

    pins: int
    open: int
    review: Mapping[str, int]
    updated: str | None
    by: str | None
    cover: str | None
    opens: bool
    building: bool
    phase: str
    failed: str
    sync: str


def _count(value: object) -> int:
    """A count, 0 for anything else."""
    return value if is_int(value) and value > 0 else 0


def _text(value: object) -> str | None:
    """A text with something in it."""
    return value if is_text(value) and value else None


def _moment(value: object) -> str | None:
    """A moment as every stored one is written: this server's time, without its zone."""
    text = _text(value)
    return None if text is None else text[:19].replace("T", " ")


def _failure(last: object) -> str:
    """Why the last build made no PDF: the first of its errors."""
    if not is_object(last) or last.get("state") != "fail":
        return ""
    errors = last.get("errors")
    first = errors[0] if is_list(errors) and errors else None
    words = first.get("msg") if is_object(first) else None
    return (_text(words) or "빌드 기록을 확인하세요")[:300]


def _not_followed(sync: object) -> str:
    """Why the remote's new commits do not come in."""
    if not is_object(sync) or sync.get("state") not in ("blocked", "error") or sync.get("reason") == "build_failed":
        return ""
    return _text(sync.get("reason")) or "unexpected"


def summary_in(answer: object) -> Summary | None:
    """The summary in a paper server's answer; None for one that is no summary."""
    if not is_object(answer):
        return None
    review, build = answer.get("review"), answer.get("build")
    return Summary(
        pins=_count(answer.get("pins")),
        open=_count(answer.get("open")),
        review={login: _count(n) for login, n in review.items()} if is_object(review) else {},
        updated=_moment(answer.get("updated")),
        by=_text(answer.get("by")),
        cover=_text(answer.get("cover")),
        opens=answer.get("opens") is True or _text(answer.get("cover")) is not None,
        building=answer.get("building") is True,
        phase=(_text(build.get("phase")) or "") if is_object(build) else "",
        failed=_failure(answer.get("last_build")),
        sync=_not_followed(answer.get("sync")),
    )
