"""GET /api/pins writes again only the records that changed, and answers what it would answer without anything kept.

What a record says depends on its stored line and on what is around it now: the other pins, where its file is, the build
on screen, the clock (docs/handbook/architecture.md §HTTP 읽기 능력과 유지 실행). The answer made of kept texts is
compared with one made from nothing after every kind of change, one after the other in a random order.

Run: uv run pytest -q src/limn/pins/tests/test_kept_list_texts.py
"""

import json
import random
import time
from unittest import mock

from limn.pins.listing import projection
from limn.pins.listing.service import KeptTexts
from limn.web.reply import json_reply

from helpers import ps
from helpers_access import ALICE, BOB, AccessBase


class KeptListTexts(AccessBase):
    """One run whose pins change between its lists."""

    def lists_agree(self, step: str) -> None:
        """Every list of this run, from what it keeps, is byte for byte the one made anew."""
        listing, key = ps.APP.pin_listing, ps.APP.docs[0].key
        for asked in ((True, None), (False, None), (True, key), (False, "none")):
            with mock.patch("limn.pins.listing.service.time.time", return_value=self.now):
                kept, anew = listing.list_body(*asked), json_reply(listing.list_payload(*asked)).body
            self.assertEqual(kept, anew, (step, asked))

    def test_a_list_after_any_change_is_the_list_made_anew(self):
        """Replies, notes, ranges that come to overlap or part, claims that run out, closing, reopening, deleting,
        restoring, an edit of the manuscript, a file that goes and comes back, a stored number JSON cannot carry."""
        self.now = time.time()
        rnd = random.Random(20261226)
        ids = [self.pin_id(ALICE, lo=4 + i % 3, hi=5 + i % 3) for i in range(6)]
        text = self.main.read_text()

        def post(verb: str, **body) -> None:
            """One change of a pin; a refusal is as good as a change here."""
            self.call("POST", "/api/pins/%d/%s" % (rnd.choice(ids), verb), body, rnd.choice((ALICE, BOB)))

        def stored(**fields) -> None:
            """Fields written into a record by hand."""
            rows = [json.loads(row) for row in ps.APP.C.pins_jsonl.read_text().splitlines()]
            rnd.choice(rows).update(fields)
            ps.APP.C.pins_jsonl.write_text("".join(json.dumps(row) + "\n" for row in rows))

        def later() -> None:
            """Two hours later: a claim made before has run out."""
            self.now += 7200

        steps = {
            "reply": lambda: post("reply", text="a word @Bob"),
            "note": lambda: post("edit", note="note %f" % rnd.random()),
            "range": lambda: post("edit", lo=(lo := rnd.randrange(3, 7)), hi=lo + rnd.randrange(3)),
            "claim": lambda: post("claim", eta_min=30),
            "old claim": lambda: stored(
                claimed_by={"login": "bob@example.com", "name": "Bob"},
                claimed_at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.now)),
                claim_until=self.now + 3600,
                claim_ts=None,
            ),
            "later": later,
            "not a number": lambda: stored(score=float("nan"), frac=[0.1, float("inf"), 0.2, 0.2]),
            "close": lambda: post("close", reply="done"),
            "reopen": lambda: post("reopen", reason="no"),
            "drop": lambda: post("drop"),
            "restore": lambda: post("restore"),
            "manuscript": lambda: self.main.write_text("% line\n" + self.main.read_text()),
            "file gone": lambda: self.main.unlink(missing_ok=True),
            "file back": lambda: self.main.write_text(text),
        }
        self.lists_agree("start")
        for name in [*steps, *(rnd.choice(list(steps)) for _ in range(40))]:
            if not self.main.exists() and name == "manuscript":
                continue
            steps[name]()
            self.lists_agree(name)

    def test_one_change_writes_one_record_again(self):
        """Thirty viewers read the whole list after each change, and most of its time went into records that were the
        same as before. A reply to one pin of eight makes one record anew; a second list makes none."""
        self.now = time.time()
        ids = [self.pin_id(ALICE, lo=4, hi=5) for _ in range(8)]
        listing = ps.APP.pin_listing
        listing.list_body(True)
        with mock.patch.object(projection, "public_record", side_effect=projection.public_record) as made:
            listing.list_body(True)
            self.assertEqual(made.call_count, 0)
            self.assertEqual(self.call("POST", "/api/pins/%d/reply" % ids[3], {"text": "yes"}, BOB)[0], 200)
            made.reset_mock()  # the answer to the reply shows its pin too
            listing.list_body(False)
            self.assertEqual(made.call_count, 1)
            listing.list_body(True)
            self.assertEqual(made.call_count, 1)

    def test_what_is_kept_is_the_list_and_no_more_than_the_limit(self):
        """The text of a pin that is gone goes with it, and texts past the limit are written for each list."""
        self.now = time.time()
        ids = [self.pin_id(ALICE, lo=4, hi=5) for _ in range(4)]
        listing = ps.APP.pin_listing
        listing.list_body(True)
        self.assertEqual(len(listing.kept.held()), 4)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % ids[0], {}, ALICE)[0], 200)
        listing.list_body(True)
        self.assertEqual(len(listing.kept.held()), 3)
        small = KeptTexts(limit=len(next(iter(listing.kept.held().values())).text) + 10)
        small.keep([kept.pin for kept in listing.kept.held().values()], list(listing.kept.held().values()))
        self.assertEqual(len(small.held()), 1)
