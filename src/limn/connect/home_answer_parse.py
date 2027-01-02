"""What a home answers to the requests of this computer, read into values. Everything here came over the network."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from limn.connect.address_parse import paper_id
from limn.connect.values import (
    AgentToken,
    HomeAddress,
    KnownPaper,
    PaperAt,
    Release,
    ReleaseNumber,
    Repository,
    TokenText,
)
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text

_loads: Callable[[bytes], object] = json.loads
_TOKEN = re.compile(r"limn_[A-Za-z0-9_-]{16,400}")
_RELEASE = re.compile(r"([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,4})", re.ASCII)
_SHOWN = (
    "source",
    "branch",
    "state",
    "step",
    "answering",
    "stopped",
    "error",
    "open",
    "review",
    "updated",
    "building",
    "stale",
)


@dataclass(frozen=True)
class NotAHome:
    """The answer is not one a home gives."""


@dataclass(frozen=True)
class Redeemed:
    """The token a one-time code was exchanged for, and the person it works for."""

    token: AgentToken
    person: str


@dataclass(frozen=True)
class Refusal:
    """A Limn server's refusal: its sentence, and its code when it has one."""

    sentence: str
    code: str


@dataclass(frozen=True)
class ListedPaper:
    """A paper of a home, and what an agent is shown of it."""

    known: KnownPaper
    shown: dict[str, object]


def json_answer(body: bytes) -> object:
    """The JSON value of a body, or None when it holds none that can be read."""
    try:
        return _loads(body)
    except (ValueError, RecursionError):
        return None


def one_line(value: object, most: int = 300) -> str:
    """A text of the server on one line, without characters that act on a terminal; empty for anything else."""
    if not is_text(value):
        return ""
    line = " ".join("".join(char if char.isprintable() else " " for char in value[: 4 * most]).split())
    return line if len(line) <= most else line[: most - 1] + "…"


def redeem_answer(body: bytes) -> Redeemed | NotAHome:
    """The answer of POST /api/agents/redeem."""
    answer = json_answer(body)
    if not is_object(answer):
        return NotAHome()
    token = answer.get("token")
    if not is_text(token) or not _TOKEN.fullmatch(token):
        return NotAHome()
    return Redeemed(AgentToken(TokenText(token)), one_line(answer.get("name")) or one_line(answer.get("login")))


def release(text: str) -> Release | None:
    """The released version that `text` is, or None for anything else, a version between two releases among it."""
    found = _RELEASE.fullmatch(text)
    if found is None:
        return None
    return Release((ReleaseNumber(int(found[1])), ReleaseNumber(int(found[2])), ReleaseNumber(int(found[3]))))


def version_answer(body: bytes) -> Release | None:
    """The answer of GET /api/version."""
    answer = json_answer(body)
    version = answer.get("version") if is_object(answer) and answer.get("name") == "limn" else None
    return release(version) if is_text(version) else None


def papers_answer(body: bytes, home: HomeAddress) -> tuple[ListedPaper, ...] | NotAHome:
    """The answer of GET /api/papers. An entry without an id that fits an address is left out."""
    answer = json_answer(body)
    rows = answer.get("papers") if is_object(answer) else None
    if not is_list(rows):
        return NotAHome()
    return tuple(paper for row in rows if (paper := _paper(row, home)) is not None)


def refusal_answer(body: bytes) -> Refusal | None:
    """What a Limn server says with a status that is no success, or None when the body is not in its form."""
    answer = json_answer(body)
    if not is_object(answer) or not is_text(answer.get("error")):
        return None
    return Refusal(one_line(answer.get("error")), one_line(answer.get("reason"), 60))


def _paper(row: object, home: HomeAddress) -> ListedPaper | None:
    """One entry of the list."""
    if not is_object(row):
        return None
    name, main, repository = row.get("id"), row.get("main"), row.get("repository")
    named = paper_id(name) if is_text(name) else None
    if named is None:
        return None
    at = PaperAt(home, named)
    shown: dict[str, object] = {
        "address": at.url(),
        "id": named,
        "title": one_line(row.get("title")),
        "repository": one_line(repository) or None,
        "main": one_line(main),
    }
    for field in _SHOWN:
        value = row.get(field)
        if isinstance(value, (bool, int)):
            shown[field] = value
        elif line := one_line(value):
            shown[field] = line
    known = KnownPaper(
        at,
        Repository(repository.lower()) if is_text(repository) and repository else None,
        PurePosixPath(main if is_text(main) else "."),
    )
    return ListedPaper(known, shown)
