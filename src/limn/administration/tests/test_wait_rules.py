"""When `limn wait` calls an agent back: whose turn a pin is, and whether the person has stopped writing."""

import math

import pytest
from hypothesis import given, strategies as st

from limn.administration.wait_rules import decide, last_touched, waits_for_agent
from limn.administration.wait_values import (
    AgentPost,
    Epoch,
    Login,
    NothingToDo,
    OpenPin,
    PersonPost,
    PinNumber,
    Ready,
    Seconds,
    Stamp,
    StillWriting,
)
from limn.pins.model import claim_unexpired

NOW = Epoch(1000.0)


def at(second: int) -> Stamp:
    """A recorded time `second` seconds into one fixed hour."""
    return Stamp(f"2026-01-02 10:{second // 60:02d}:{second % 60:02d}")


def pin(number=1, *, created=0, changed=(), posts=(), people=(), claimed_until=None):
    """An open pin made at second `created`; every other fact absent unless given."""
    return OpenPin(PinNumber(number), at(created), tuple(map(at, changed)), tuple(posts), tuple(people), claimed_until)


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        pytest.param(pin(), True, id="new pin"),
        pytest.param(pin(people=[Login("bob@example.com")]), False, id="handed to a person"),
        pytest.param(pin(claimed_until=Epoch(1001.0)), False, id="claimed"),
        pytest.param(pin(claimed_until=Epoch(1000.0)), True, id="claim ran out"),
        pytest.param(
            pin(claimed_until=Epoch(1000.0 + 4 * 3600)), False, id="claimed before the clock went back a little"
        ),
        pytest.param(pin(claimed_until=Epoch(1001.0 + 4 * 3600)), True, id="claimed by a clock that ran far ahead"),
        pytest.param(pin(claimed_until=Epoch(math.inf)), False, id="claimed without an end"),
        pytest.param(pin(claimed_until=Epoch(10**400)), True, id="claimed until a number no clock can say"),
        pytest.param(pin(posts=[AgentPost(at(5))]), False, id="agent asked back"),
        pytest.param(pin(posts=[AgentPost(at(5)), PersonPost(at(9))]), True, id="person answered"),
        pytest.param(pin(posts=[PersonPost(at(5)), AgentPost(at(9))]), False, id="agent answered last"),
        pytest.param(pin(posts=[AgentPost(at(5))], changed=[9]), True, id="note edited after the answer"),
        pytest.param(pin(posts=[AgentPost(at(5))], changed=[5]), True, id="edited in the same second"),
        pytest.param(pin(posts=[AgentPost(at(5))], changed=[4]), False, id="edited before the answer"),
        pytest.param(pin(created=5, posts=[AgentPost(at(5))]), False, id="answered in the second it was made"),
    ],
)
def test_the_last_word_decides_whose_turn_a_pin_is(subject, expected):
    """An agent's answer hands the pin to a person; a person's word, edit or an expired claim hands it back."""
    assert waits_for_agent(subject, NOW) is expected


@given(st.floats(allow_nan=False) | st.integers(min_value=0, max_value=10**6).map(lambda s: NOW + s))
def test_a_claim_holds_here_exactly_as_long_as_the_server_says(until):
    """The command judges a claim from the list's own field, as POST /claim and pins.md do from the record."""
    assert waits_for_agent(pin(claimed_until=Epoch(until)), NOW) is not claim_unexpired(until, NOW)


def test_ready_lists_only_the_agents_pins_once_nobody_touched_a_pin_for_the_quiet_time():
    """The answered pin is left out, and one second short of the quiet time is too early."""
    pins = [pin(7), pin(3), pin(5, posts=[AgentPost(at(9))])]
    assert decide(pins, NOW, Seconds(300), Seconds(300)) == Ready((PinNumber(3), PinNumber(7)))
    assert decide(pins, NOW, Seconds(299), Seconds(300)) == StillWriting()


def test_nothing_to_do_when_every_open_pin_waits_for_a_person():
    """Answered and handed-over pins never wake the agent, however long it is quiet."""
    pins = [pin(1, posts=[AgentPost(at(9))]), pin(2, people=[Login("bob@example.com")])]
    assert decide(pins, NOW, Seconds(10**6), Seconds(0)) == NothingToDo()


def test_a_touch_on_any_open_pin_counts_and_an_agents_answer_does_not():
    """The person is still marking when they make a pin for a colleague; an agent's own post is not marking."""
    assert last_touched([]) is None
    assert last_touched([pin(1, created=3), pin(2, created=8, people=[Login("bob@example.com")])]) == at(8)
    assert last_touched([pin(1, created=3, posts=[AgentPost(at(50))])]) == at(3)
    assert last_touched([pin(1, created=3, changed=[20], posts=[PersonPost(at(30))])]) == at(30)


posts = st.lists(st.tuples(st.booleans(), st.integers(0, 3599)), max_size=6).map(
    lambda rows: [AgentPost(at(s)) if agent else PersonPost(at(s)) for agent, s in sorted(rows, key=lambda r: r[1])]
)


@given(posts, st.lists(st.integers(0, 3598), max_size=3), st.booleans())
def test_answering_silences_a_pin_and_any_later_word_of_a_person_brings_it_back(thread, changed, by_edit):
    """For every history: after an agent's newest post the pin is quiet, and a person's next word always reopens it."""
    answered = pin(changed=changed, posts=[*thread, AgentPost(at(3599))])
    assert not waits_for_agent(answered, NOW)
    if by_edit:
        assert waits_for_agent(pin(changed=[*changed, 3599], posts=answered.posts), NOW)
    else:
        assert waits_for_agent(pin(changed=changed, posts=[*answered.posts, PersonPost(at(3599))]), NOW)
