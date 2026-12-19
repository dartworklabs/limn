"""Guarded claims compare the revision after line matching, even for two clients sharing a token."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from hypothesis import given, strategies as st

from limn.pins.claims.rules import ClaimClosedPin, ClaimedByOther, ClaimRequest, claim
from limn.pins.guard_rules import StaleRevision
from limn.pins.model import OpenPin, ReviewPin

from helpers import ps
from helpers_access import ALICE, AccessBase, token_create
from helpers_pin_rules import ALICE_PERSON, AT, NOW, open_record, review_record


@given(st.integers(min_value=0), st.integers(min_value=1))
def test_claim_revision_precedes_holder_and_closed_checks(rev, gap):
    """Only a fresh claim request may reach the closed or already held decision, even at revision zero."""
    held = OpenPin.from_record(open_record(rev=rev, claim_until=NOW + 60))
    closed = ReviewPin.from_record(review_record(rev=rev))
    for pin, refusal in ((held, ClaimedByOther), (closed, ClaimClosedPin)):
        request = ClaimRequest(30, base_rev=rev - gap)
        assert claim(pin, ALICE_PERSON, NOW, AT, request, None) == StaleRevision(pin)
        assert isinstance(claim(pin, ALICE_PERSON, NOW, AT, ClaimRequest(30, base_rev=rev), None), refusal)


def test_direct_claim_rejects_noninteger_revisions():
    """An internal caller cannot silently use a boolean as pin revision one."""
    with pytest.raises(ValueError, match="base_rev"):
        ClaimRequest(30, base_rev=True)


class ClaimRevision(AccessBase):
    """A stale claim cannot replace a newer claim, extend it, or take a pin that has moved."""

    def test_only_one_same_token_claim_wins_at_a_revision(self):
        """Two clients see the same unclaimed pin. Only the winner sets its ETA and advances the revision."""
        pid = self.pin_id(ALICE)
        path = f"/api/pins/{pid}/claim"
        _, token = token_create(ps.APP.C.state, "shared")
        start = Barrier(2)

        def attempt(eta):
            """Send the observed revision with distinct estimates through two real HTTP connections."""
            start.wait(timeout=5)
            return self.call("POST", path, {"base_rev": 0.0, "eta_min": eta}, token=token)

        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = sorted(workers.map(attempt, (10, 20)), key=lambda item: item[0])
        assert [status for status, _ in attempts] == [200, 409]
        success, conflict = (body for _, body in attempts)
        assert success["pin"]["rev"] == 1
        assert conflict == {"error": "conflict", "reason": "conflict", "pin": success["pin"]}
        assert self.pin(pid)["eta_ts"] == success["pin"]["eta_ts"]
        assert self.pin(pid)["rev"] == 1
        status, renewed = self.call("POST", path, {"base_rev": 1, "eta_min": 30}, token=token)
        assert (status, renewed["pin"]["rev"], renewed["eta_min_applied"]) == (200, 2, 30)

    def test_claim_observes_the_revision_created_by_resync(self):
        """The movement is saved on conflict, but no claim is written and only public fields are shown."""
        pid = self.pin_id(ALICE)
        later = self.main.stat().st_mtime + 5
        self.main.write_text("% inserted\n" + self.main.read_text(encoding="utf-8"), encoding="utf-8")
        os.utime(self.main, (later, later))
        status, body = self.call("POST", f"/api/pins/{pid}/claim", {"base_rev": 0})
        assert status == 409
        assert body["reason"] == body["error"] == "conflict"
        assert (body["pin"]["lo"], body["pin"]["rev"], body["pin"]["rel_path"]) == (5, 1, "main.tex")
        assert "file_rel" not in body["pin"]
        stored = self.pin(pid)
        assert (stored["lo"], stored["rev"]) == (5, 1)
        assert "claimed_by" not in stored

    def test_claim_refuses_a_present_non_integral_revision_like_edit(self):
        """Null and booleans are not omissions or revisions. Invalid requests leave even a new pin untouched."""
        pid = self.pin_id(ALICE)
        before = ps.APP.C.pins_jsonl.read_bytes()
        for value in (None, False, 0.5, "0", [], 10**400):
            status, body = self.call("POST", f"/api/pins/{pid}/claim", {"base_rev": value})
            assert (status, body.get("reason")) == (400, "not_integer")
        assert ps.APP.C.pins_jsonl.read_bytes() == before
