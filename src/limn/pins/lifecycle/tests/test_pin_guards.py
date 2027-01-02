"""Exercise lifecycle guards through the HTTP handler and real pin and notice stores."""

import os

import pytest
from hypothesis import given, strategies as st

from limn.pins.guard_rules import StaleRevision, revision_conflict
from limn.pins.lifecycle import input as lifecycle_input
from limn.pins.lifecycle.rules import AlreadyClosed, CloseRequest, PinClosed, ShownCloseChanged, confirm, decide_close
from limn.pins.model import DonePin, OpenPin, ReviewPin
from limn.web.errors import InputRejected

from helpers import ps
from helpers_access import ALICE, BOB, AccessBase
from helpers_pin_rules import AGENT, ALICE_PERSON, AT, open_record, review_record


@given(st.one_of(st.none(), st.integers(min_value=0)), st.integers(min_value=1))
def test_only_an_open_pin_requires_a_matching_revision(rev, gap):
    """Legacy pins start at revision zero and closed pins keep the first result regardless of revision."""
    pin = OpenPin.from_record(open_record(rev=rev))
    current = CloseRequest(base_rev=rev or 0)
    assert isinstance(decide_close(pin, AGENT, AT, current), PinClosed)
    stale = CloseRequest(base_rev=(rev or 0) + gap)
    assert decide_close(pin, AGENT, AT, stale) == StaleRevision(pin)
    for closed in (ReviewPin.from_record(review_record(rev=rev)), DonePin.from_record({"done": True, "rev": rev})):
        assert decide_close(closed, AGENT, AT, stale) == AlreadyClosed(closed)


def test_direct_close_rejects_noninteger_revisions():
    """A direct close command cannot silently treat a boolean as revision zero."""
    with pytest.raises(ValueError, match="base_rev"):
        CloseRequest(base_rev=False)


@given(st.integers(min_value=1), st.integers(min_value=0))
def test_close_identity_is_independent_of_revision_and_requires_a_close(close_id, rev):
    """Neither a missing close nor a reply with the requested id can stand in for a close, at any revision."""
    shown = lifecycle_input.parse_close_id({"close_id": close_id})
    assert shown == close_id
    for thread in (None, [], [{"id": close_id}], [{"id": close_id, "ev": "close"}, {"ev": "close"}]):
        legacy = ReviewPin.from_record(review_record(thread=thread, done_at=AT, rev=rev))
        assert confirm(legacy, ALICE_PERSON, AT, AT, shown) == ShownCloseChanged(legacy)
        assert isinstance(confirm(legacy, ALICE_PERSON, AT, AT), DonePin)
    current = ReviewPin.from_record(review_record(thread=[{"id": close_id, "ev": "close"}], rev=rev))
    assert isinstance(confirm(current, ALICE_PERSON, AT, close_id=shown), DonePin)


@given(st.one_of(st.none(), st.booleans(), st.integers(max_value=0), st.floats(), st.text(), st.lists(st.integers())))
def test_only_omission_disables_the_close_id_guard(value):
    """An explicitly bad id is refused, including values Python would equate with a positive integer."""
    result = lifecycle_input.parse_close_id({"close_id": value})
    assert isinstance(result, InputRejected) and result.reason == "bad_close_id"


def test_direct_confirmation_rejects_a_boolean_close_id():
    """Even an internal caller must not confirm thread entry 1 by passing True."""
    pin = ReviewPin.from_record(review_record())
    with pytest.raises(ValueError, match="close_id"):
        confirm(pin, ALICE_PERSON, AT, close_id=True)


class ConfirmCloseId(AccessBase):
    """An approval belongs to one close, including when its timestamp was reused."""

    def test_same_second_reclose_requires_the_latest_close_even_after_a_reply(self):
        """A reply changes rev and the last thread entry, but only the last close and its time identify the result."""
        ps.APP.now_str = lambda: "2026-12-19 10:00:00"
        path = f"/api/pins/{self.pin_id(ALICE)}"
        first = self.call("POST", path + "/close", {"reply": "first"})[1]["pin"]
        self.call("POST", path + "/reopen", {"reason": "redo"}, ALICE)
        second = self.call("POST", path + "/close", {"reply": "second"})[1]["pin"]
        assert first["done_at"] == second["done_at"]
        current = self.call("POST", path + "/reply", {"text": "more context"})[1]["pin"]
        latest = second["thread"][-1]["id"]
        before = ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]
        for stale in (
            {"close_id": first["thread"][-1]["id"], "done_at": first["done_at"]},
            {"close_id": current["thread"][-1]["id"]},
            {"close_id": latest, "done_at": "1999-01-01 00:00:00"},
        ):
            status, body = self.call("POST", path + "/confirm", stale, BOB)
            assert status == 409
            assert body == {"error": "conflict", "reason": "conflict", "pin": current}
        assert (ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]) == before
        shown = {"close_id": latest, "done_at": second["done_at"]}
        status, done = self.call("POST", path + "/confirm", shown, BOB)
        assert (status, done["state"]) == (200, "done")
        assert self.call("POST", path + "/confirm", {"close_id": latest}, BOB) == (200, done)
        assert self.call("POST", path + "/confirm", {"close_id": first["thread"][-1]["id"]}, BOB)[0] == 409

    def test_close_id_requires_a_positive_json_integer(self):
        """A malformed guard cannot turn into approval of the current close, even for JSON true or null."""
        path = f"/api/pins/{self.pin_id(ALICE)}"
        self.call("POST", path + "/close")
        before = ps.APP.C.pins_jsonl.read_bytes()
        for value in (True, 0, -1, 1.0, "1", [], {}, None):
            status, body = self.call("POST", path + "/confirm", {"close_id": value}, BOB)
            assert (status, body.get("reason")) == (400, "bad_close_id")
        assert ps.APP.C.pins_jsonl.read_bytes() == before


@given(st.one_of(st.booleans(), st.floats(), st.text()))
def test_revision_guard_rejects_noninteger_inputs_from_direct_callers(value):
    """A direct caller cannot authorize a reopen with True or a float equal to revision one."""
    with pytest.raises(ValueError, match="base_rev"):
        revision_conflict(DonePin.from_record({"done": True, "rev": 1}), value)


class ReopenRevision(AccessBase):
    """Undo applies to the observed revision even when another writer has restored the same state."""

    def test_replaying_undo_cannot_reopen_a_later_close(self):
        """The first undo succeeds once. A replay after another close preserves its thread and notifications."""
        path = f"/api/pins/{self.pin_id(ALICE)}"
        first = self.call("POST", path + "/close", {"reply": "first"}, BOB)[1]["pin"]
        undo = {"base_rev": float(first["rev"]), "reason": "redo"}
        status, opened = self.call("POST", path + "/reopen", undo, BOB)
        assert (status, opened["state"], opened["pin"]["rev"]) == (200, "open", first["rev"] + 1)
        assert opened["pin"]["thread"][-1]["text"] == "redo"
        for action, payload, actor, state in (
            ("close", {"reply": "second"}, None, "review"),
            ("confirm", {}, ALICE, "done"),
        ):
            status, latest = self.call("POST", path + "/" + action, payload, actor)
            assert (status, latest["state"]) == (200, state)
            before = ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]
            assert [event["type"] for event in before[1]].count("reopened") == 1
            status, body = self.call("POST", path + "/reopen", undo, BOB)
            assert status == 409
            assert body == {"error": "conflict", "reason": "conflict", "pin": latest["pin"]}
            assert (ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]) == before

    def test_reopen_checks_even_an_open_pin_after_resync(self):
        """A line move commits before the guard. The stale reopen cannot add another revision or a thread entry."""
        pid = self.pin_id(ALICE)
        later = self.main.stat().st_mtime + 5
        self.main.write_text("% inserted\n" + self.main.read_text(encoding="utf-8"), encoding="utf-8")
        os.utime(self.main, (later, later))
        status, body = self.call("POST", f"/api/pins/{pid}/reopen", {"base_rev": 0}, BOB)
        assert status == 409
        assert body["reason"] == body["error"] == "conflict"
        assert (body["pin"]["lo"], body["pin"]["rev"]) == (5, 1)
        stored = self.pin(pid)
        assert (stored["lo"], stored["rev"]) == (5, 1)
        assert "reopened_at" not in stored and not stored.get("thread")
        assert not ps.APP.notices.read()[0]

    def test_reopening_twice_is_one_reopening(self):
        """A second reopen, of a retry or of somebody else, finds the pin open: it is answered with the pin and leaves
        the one who reopened it, its revision, its thread and the notices as they are."""
        path = f"/api/pins/{self.pin_id(ALICE)}"
        self.call("POST", path + "/close", {"reply": "first"})
        opened = self.call("POST", path + "/reopen", {"reason": "redo"}, BOB)[1]
        before = ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]
        for hand in (BOB, ALICE, None):
            status, again = self.call("POST", path + "/reopen", {"reason": "redo"}, hand)
            assert (status, again) == (200, opened)
        assert (ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]) == before

    def test_bad_revision_is_not_an_unguarded_reopen(self):
        """A malformed revision leaves the result untouched. A request without a body remains valid."""
        path = f"/api/pins/{self.pin_id(ALICE)}"
        closed = self.call("POST", path + "/close", headers=BOB)[1]["pin"]
        before = ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]
        for value in (None, True, False, 1.5, "1", [], 10**400):
            status, body = self.call("POST", path + "/reopen", {"base_rev": value}, BOB)
            assert (status, body.get("reason")) == (400, "not_integer")
        assert (ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]) == before
        status, opened = self.call("POST", path + "/reopen", headers=BOB)
        assert (status, opened["state"], opened["pin"]["rev"]) == (200, "open", closed["rev"] + 1)


class CloseRevision(AccessBase):
    """Only a fresh close may write, notify the author and report its refresh result."""

    def setUp(self):
        """Start each request sequence with an open pin by a person who receives review notices."""
        super().setUp()
        self.pid = self.pin_id(ALICE)
        self.path = f"/api/pins/{self.pid}"

    def test_replayed_close_stays_a_noop_until_reopen_then_conflicts(self):
        """A delayed close cannot overwrite a reopening even when the first successful answer was lost."""
        request = {"reply": "first", "base_rev": 0.0}
        status, first = self.call("POST", self.path + "/close", request)
        assert (status, first["state"]) == (200, "review")
        assert "publication" not in first
        assert self.call("POST", self.path + "/close", {"reply": "late", "base_rev": 0}) == (200, first)
        reopened = self.call("POST", self.path + "/reopen", {"reason": "needs work"}, ALICE)[1]["pin"]
        before = ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]
        status, body = self.call("POST", self.path + "/close", request)
        assert status == 409
        assert body == {"error": "conflict", "reason": "conflict", "pin": reopened}
        assert (ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]) == before
        assert [event["type"] for event in before[1]].count("review_requested") == 1

    def test_close_refuses_a_present_non_integral_revision_like_edit(self):
        """A malformed revision cannot authorize the close or trigger a review notice."""
        before = ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]
        for value in (None, False, 0.5, "0", [], 10**400):
            status, body = self.call("POST", self.path + "/close", {"base_rev": value})
            assert (status, body.get("reason")) == (400, "not_integer")
        assert (ps.APP.C.pins_jsonl.read_bytes(), ps.APP.notices.read()[0]) == before

    def test_edit_during_refresh_invalidates_the_close(self):
        """A concurrent edit commits while the refresh waits. The stale close loses its publication and notice."""
        ps.APP.watches_files = lambda record: True

        def refresh(record):
            """Complete another HTTP edit before the watched files become current."""
            self.call("POST", self.path + "/edit", {"base_rev": 0, "note": "revised"}, ALICE)
            return "current"

        ps.APP.refresh_files = refresh
        status, body = self.call("POST", self.path + "/close", {"ref": "abc1234", "base_rev": 0})
        assert status == 409
        assert body["reason"] == body["error"] == "conflict"
        assert (body["pin"]["note"], body["pin"]["rev"]) == ("revised", 1)
        assert "publication" not in body
        assert not self.pin(self.pid).get("done")
        assert not ps.APP.notices.read()[0]

    def test_publication_is_local_to_the_request_that_closed_the_pin(self):
        """Each fresh close reports its own observation. A concurrent loser and retries only show the winning pin."""
        ps.APP.watches_files = lambda record: True
        for observation in ("current", "pending", "unknown"):
            ps.APP.refresh_files = lambda record, result=observation: result
            path = f"/api/pins/{self.pin_id(ALICE)}/close"
            status, body = self.call("POST", path, {"ref": "abc1234", "base_rev": 0})
            assert (status, body.get("publication")) == (200, observation)
            assert "publication" not in body["pin"]
            assert "publication" not in self.pin(body["pin"]["id"])
            assert "publication" not in self.call("POST", path, {"ref": "again", "base_rev": 0})[1]

        def refresh(record):
            """A second handler closes this pin before the original request reacquires the lock."""
            self.call("POST", self.path + "/close", {"reply": "winner", "base_rev": 0})
            return "current"

        ps.APP.refresh_files = refresh
        status, body = self.call("POST", self.path + "/close", {"ref": "late", "base_rev": 0})
        assert (status, body["pin"]["close_reply"]) == (200, "winner")
        assert "publication" not in body
        assert [e["type"] for e in ps.APP.notices.read()[0] if e["pin"] == self.pid] == ["review_requested"]
