"""A request handed on to a paper's server and its answer handed back (docs/handbook/home.md, §전달). Every header on
both ways is one this file names: what a client says of its identity never gets through."""

import contextlib
import http.client
from collections.abc import Generator, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.platform.unix_connection import UnixConnection

Headers = Sequence[tuple[str, str]]

# What a paper's server reads of a request. Who sent it the home says itself.
TO_PAPER = (
    "Host",
    "Origin",
    "Sec-Fetch-Site",
    "Authorization",
    "Content-Type",
    "Accept",
    "Accept-Encoding",
    "Accept-Language",
    "If-None-Match",
    "Range",
)
FROM_PAPER = frozenset(
    {
        "content-type",
        "content-length",
        "content-encoding",
        "content-disposition",
        "cache-control",
        "etag",
        "vary",
        "location",
        "retry-after",
        "www-authenticate",
        "x-content-type-options",
        "x-frame-options",
        "x-limn-reason",
        "content-security-policy",
        "cross-origin-resource-policy",
        "service-worker-allowed",
    }
)
PIECE = 1 << 16
CONNECT_WAIT = 5.0
# An answer takes as long as what it waits for: closing a pin may wait for a pull and a figure's build. A server that is
# gone closes its socket at once, so this only bounds one that hangs.
ANSWER_WAIT = 1200.0


@dataclass(frozen=True)
class NotAnswering:
    """The paper's server took no connection: the request was not seen by anyone."""


class AnswerLost(ConnectionError):
    """The server went away with the request: nobody knows whether it was done, so the client's connection ends too."""


@dataclass(frozen=True)
class Forwarded:
    """A paper server's answer: its status and headers, and its body still to be read."""

    status: int
    headers: tuple[tuple[str, str], ...]
    size: int
    response: http.client.HTTPResponse

    def pieces(self) -> Iterator[bytes]:
        """The body. AnswerLost when it ends early."""
        left = self.size
        while left > 0:
            piece = self.response.read(min(left, PIECE))
            if not piece:
                raise AnswerLost("the paper's server ended inside its answer")
            left -= len(piece)
            yield piece


@contextlib.contextmanager
def forward(
    socket: Path, method: str, target: str, headers: Headers, body: bytes, patience: float = ANSWER_WAIT
) -> Generator[Forwarded | NotAnswering, None, None]:
    """Ask the server at socket, once and never again: a request that may have been done is not repeated here. headers are
    the request's own (TO_PAPER) and what the home adds. AnswerLost when no answer comes back, or none for patience
    seconds."""
    connection = UnixConnection(str(socket), CONNECT_WAIT)
    try:
        try:
            connection.connect()
        except OSError:
            yield NotAnswering()
            return
        connection.sock.settimeout(patience)
        try:
            connection.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            for name, value in headers:
                connection.putheader(name, value)
            connection.putheader("Content-Length", str(len(body)))
            connection.putheader("Connection", "close")
            connection.endheaders(body or None)
            response = connection.getresponse()
        except (OSError, http.client.HTTPException) as error:
            raise AnswerLost(str(error)) from error
        kept = tuple((name, value) for name, value in response.getheaders() if name.lower() in FROM_PAPER)
        yield Forwarded(response.status, kept, response.length or 0, response)
    finally:
        connection.close()
