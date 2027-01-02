"""The permissions people gave to agents' programs in the browser, until the program fetches its token. Each is kept in
memory only, as the hash of its code: it is good once, for a few minutes, and for the program that asked."""

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from limn.home.grants_parse import Ask, Exchange, NotTaken
from limn.home.values import Login

GOOD_FOR = 300  # a person whose agent runs on another computer carries the code over by hand
AT_ONCE = 20  # permissions of one person that wait; the oldest gives way
NOT_GOOD = NotTaken("invalid_grant", "the code was used, is over, or belongs to another request")


@dataclass(frozen=True)
class Granted:
    """Whose agent a program may be, and under which name."""

    login: Login
    device: str


@dataclass(frozen=True)
class _Waiting:
    """A permission, what it was given for, and when it is over."""

    granted: Granted
    ask: Ask
    until: float


@dataclass
class Grants:
    """The permissions that wait. clock only goes forward."""

    clock: Callable[[], float] = time.monotonic
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _waiting: dict[str, _Waiting] = field(default_factory=dict)  # by the code's hash, the oldest first

    def give(self, login: Login, ask: Ask) -> str:
        """Keep what a person allowed; the code for the program."""
        code = secrets.token_urlsafe(32)
        with self._lock:
            now = self.clock()
            self._waiting = {key: one for key, one in self._waiting.items() if one.until > now}
            own = [key for key, one in self._waiting.items() if one.granted.login == login]
            for key in own[: len(own) - AT_ONCE + 1]:
                del self._waiting[key]
            self._waiting[_hashed(code)] = _Waiting(Granted(login, ask.client.name), ask, now + GOOD_FOR)
        return code

    def keep(self, may: Callable[[Login], bool]) -> None:
        """End the codes of everybody else, so that none is good again when a person comes back."""
        with self._lock:
            self._waiting = {key: one for key, one in self._waiting.items() if may(one.granted.login)}

    def take(self, brought: Exchange) -> Granted | NotTaken:
        """What the code stands for. Whoever brings it, it is over after this: a code that was seen by another is then of
        no use to either."""
        with self._lock:
            held = self._waiting.pop(_hashed(brought.code), None)
        if held is None or held.until <= self.clock():
            return NOT_GOOD
        ask = held.ask
        proved = base64.urlsafe_b64encode(hashlib.sha256(brought.verifier.encode()).digest()).decode().rstrip("=")
        fits = (
            brought.client == ask.client.id
            and brought.redirect in (None, ask.redirect.uri)
            and hmac.compare_digest(proved, ask.challenge)
        )
        return held.granted if fits else NOT_GOOD


def _hashed(code: str) -> str:
    """How a code is kept, so that no dump of this process shows one that works."""
    return hashlib.sha256(code.encode()).hexdigest()
