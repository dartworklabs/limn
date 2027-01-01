"""Connect this computer to a home: exchange a one-time code for a token, and keep the token privately."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.connect.home_answer_parse import NotAHome, Redeemed, redeem_answer, refusal_answer
from limn.connect.home_call_service import AnswerLost, Asked, ForeignListener, HomeLine, NotReached, Reached, TooLong
from limn.connect.links_store import Links, Unusable
from limn.connect.values import HomeAddress
from limn.platform.server_call import Answer
from limn.platform.text import one_reason

# Why a token must not be written at a path, or None when it may: a git work tree would publish it.
TokenPlaceRefusal: TypeAlias = Callable[[Path], str | None]

# What a server answers that has no such address, or that asks who calls before it looks: a server of one paper.
_NO_SUCH_CALL = frozenset(
    {"not_found", "unauthenticated", "headerless", "loopback_agent_off", "not_allowed", "not_member"}
)


@dataclass(frozen=True)
class Connected:
    """The home gave a token for `person`, and it is in the file `token_file`."""

    person: str
    token_file: Path


@dataclass(frozen=True)
class CodeRefused:
    """The home does not take the code; `sentence` is its own word on it."""

    sentence: str


@dataclass(frozen=True)
class TooManyTries:
    """The home takes no further code from this computer for a while."""


@dataclass(frozen=True)
class Redirected:
    """The address sends callers elsewhere."""


@dataclass(frozen=True)
class HomeTrouble:
    """The home, or what stands before it, failed with this HTTP status."""

    status: int


@dataclass(frozen=True)
class TokenNotKept:
    """The home gave a token and it could not be written."""

    why: str


NoToken: TypeAlias = (
    CodeRefused | TooManyTries | Redirected | HomeTrouble | NotAHome | NotReached | AnswerLost | ForeignListener
)
Connection: TypeAlias = Connected | TokenNotKept | Unusable | NoToken


def connect(
    line: HomeLine, links: Links, home: HomeAddress, code: str, device: str, refusal: TokenPlaceRefusal
) -> Connection:
    """Exchange `code` at `home` and keep the token. Whether the token can be kept is looked at first, since a code works
    once. Raises OSError when the folder of the tokens cannot be made."""
    path = links.path(home)
    why = refusal(path)
    if why is not None:
        return Unusable(why)
    unusable = links.prepare()
    if unusable is not None:
        return unusable
    redeemed = _redeemed(line.ask(home, "POST", "/api/agents/redeem", body={"code": code, "device": device}))
    match redeemed:
        case Redeemed(token, person):
            try:
                links.keep(home, token)
            except OSError as error:
                return TokenNotKept(one_reason(error))
            return Connected(person, path)
        case (
            CodeRefused()
            | TooManyTries()
            | Redirected()
            | HomeTrouble()
            | NotAHome()
            | NotReached()
            | AnswerLost()
            | ForeignListener()
        ):
            return redeemed


def _redeemed(asked: Asked) -> Redeemed | NoToken:
    """What became of the exchange."""
    match asked:
        case Reached(answer):
            return _answered(answer)
        case TooLong():
            return NotAHome()
        case NotReached() | AnswerLost() | ForeignListener():
            return asked


def _answered(answer: Answer) -> Redeemed | NoToken:
    """What the home said to the code."""
    if 200 <= answer.status < 300:
        return redeem_answer(answer.body)
    if 300 <= answer.status < 400:
        return Redirected()
    if answer.status == 429:
        return TooManyTries()
    if answer.status >= 500:
        return HomeTrouble(answer.status)
    refusal = refusal_answer(answer.body)
    if refusal is None or refusal.code in _NO_SUCH_CALL:
        return NotAHome()
    return CodeRefused(refusal.sentence)
