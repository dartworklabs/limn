"""One request to a home, and every way it can end. A secret goes over https, or to this account's own process."""

import http.client
import socket
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TypeAlias

from limn.connect.values import AgentToken, HomeAddress
from limn.platform.server_call import Answer, AnswerTooLong, call
from limn.platform.text import one_reason

# Is every socket listening on this loopback port this account's? (own_listener in instances.sh)
OwnListener: TypeAlias = Callable[[int], bool]


@dataclass(frozen=True)
class Reached:
    """The home answered, whatever it said. A redirect is an answer and is not followed."""

    answer: Answer


@dataclass(frozen=True)
class NotReached:
    """The request never arrived."""

    why: str


@dataclass(frozen=True)
class AnswerLost:
    """The request may have arrived, and no whole answer came back."""

    why: str


@dataclass(frozen=True)
class ForeignListener:
    """Another account's program listens on the loopback port, so nothing was sent."""

    port: int


@dataclass(frozen=True)
class TooLong:
    """The home answered with more than this computer takes."""


Asked: TypeAlias = Reached | NotReached | AnswerLost | ForeignListener | TooLong


@dataclass(frozen=True)
class HomeLine:
    """How this process talks to homes."""

    own_listener: OwnListener

    def ask(
        self,
        home: HomeAddress,
        method: str,
        path: str,
        token: AgentToken | None = None,
        body: Mapping[str, object] | None = None,
        patience: float = 30.0,
        most: int = 2_000_000,
    ) -> Asked:
        """Send one request. The home may be silent for `patience` seconds and take as long in all, and its answer may have
        `most` bytes."""
        if home.loopback() and not self.own_listener(home.port):
            if not _listening(home.port):
                return NotReached("nothing listens on port %d of this computer" % home.port)
            if not self.own_listener(home.port):  # it may have come up between the two questions
                return ForeignListener(home.port)
        bearer = None if token is None else token.text
        try:
            return Reached(call(home.url(), method, path, bearer, body, timeout=patience, limit=patience, most=most))
        except AnswerTooLong:
            return TooLong()
        except (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError) as error:
            return NotReached(one_reason(error))
        except (OSError, http.client.HTTPException) as error:
            return AnswerLost(one_reason(error) or type(error).__name__)


def _listening(port: int) -> bool:
    """Does anything accept connections on this loopback port?"""
    for host in ("127.0.0.1", "::1"):
        try:
            socket.create_connection((host, port), timeout=5).close()
        except OSError:
            continue
        return True
    return False
