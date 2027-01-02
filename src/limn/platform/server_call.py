"""One HTTP request to a Limn server, for commands that talk to a running instance.

The request goes straight to the address it was given: no proxy from the environment and no redirect is followed, so a
token is never handed to a host the caller did not name.
"""

import http.client
import json
import socket
import threading
import time
from collections.abc import Generator, Mapping
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Answer:
    """What the server answered: the HTTP status and the undecoded body."""

    status: int
    body: bytes


class AnswerTooLong(Exception):
    """The server sent more than the caller takes."""


@contextmanager
def _over_by(wire: socket.socket, moment: float) -> Generator[None]:
    """Whatever the block still reads from `wire` ends at `moment` of the monotonic clock, with a TimeoutError. The
    time limit of a socket only bounds one silence: an answer that comes a byte at a time would never end."""
    over = threading.Event()

    def end() -> None:
        """Cut the connection under the reader. The plain socket's shutdown leaves the state of TLS to its thread."""
        over.set()
        with suppress(OSError):
            socket.socket.shutdown(wire, socket.SHUT_RDWR)

    timer = threading.Timer(max(moment - time.monotonic(), 0), end)
    timer.daemon = True
    timer.start()
    try:
        yield
    except (OSError, http.client.HTTPException) as cut:
        if over.is_set():
            raise TimeoutError("the answer did not end in time") from cut
        raise
    finally:
        timer.cancel()
    if over.is_set():  # an answer without a length looks whole wherever it is cut
        raise TimeoutError("the answer did not end in time")


def call(
    base: str,
    method: str,
    path: str,
    token: str | None = None,
    body: Mapping[str, object] | None = None,
    timeout: float = 30.0,
    limit: float = 120.0,
    most: int | None = None,
) -> Answer:
    """Send one request to `base` (http or https, a path prefix is kept) and read the whole answer. A redirect is an
    answer like any other. `timeout` is how long the server may be silent, `limit` how long the whole answer may take, in
    seconds. Raises OSError or http.client.HTTPException when there is no complete answer, ValueError for an address
    that names no http(s) host, and AnswerTooLong when the body has more than `most` bytes."""
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("not an http or https address: %s" % base)
    connect = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode("utf-8")
    end = time.monotonic() + limit
    with closing(connect(parts.hostname, parts.port, timeout=min(timeout, limit))) as connection:
        connection.connect()
        with _over_by(connection.sock, end):
            connection.request(method, parts.path.rstrip("/") + path, payload, headers)
            response = connection.getresponse()
            return Answer(response.status, response.read() if most is None else _read_up_to(response, most))


def _read_up_to(response: http.client.HTTPResponse, most: int) -> bytes:
    """The whole body, which has at most `most` bytes. Raises AnswerTooLong when there is more, and IncompleteRead when
    the connection ended before the promised length, as a read without a size does."""
    body = response.read(most + 1)
    if len(body) > most:
        raise AnswerTooLong("the answer is longer than %d bytes" % most)
    if response.length:  # a read with a size does not report what the header promised and never came
        raise http.client.IncompleteRead(body, response.length)
    return body
