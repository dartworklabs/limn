"""One answer for the requests that were already waiting for it.

When a pin changes, every open viewer asks for the same list within seconds, and each answer is a computation over
every stored pin. The requests that wait at the same moment for the same thing can be given one computation's answer.
Nothing here decides that an old answer is still good: an answer is given only to requests that arrived before its
computation began, so each request is told something that was true after it asked - as it was when it computed the
answer itself. There is no invalidation to get wrong, and a client that reads after its own write sees that write.
"""

import threading
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Generic, TypeVar

Answer = TypeVar("Answer")


@dataclass
class _Computation(Generic[Answer]):
    """One computation of one key: when it began, and its answer once it has one (None while it runs, and for good
    when it failed)."""

    began: int
    answer: Answer | None = None


class SharedAnswers(Generic[Answer]):
    """One run's shared answers, by key; an answer is never None. The key must hold everything the answer depends on
    that differs between two requests - for whom it is above all: whoever arrives with the same key is given the same
    value, which none of them may change. An answer that depends on the principal is not shared at all.

    At most one computation of a key runs at a time. The last finished answer, of whichever key, stays for the
    requests that arrived before it began and are still queued for a computation slot (limn.web.handler.READ_SLOTS);
    it is one answer, replaced by the next. Times are time.monotonic_ns()."""

    def __init__(self, clock: Callable[[], int] = time.monotonic_ns) -> None:
        """Nothing running and nothing kept."""
        self._clock: Callable[[], int] = clock
        self._changed: threading.Condition = threading.Condition()
        self._running: dict[Hashable, _Computation[Answer]] = {}
        self._last: tuple[Hashable, _Computation[Answer]] | None = None

    def answer(self, key: Hashable, arrived: int, compute: Callable[[], Answer]) -> Answer:
        """compute()'s answer, or that of another request's compute for key which began after `arrived` (this
        request's own arrival; the two are never called equal, for a clock may tick slowly).

        A computation of key that is running is waited for even when it began too early to be used: running a
        second beside it would slow both, and those who wait for it then share the one after it. An exception of
        compute() reaches the request that ran it alone; the others go on as if it had not run."""
        with self._changed:
            while True:
                if self._last is not None and self._last[0] == key and self._last[1].began > arrived:
                    ready = self._last[1].answer
                    if ready is not None:
                        return ready
                other = self._running.get(key)
                if other is None:
                    break
                while self._running.get(key) is other:
                    self._changed.wait()
                if other.answer is not None and other.began > arrived:
                    return other.answer
            mine = self._running[key] = _Computation(self._clock())
        try:
            mine.answer = compute()
            return mine.answer
        finally:
            with self._changed:
                del self._running[key]
                if mine.answer is not None:
                    self._last = (key, mine)
                self._changed.notify_all()
