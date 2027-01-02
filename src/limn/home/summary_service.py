"""The papers' summaries for the list: every paper's server is asked at once, those that do not answer in time are left
out, and an answer is good for a few seconds, whoever asks. A server that hangs costs the others nothing: it is asked one
thing at a time, for a few seconds, and the list waits for it once."""

import json
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

from limn.home.contracts import Condition, Listening, Starting, Stopped
from limn.home.forward_service import ANSWER_WAIT, AnswerLost, Forwarded, NotAnswering, forward
from limn.home.summary_parse import Summary, summary_in
from limn.home.values import PaperId

WAIT = 2.0  # the list does not wait longer for its slowest paper
PATIENCE = 10.0  # how long a paper's server has for its summary before it is asked again
GOOD_FOR = 5.0
ASKED_AT_ONCE = 32
KEY_HEADER = "X-Limn-Home-Key"  # limn.web.home_handler's
MOST = 1 << 20  # of a summary that is read

_loads: Callable[[str | bytes], object] = json.loads


class PaperDidNot(Exception):
    """A paper's server could not do what the home asked. Its text is the server's own word, if any."""


def ask_paper(
    socket: Path, key: str, method: str, name: str, body: object = None, patience: float = ANSWER_WAIT
) -> object:
    """The answer of a paper's server to one of the home's own questions (limn.web.home_handler)."""
    sent = b"" if body is None else json.dumps(body).encode()
    headers = [("Host", "localhost"), (KEY_HEADER, key)]
    if body is not None:
        headers.append(("Content-Type", "application/json"))
    try:
        with forward(socket, method, "/_home/" + name, headers, sent, patience) as answer:
            match answer:
                case NotAnswering():
                    raise PaperDidNot("it is not answering")
                case Forwarded(status=status, size=size):
                    text = b"".join(answer.pieces()) if size <= MOST else b""
    except AnswerLost as error:
        raise PaperDidNot(str(error)) from error
    if status != 200:
        raise PaperDidNot(text.decode("utf-8", "replace")[:300])
    try:
        return _loads(text)
    except ValueError as error:
        raise PaperDidNot("its answer is no JSON") from error


@dataclass(frozen=True)
class _Kept:
    """A summary and when it was given."""

    at: float
    summary: Summary


class Summaries:
    """The latest summary of each paper. condition says how a paper's server is doing, key is the home's for it."""

    def __init__(self, condition: Callable[[PaperId], Condition], key: str) -> None:
        """Nothing asked yet."""
        self._condition: Callable[[PaperId], Condition] = condition
        self._key: str = key
        self._lock: threading.Lock = threading.Lock()  # one round at a time: who comes meanwhile gets its answers
        self._kept: dict[PaperId, _Kept] = {}
        self._asking: dict[PaperId, Future[None]] = {}
        self._late: set[PaperId] = set()  # those the list has waited for in vain since they last answered
        self._pool: ThreadPoolExecutor = ThreadPoolExecutor(ASKED_AT_ONCE, thread_name_prefix="limn-summary")

    def _ask(self, paper: PaperId, socket: Path) -> None:
        """Ask one paper and keep what it says, also when nobody waits for it any more."""
        try:
            said = summary_in(ask_paper(socket, self._key, "GET", "summary", patience=PATIENCE))
        except PaperDidNot:
            said = None
        if said is not None:
            self._kept[paper] = _Kept(time.monotonic(), said)
            self._late.discard(paper)

    def of(self, papers: Sequence[PaperId]) -> dict[PaperId, Summary]:
        """The summaries of papers, none for one that did not answer in time. Every one is at most GOOD_FOR old."""
        with self._lock:
            now = time.monotonic()
            asked: dict[PaperId, Future[None]] = {}
            for paper in papers:
                kept = self._kept.get(paper)
                if kept is not None and now - kept.at < GOOD_FOR:
                    continue
                match self._condition(paper):
                    case Listening(socket=socket):
                        under_way = self._asking.get(paper)
                        if under_way is None or under_way.done():
                            under_way = self._asking[paper] = self._pool.submit(self._ask, paper, socket)
                        asked[paper] = under_way
                    case Starting() | Stopped():
                        self._kept.pop(paper, None)
                        self._late.discard(paper)
            wait([answer for paper, answer in asked.items() if paper not in self._late], timeout=WAIT)
            self._late.update(paper for paper, answer in asked.items() if not answer.done())
            good = time.monotonic() - GOOD_FOR - WAIT
            return {p: self._kept[p].summary for p in papers if p in self._kept and self._kept[p].at > good}

    def forget(self, paper: PaperId) -> None:
        """Ask paper anew at the next list."""
        self._kept.pop(paper, None)

    def close(self) -> None:
        """Ask nobody any more."""
        self._pool.shutdown(wait=False, cancel_futures=True)
