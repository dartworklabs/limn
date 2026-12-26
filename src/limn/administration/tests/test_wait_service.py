"""`limn wait` against an HTTP server: what it asks, how often, what it survives, and what ends it at once.

The server is a real socket; only the clock is made up, so an hour of waiting takes no time.
"""

import json
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from limn.administration import wait_service
from limn.administration.wait_service import (
    Advice,
    Clock,
    Failed,
    Gone,
    Limits,
    NobodyListens,
    NoNewPins,
    NoToken,
    Target,
    Token,
    TokenUnusable,
    wait_for_pins,
)
from limn.administration.wait_values import PinNumber, Ready, Stamp

NOW = 1_800_000_000.0
AGENT = {"login": "agent:agent", "role": "agent"}


def record(number, **fields):
    """One row of GET /api/pins, made long ago by a person."""
    return {"id": number, "at": "2026-01-02 10:00:00", "by": {"login": "alice@example.com"}, **fields}


class Script:
    """A Limn server that follows a script, and the clock that drives it: `at` maps a second to what happens then."""

    def __init__(self):
        """Start with an agent caller, no pins, and nothing planned."""
        self.now = 0.0
        self.me, self.rev, self.pins = AGENT, "r0", []
        self.status, self.plan, self.asked, self.tokens = 200, {}, [], []
        self.latency = 0.0  # seconds every answer takes

    def sleep(self, seconds):
        """Move the clock on, running every planned step whose time has come."""
        self.now += seconds
        for second in sorted(second for second in self.plan if second <= self.now):
            self.plan.pop(second)()

    def set_pins(self, *pins):
        """Replace the pin list, which changes its revision."""
        self.pins, self.rev = list(pins), self.rev + "+"

    def answer(self, status):
        """Answer every request with this status from now on."""
        self.status = status

    def clock(self):
        """The script's clock in the form the loop takes."""
        return Clock(lambda: self.now, lambda: NOW + self.now, self.sleep)


@pytest.fixture
def script() -> Iterator[tuple[Script, str]]:
    """A running scripted server -> (its script, its address)."""
    state = Script()

    class Handler(BaseHTTPRequestHandler):
        """Answers the two routes `limn wait` may ask."""

        def do_GET(self):
            """The scripted status, with the identity and revision or the pin list."""
            state.asked.append((state.now, self.path))
            state.now += state.latency
            state.tokens.append(self.headers.get("Authorization"))
            routes = {"/api/meta?light=1": {"me": state.me, "pins_rev": state.rev}, "/api/pins": state.pins}
            body = json.dumps(routes[self.path]).encode() if state.status == 200 else b"{}"
            self.send_response(state.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002 - the name the base class uses
            """Keep the test output free of request lines."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield state, "http://127.0.0.1:%d" % server.server_port
    server.shutdown()
    thread.join()
    server.server_close()


def target(base, choice=None, same_clock=False):
    """The scripted server as a target, asked with the test's token unless told otherwise."""
    advice = Advice(refused="make another token", tokenless="limn token create paper", away="limn status paper")
    return Target("paper", lambda: base, lambda _address: choice or Token("limn_test"), same_clock, advice)


def wait(script, choice=None, quiet=300, timeout=3600, same_clock=False):
    """Run the loop against the script until it ends."""
    state, base = script
    return wait_for_pins(target(base, choice, same_clock), Limits(quiet, timeout), state.clock())


def test_it_returns_once_the_person_stopped_for_the_quiet_time(script):
    """Pins added one by one keep pushing the end back; all of them are reported, five minutes after the last."""
    state, _ = script
    state.plan = {
        60: lambda: state.set_pins(record(1)),
        240: lambda: state.set_pins(record(1), record(2, at="2026-01-02 10:03:00")),
    }
    assert wait(script) == Ready((PinNumber(1), PinNumber(2)))
    assert 540 <= state.now <= 560


def test_the_pin_list_is_read_only_when_the_revision_changed_and_no_faster_than_every_ten_seconds(script):
    """An hour without a change costs one pin list, and the small question at most 361 times."""
    state, _ = script
    assert wait(script) == NoNewPins()
    lists = [path for _, path in state.asked if path == "/api/pins"]
    metas = [when for when, path in state.asked if path != "/api/pins"]
    assert len(lists) == 1
    assert len(metas) <= 361
    assert all(later - earlier >= 10 for earlier, later in zip(metas, metas[1:], strict=False))


@pytest.mark.parametrize(("timeout", "asked"), [(25, [0, 10, 25]), (20, [0, 20]), (19, [0, 19]), (7, [0])])
def test_the_last_question_is_asked_when_the_time_is_up(script, timeout, asked):
    """It ends on time with a fresh answer, and never asks twice within ten seconds."""
    state, _ = script
    assert wait(script, timeout=timeout) == NoNewPins()
    assert state.now == timeout
    assert [when for when, path in state.asked if path != "/api/pins"] == asked


def test_a_pin_claimed_just_before_the_end_is_not_reported(script):
    """The quiet time ends after the last round but one; the answer that decides is the one at the end."""
    state, _ = script
    state.set_pins(record(3))
    state.plan = {22: lambda: state.set_pins(record(3, claim_until=NOW + 9000))}
    assert wait(script, quiet=24, timeout=25) == NoNewPins()


@pytest.mark.parametrize("latency", [0.4, 14.0])
def test_a_limit_a_minute_over_the_quiet_time_is_enough(script, latency):
    """The shortest limit the command takes with an address, so short runs repeated by address do report an old pin."""
    state, _ = script
    state.latency = latency
    state.set_pins(record(3))
    assert wait(script, quiet=300, timeout=360) == Ready((PinNumber(3),))


def test_the_time_an_answer_took_is_not_quiet_time(script):
    """A person may have touched the pin while the server was still answering."""
    state, _ = script
    state.latency = 4.0
    state.set_pins(record(3))
    assert wait(script, quiet=6, timeout=60) == Ready((PinNumber(3),))
    assert state.now >= 8 + 6


def test_a_slow_round_does_not_cost_the_last_one(script):
    """Rounds are ten seconds apart from start to start, so a pin claimed at eight seconds is seen at twelve."""
    state, _ = script
    state.latency = 1.5
    state.set_pins(record(3))
    state.plan = {8: lambda: state.set_pins(record(3, claim_until=NOW + 9000))}
    assert wait(script, quiet=11, timeout=12) == NoNewPins()


@pytest.mark.parametrize("latency", [9.0, 11.0])
def test_the_questions_of_the_last_round_share_one_allowance(script, latency):
    """The pin list gets only what the small question left of the ten seconds, and is not asked for when nothing is."""
    state, base = script
    state.latency = latency
    state.set_pins(record(3))
    given = []
    real = wait_service.ask

    def noted(target, path, patience):
        """Note the time each request may take, then send it."""
        given.append(patience)
        return real(target, path, patience)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(wait_service, "ask", noted)
        wait((state, base), quiet=0, timeout=1)
    assert given == [pytest.approx(10.0), pytest.approx(1.0)][: 2 if latency < 10 else 1]


def test_an_old_pin_is_reported_at_once_when_both_read_the_same_clock(script):
    """A pin made before the command started, long quiet, does not cost another five minutes on the same machine."""
    state, _ = script
    state.set_pins(record(4))
    assert wait(script, same_clock=True) == Ready((PinNumber(4),))
    assert state.now == 0


def test_a_restart_is_survived(script):
    """Refused by the proxy for two minutes, then back: the pin made after the restart is reported."""
    state, _ = script
    state.plan = {30: lambda: state.answer(502), 150: lambda: (state.answer(200), state.set_pins(record(9)))}
    assert wait(script) == Ready((PinNumber(9),))


def test_a_closed_port_is_waited_for_and_given_up_when_it_never_opens(script):
    """No server at all ends after two minutes instead of the whole hour, and says so."""
    state, _ = script
    result = wait(script, NobodyListens())
    assert isinstance(result, Failed)
    assert "did not answer" in result.why
    assert 120 <= state.now < 140
    assert state.asked == []


@pytest.mark.parametrize("status", [401, 403, 404, 302])
def test_a_refusal_ends_it_at_once(script, status):
    """A refused token, another kind of server and a sign-in redirect are not waited out."""
    state, _ = script
    state.answer(status)
    result = wait(script)
    assert isinstance(result, Failed)
    assert state.now == 0
    assert "limn_test" not in result.why


def test_a_token_revoked_while_waiting_ends_it(script):
    """The refusal counts after a good start too."""
    state, _ = script
    state.plan = {50: lambda: state.answer(401)}
    assert isinstance(wait(script), Failed)
    assert state.now == 50


def test_a_server_that_moves_is_asked_where_it_is_now(script):
    """An instance given another port while the command waits is found there, and the token goes to that address only."""
    state, base = script
    state.set_pins(record(3))
    moved = {"to": "http://127.0.0.1:1"}
    sent = []
    state.plan = {30: lambda: moved.update(to=base)}
    still = target(base)
    here = Target("paper", lambda: moved["to"], lambda at: sent.append(at) or Token("limn_test"), False, still.advice)
    assert wait_for_pins(here, Limits(0, 600), state.clock()) == Ready((PinNumber(3),))
    assert state.now == 30
    assert sent == ["http://127.0.0.1:1"] * 3 + [base] * 2


def test_an_instance_that_is_removed_ends_it_with_the_reason(script):
    """Nobody comes back at the address of an instance without a config."""
    state, base = script
    there = {"is": base}
    state.plan = {20: lambda: there.update({"is": Gone("no config found")})}
    here = Target("paper", lambda: there["is"], lambda _at: NoToken(), False, target(base).advice)
    assert wait_for_pins(here, Limits(300, 3600), state.clock()) == Failed("no config found")
    assert state.now == 20


def test_a_failure_names_what_to_do_next(script):
    """A refused token, a missing one and a server that is away need different things."""
    state, _ = script
    state.answer(401)
    assert "make another token" in wait(script).why
    assert "limn token create paper" in wait(script, NoToken()).why
    state.answer(503)
    assert "limn status paper" in wait(script).why


def test_an_unusable_token_is_never_sent(script):
    """The reason is reported and the server is not asked."""
    state, _ = script
    assert wait(script, TokenUnusable("not this account's port")) == Failed("not this account's port")
    assert state.asked == []


def test_a_caller_the_server_takes_for_a_person_is_told_to_use_a_token(script):
    """Without an agent identity an answered pin could not be told from an unanswered one."""
    state, _ = script
    state.me = {"login": "alice@example.com", "role": "owner"}
    result = wait(script, NoToken())
    assert isinstance(result, Failed)
    assert "limn token create" in result.why
    assert state.tokens == [None]


def test_a_pin_claimed_by_another_agent_comes_back_when_the_claim_runs_out(script):
    """The end of a claim changes no revision, so the loop looks at the clock, not only at the server."""
    state, _ = script
    state.set_pins(record(6, claim_until=NOW + 1000))
    assert wait(script) == Ready((PinNumber(6),))
    assert 1000 <= state.now <= 1010


def test_the_time_limit_ends_it_while_the_person_still_writes(script):
    """A person who never pauses does not hold the command past its limit."""
    state, _ = script
    alice = {"login": "alice@example.com"}
    edits = {second: f"2026-01-02 11:{second // 60:02d}:00" for second in range(0, 1300, 60)}
    state.plan = {
        second: lambda at=at: state.set_pins(record(1, edited_at=at, edited_by=alice)) for second, at in edits.items()
    }
    assert wait(script, timeout=1200) == NoNewPins()
    assert state.now == 1200


def test_a_server_that_is_away_at_the_end_is_a_failure_not_a_quiet_timeout(script):
    """The caller must not read a dead server as "no pins"."""
    state, _ = script
    state.plan = {100: lambda: state.answer(503)}
    assert isinstance(wait(script, timeout=600), Failed)


@pytest.mark.parametrize("written", ["05:30", "06:30"], ids=["summer time", "winter time"])
def test_a_pin_made_in_the_hour_that_comes_twice_is_not_an_hour_old(monkeypatch, written):
    """In New York 2026-11-01 01:30 comes twice. A minute later the pin is a minute old, not an hour and a minute."""
    now = datetime.fromisoformat(f"2026-11-01 {written}").replace(tzinfo=timezone.utc).timestamp() + 60
    monkeypatch.setattr(wait_service, "machine_zone", lambda: timezone.utc)
    with monkeypatch.context() as shell:
        shell.setenv("TZ", "EST5EDT,M3.2.0,M11.1.0")
        time.tzset()
        seconds = wait_service.age(Stamp("2026-11-01 01:30:00"), now)
    time.tzset()
    assert seconds == 60
