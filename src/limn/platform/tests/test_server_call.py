"""One request to a server that keeps the connection busy without coming to an end."""

import http.client
import socket
import threading
import time
from collections.abc import Iterator

import pytest

from limn.platform.server_call import Answer, AnswerTooLong, call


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


def one_answer(raw: bytes) -> tuple[str, threading.Thread, socket.socket]:
    """A server that gives its one caller `raw` and hangs up: its address, and what the test ends."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        """One connection."""
        peer, _ = listener.accept()
        with peer:
            peer.recv(65536)
            peer.sendall(raw)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return "http://127.0.0.1:%d" % listener.getsockname()[1], thread, listener


@pytest.mark.parametrize(
    ("raw", "ends"),
    [
        (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello", None),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\nhello!", AnswerTooLong),
        (b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nhello!", AnswerTooLong),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhel", http.client.IncompleteRead),
    ],
    ids=["fits", "longer", "longer without a length", "cut short"],
)
def test_an_answer_is_taken_whole_up_to_its_bound(raw, ends):
    """A caller with a bound gets the whole body or an exception, never a part of one."""
    address, thread, listener = one_answer(raw)
    with listener:
        if ends is None:
            assert call(address, "GET", "/", timeout=5, most=5) == Answer(200, b"hello")
        else:
            with pytest.raises(ends):
                call(address, "GET", "/", timeout=5, most=5)
        thread.join(5)
