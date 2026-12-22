"""The server's JSON as `limn wait` reads it: records as this server writes them, old ones, and broken ones."""

import json
import math

import pytest

from limn.administration.wait_answer_parse import NotLimn, open_pins, server_facts
from limn.administration.wait_rules import waits_for_agent
from limn.administration.wait_values import AgentPost, Epoch, Stamp

ALICE, AGENT = {"login": "alice@example.com", "name": "Alice"}, {"login": "agent:agent", "name": "agent"}
AT = "2026-01-02 09:00:00"


def read(*records):
    """The records as GET /api/pins sends them, read by an agent token."""
    pins = open_pins(json.dumps(records).encode(), "agent:agent")
    assert not isinstance(pins, NotLimn)
    return pins


@pytest.mark.parametrize(("ev", "field"), [("reopen", "reopened"), ("assign", "edited")])
def test_an_answer_in_the_second_of_a_reopening_or_assignment_stands(ev, field):
    """The thread keeps the order that the times cannot tell: the person first, the answer after."""
    thread = [{"by": ALICE, "at": AT, "text": "", "ev": ev}, {"by": AGENT, "at": AT, "text": "Which one?"}]
    record = {"id": 1, "at": AT, f"{field}_at": AT, f"{field}_by": ALICE}
    (pin,) = read(record | {"thread": thread})
    assert not waits_for_agent(pin, Epoch(0.0))
    (back,) = read(record | {"thread": thread[::-1]})
    assert waits_for_agent(back, Epoch(0.0))


def test_a_person_with_the_agent_role_is_an_agent_only_to_itself():
    """The list carries no roles, so another caller takes the post for a person's and reports the pin once more."""
    body = json.dumps([{"id": 1, "at": AT, "thread": [{"by": ALICE, "at": AT, "text": "Done?"}]}]).encode()
    own, other = open_pins(body, "alice@example.com"), open_pins(body, "agent:agent")
    assert not isinstance(own, NotLimn)
    assert not isinstance(other, NotLimn)
    assert own[0].posts == (AgentPost(Stamp(AT)),)
    assert waits_for_agent(other[0], Epoch(0.0))


def test_an_edit_in_the_second_of_somebody_elses_assignment_counts():
    """Alice assigned, the agent answered, Bob edited: only the thread's own entry has a known place."""
    thread = [{"by": ALICE, "at": AT, "text": "", "ev": "assign"}, {"by": AGENT, "at": AT, "text": "Done?"}]
    bob = {"login": "bob@example.com"}
    (pin,) = read({"id": 1, "at": AT, "thread": thread, "edited_at": AT, "edited_by": bob})
    assert waits_for_agent(pin, Epoch(0.0))


def test_an_event_of_an_unknown_shape_is_only_a_post():
    """The reader does not stop at a value it has no name for."""
    (pin,) = read({"id": 1, "at": AT, "thread": [{"by": AGENT, "at": AT, "text": "", "ev": []}]})
    assert not waits_for_agent(pin, Epoch(0.0))


def test_an_old_record_without_a_time_does_not_hide_the_others():
    """The server still lists such a pin, so it is read and waits like any other."""
    pins = read({"id": 1, "file": "main.tex", "lo": 1, "hi": 2}, {"id": 2, "at": AT})
    assert [waits_for_agent(pin, Epoch(0.0)) for pin in pins] == [True, True]
    assert pins[0].created is None


@pytest.mark.parametrize(("until", "read_as", "waits"), [(10**400, math.inf, False), (-(10**400), -math.inf, True)])
def test_a_claim_no_float_can_hold_is_read_by_its_sign(until, read_as, waits):
    """Neither a crash nor a claim that ended long ago coming back to life."""
    (pin,) = read({"id": 1, "at": AT, "claim_until": until})
    assert pin.claimed_until == read_as
    assert waits_for_agent(pin, Epoch(2e9)) is waits


@pytest.mark.parametrize("body", [b"", b"<html>", b"{}", b"[1]", b'[{"id": "1"}]', b'[{"id": true}]', b"[" * 100_000])
def test_a_list_that_is_not_limns_is_refused_as_a_whole(body):
    """Never a partial list: a dropped record could be the pin somebody waits on."""
    assert open_pins(body, "agent:agent") == NotLimn()


@pytest.mark.parametrize("body", [b"[]", b"{}", b'{"pins_rev": 1, "me": {}}', b'{"pins_rev": "a", "me": {"login": 1}}'])
def test_a_meta_without_revision_or_identity_is_refused(body):
    """Another program's JSON at that path is not a Limn server."""
    assert server_facts(body) == NotLimn()
