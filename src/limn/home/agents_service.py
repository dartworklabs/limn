"""The agents people connected to a home: the code a person reads off the page, the token a computer gets for it, and the
list of them (docs/handbook/home.md, §에이전트 연결).

A code is kept in memory only, as its hash: it is good once, for ten minutes, and gone when the home ends."""

import hashlib
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field

from limn.home.contracts import CannotDo
from limn.home.values import Login, ReasonCode, Words
from limn.security.token_parse import TokenRow

LETTERS = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # 30 that nobody mistakes for one another: a code of 12 has 58 bits
GROUPS, GROUP = 3, 4
GOOD_FOR = 600
AT_ONCE = 5  # codes one person may have waiting
WRONG_MOST = 10  # tries an address has in a minute
WITHIN = 60.0
LOOK_EVERY = 3.0  # seconds until the list of people is looked at again
HOME = Login("limn-home")  # who ends the agents of those who left, in the record of changes

TOO_MANY = CannotDo(
    ReasonCode("too_many_codes"), Words("아직 쓰지 않은 코드가 %d개 있습니다. 잠시 뒤 다시 만드세요." % AT_ONCE)
)
TOO_FAST = CannotDo(ReasonCode("too_many_tries"), Words("틀린 코드가 너무 많았습니다. 1분 뒤 다시 해 보세요."))
NOT_GOOD = CannotDo(
    ReasonCode("bad_code"), Words("쓸 수 없는 코드입니다. 이미 썼거나 10분이 지났습니다. 새 코드를 만드세요.")
)
NO_AGENT = CannotDo(ReasonCode("not_found"), Words("없는 에이전트입니다."))


def _hashed(code: str) -> str:
    """How a code is kept, so that no dump of this process shows one that works."""
    return hashlib.sha256(code.encode()).hexdigest()


@dataclass(frozen=True)
class _Waiting:
    """Whose code it is and when it stops working."""

    login: Login
    until: float


@dataclass
class Codes:
    """The codes that wait for a computer. clock only goes forward."""

    clock: Callable[[], float] = time.monotonic
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _waiting: dict[str, _Waiting] = field(default_factory=dict)  # by the code's hash
    _wrong: dict[str, "deque[float]"] = field(default_factory=dict)  # an address's wrong tries

    def _tidy(self, now: float) -> None:
        """Forget the codes that are over and the addresses that have been quiet for a minute."""
        self._waiting = {code: one for code, one in self._waiting.items() if one.until > now}
        self._wrong = {who: tries for who, tries in self._wrong.items() if tries[-1] > now - WITHIN}

    def new(self, login: Login) -> str | CannotDo:
        """A code for an agent of this person."""
        with self._lock:
            now = self.clock()
            self._tidy(now)
            if sum(one.login == login for one in self._waiting.values()) >= AT_ONCE:
                return TOO_MANY
            drawn = ["".join(secrets.choice(LETTERS) for _ in range(GROUP)) for _ in range(GROUPS)]
            self._waiting[_hashed("".join(drawn))] = _Waiting(login, now + GOOD_FOR)
            return "-".join(drawn)

    def take(self, code: str, caller: str) -> Login | CannotDo:
        """Whose code it is; from then on it is nobody's. caller is the address that tries."""
        with self._lock:
            now = self.clock()
            self._tidy(now)
            tries = self._wrong.get(caller, deque[float](maxlen=WRONG_MOST))
            if len(tries) == WRONG_MOST and tries[0] > now - WITHIN:
                return TOO_FAST
            held = self._waiting.pop(_hashed(code.replace("-", "").upper()), None)
            if held is None:
                tries.append(now)
                self._wrong[caller] = tries
                return NOT_GOOD
            return held.login


@dataclass(frozen=True)
class NewAgent:
    """A token just made. secret is shown to the computer that gets it, this once."""

    id: str
    login: Login
    secret: str


@dataclass(frozen=True)
class Agents:
    """The home's agents. rows are the tokens accepted now; create and revoke write them; may_have says whether a person
    may still have agents: the one who asked for a code may have been taken off the list since. None while the list cannot
    be read. forget takes those who left out of whatever else names them."""

    codes: Codes
    rows: Callable[[], Sequence[TokenRow]]
    create: Callable[[Login, str], tuple[TokenRow, str]]
    revoke: Callable[[str, Login], TokenRow | None]
    may_have: Callable[[Login], bool | None]
    forget: Callable[[], None] = lambda: None

    def redeem(self, code: str, device: str, caller: str) -> NewAgent | CannotDo:
        """Change a code for a token of the agent on device."""
        match self.codes.take(code, caller):
            case CannotDo() as why:
                return why
            case str() as login:
                return self.give(login, device) or NOT_GOOD

    def give(self, login: Login, device: str) -> NewAgent | None:
        """A token for an agent of login that is called device; None for who may have none."""
        if not self.may_have(login):
            return None
        row, secret = self.create(login, device)
        return NewAgent(row["id"], login, secret)

    def seen_by(self, login: Login, owns: bool) -> list[TokenRow]:
        """The agents a person may see: their own, and every one for an owner of the home."""
        return [row for row in self.rows() if owns or row.get("owner") == login]

    def take_away(self, wanted: str, login: Login, owns: bool) -> CannotDo | None:
        """End an agent's access, which is over when this returns. Nobody hears of an agent that is not theirs."""
        if all(row["id"] != wanted for row in self.seen_by(login, owns)):
            return NO_AGENT
        return NO_AGENT if self.revoke(wanted, login) is None else None

    def end_those_of_who_left(self) -> None:
        """Take the tokens of people who may no longer have agents for good, and the names of those who left. They are refused already, but would be good
        again for whoever holds one on the day the person comes back."""
        for row in self.rows():
            owner = row.get("owner")
            if owner is not None and self.may_have(Login(owner)) is False:
                self.revoke(row["id"], HOME)
        self.forget()

    def watch(self, ending: threading.Event) -> None:
        """Do so every few seconds: the list is changed by the papers' servers, by commands and by hand."""
        while not ending.wait(LOOK_EVERY):
            with suppress(OSError, ValueError):
                self.end_those_of_who_left()
