"""How long a client may take (limn.web.pace), decided with a clock that a test moves: test_admitted_http.py lets real
clients be slow against the same rules.

Run: uv run pytest -q src/limn/web/tests/test_pace.py
"""

import io

import pytest

from limn.web import pace


class Connection:
    """A socket that remembers the time limit it was given and hands out what it was made with."""

    def __init__(self, sent: bytes = b"") -> None:
        """Hold `sent` as what the client sent."""
        self.limit: float | None = None
        self._sent = sent

    def settimeout(self, limit: float) -> None:
        """Take the limit of the next call."""
        self.limit = limit

    def makefile(self, mode: str, buffering: int) -> io.BytesIO:
        """The unbuffered input."""
        assert (mode, buffering) == ("rb", 0)
        return io.BytesIO(self._sent)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time pace.py reads, a list of one number that the test sets."""
    now = [1000.0]
    monkeypatch.setattr(pace.time, "monotonic", lambda: now[0])
    return now


def limits(kept: pace.Pace, connection: Connection) -> tuple[float | None, float | None]:
    """The socket's time limit during one step and after it."""
    with kept.step():
        during = connection.limit
    return during, connection.limit


def test_a_transfer_has_the_timeout_and_the_time_of_its_size(clock: list[float]) -> None:
    """1,000 bytes at 100 a second with a timeout of 30 may last 40 seconds; one step never waits longer than 30."""
    connection = Connection()
    kept = pace.Pace(connection, 30, 100)
    kept.begin(1000)
    for passed, during in ((0, 30), (9, 30), (15, 25), (39.5, 0.5)):
        clock[0] = 1000.0 + passed
        assert limits(kept, connection) == (during, 30), passed
    clock[0] = 1040.0
    with pytest.raises(TimeoutError), kept.step():
        pytest.fail("a step was allowed after the transfer's time")


def test_the_head_of_a_request_has_the_timeout_from_its_first_bytes(clock: list[float]) -> None:
    """Waiting for a request is no transfer. What arrives first begins one, which later steps do not lengthen."""
    connection = Connection()
    kept = pace.Pace(connection, 30, 100)
    kept.await_request()
    clock[0] = 1025.0  # the first step ended now
    assert limits(kept, connection) == (30, 30)
    clock[0] = 1045.0
    assert limits(kept, connection) == (10, 30)
    clock[0] = 1055.0
    with pytest.raises(TimeoutError), kept.step():
        pytest.fail("a step was allowed after the head's time")


def test_the_next_request_on_a_connection_is_waited_for_anew(clock: list[float]) -> None:
    """The end of an earlier transfer's time does not cut a connection that is only waiting."""
    connection = Connection()
    kept = pace.Pace(connection, 30, 100)
    kept.begin(0)
    clock[0] = 1029.0
    kept.await_request()
    clock[0] = 1031.0
    assert limits(kept, connection) == (30, 30)


def test_a_step_that_fails_leaves_the_sockets_own_limit(clock: list[float]) -> None:
    """The limit is put back, and a step that brought nothing begins no transfer."""
    connection = Connection()
    kept = pace.Pace(connection, 30, 100)
    kept.begin(0)
    clock[0] = 1020.0
    with pytest.raises(ConnectionResetError), kept.step():
        assert connection.limit == 10
        raise ConnectionResetError
    assert connection.limit == 30


def test_the_input_reads_what_the_client_sent_step_by_step(clock: list[float]) -> None:
    """The first read begins the transfer whose time then runs out for the next one."""
    connection = Connection(b"GET / HTTP/1.1\r\n" + b"x" * 500_000)
    kept = pace.Pace(connection, 30, 100)
    reader = kept.reader()
    assert reader.readline() == b"GET / HTTP/1.1\r\n"
    clock[0] = 1031.0
    with pytest.raises(TimeoutError):
        reader.read(500_000)  # more than any buffer holds
