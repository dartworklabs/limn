"""One request to a server that keeps the connection busy without coming to an end."""

import socket
import threading
import time
from collections.abc import Iterator

import pytest

from limn.administration.api_client_service import Answer, call


def drip(listener: socket.socket, head: bytes, stop: threading.Event) -> None:
    """Answer every connection with `head` and then a byte now and then until `stop`.

    `listener` has a timeout, so that a wait for a connection sees `stop`: macOS refuses to shut a listening socket
    down, and closing one does not end the wait on Linux.
    """
    while not stop.is_set():
        try:
            peer, _ = listener.accept()
        except TimeoutError:
            continue
        with peer:
            try:
                peer.recv(65536)
                peer.sendall(head)
                while not stop.wait(0.02):
                    peer.sendall(b" ")
            except OSError:
                pass


@pytest.fixture(params=["body", "body without a length", "headers"])
def slow_server(request) -> Iterator[str]:
    """The address of a server whose answer never ends."""
    head = {
        "body": b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n",
        "body without a length": b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n",
        "headers": b"HTTP/1.1 200 OK\r\nX-Slow: ",
    }[request.param]
    stop = threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(0.05)
        thread = threading.Thread(target=drip, args=(listener, head, stop))
        thread.start()
        yield "http://127.0.0.1:%d" % listener.getsockname()[1]
        stop.set()
        thread.join()


def test_an_answer_that_never_ends_is_given_up_at_the_limit(slow_server):
    """Each byte ends a silence, so only a limit on the whole answer ends the request; half an answer is none."""
    given: list[Answer | Exception] = []

    def ask() -> None:
        """Send the request and keep what came of it."""
        try:
            given.append(call(slow_server, "GET", "/", timeout=5, limit=0.3))
        except TimeoutError as over:
            given.append(over)

    began = time.monotonic()
    asking = threading.Thread(target=ask, daemon=True)
    asking.start()
    asking.join(5)
    assert [type(one) for one in given] == [TimeoutError]
    assert time.monotonic() - began < 4
