"""One line of events.jsonl of another shape: it reaches nobody it does not name and breaks nobody's poll."""

import json
import math
import unittest

from hypothesis import given, settings, strategies as st

from limn.collaboration.event_parse import event_line
from limn.collaboration.events import events_since

from helpers import ps
from helpers_access import A_LOGIN, B_LOGIN, BOB, AccessBase

HALF = "a\ud800b"  # half of a surrogate pair, as "\ud800" in a JSON file gives it; no UTF-8 text can hold it
DEEP = "[" * 100_000 + "]" * 100_000
GOOD = {"seq": 7, "type": "mention", "pin": 1, "doc": "main", "to": [B_LOGIN], "by": {"login": A_LOGIN, "name": "A"}}
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(st.characters()) | st.just(HALF),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=5), inner, max_size=3),
    max_leaves=6,
)


def line(**changed):
    """GOOD with some fields of another value, as a line of the file."""
    return json.dumps({**GOOD, **changed})


class LineOfAnotherShape(unittest.TestCase):
    """event_line: which lines are records, and whom a record names."""

    def test_a_record_limn_wrote_is_read_as_it_stands(self):
        """Every field comes back, one this version does not know too."""
        record = {**GOOD, "msg": 0, "ts": 1.5, "later": {"a": [None, "\u2028"]}}
        self.assertEqual(event_line(json.dumps(record, ensure_ascii=False)), record)

    def test_a_line_no_answer_can_hold_is_no_record(self):
        """Neither the reader's JSON nor UTF-8 has these; one such line was a 500, or no JSON, for a whole poll."""
        for bad in (DEEP, line(excerpt=HALF), line(msg=math.nan), line(ts=math.inf), line().replace("7", "1e999")):
            with self.subTest(line=bad[-90:]):
                self.assertIsNone(event_line(bad))

    def test_to_names_people_only_as_a_list(self):
        """A login was looked for inside a text, so that a notice for bob@example.com.au reached bob@example.com."""
        for to, named in (
            (B_LOGIN + ".au", []),
            (True, []),
            (3, []),
            (None, []),
            ([B_LOGIN, 3, HALF[:1]], [B_LOGIN, "a"]),
        ):
            with self.subTest(to=to):
                self.assertEqual(event_line(line(to=to)), {**GOOD, "to": named})

    def test_an_unusable_sender_or_document_is_absent(self):
        """The record keeps its number and its reader."""
        for value in (True, 3, [], "x"):
            with self.subTest(by=value):
                self.assertEqual(event_line(line(by=value)), {k: v for k, v in GOOD.items() if k != "by"})
        for value in (True, 3, [], {}):
            with self.subTest(doc=value):
                self.assertEqual(event_line(line(doc=value)), {k: v for k, v in GOOD.items() if k != "doc"})

    @settings(max_examples=300, deadline=None, database=None)
    @given(st.lists(st.dictionaries(st.sampled_from([*GOOD, "msg", "later"]), json_values, max_size=8), max_size=4))
    def test_any_records_can_be_picked_from_and_answered(self, records):
        """Whatever JSON the lines hold, a poll is an answer, and tells only notices whose list names the reader."""
        rows = [row for r in records if (row := event_line(json.dumps({**GOOD, **r}))) is not None]
        answer = events_since(rows, B_LOGIN, -1, {"main": "Paper"})
        json.dumps(answer, ensure_ascii=False, allow_nan=False).encode()
        self.assertTrue(all(B_LOGIN in told["to"] for told in answer["events"]))


class OddLineOnTheServer(AccessBase):
    """The same through GET /api/meta, which every open viewer asks for again and again."""

    def test_the_poll_answers_whatever_a_line_holds(self):
        """The line before the odd one is still told; the next notice takes a number of its own."""
        odd = {"deep": DEEP, "to": line(seq=8, to=True), "by": line(seq=8, by=3), "doc": line(seq=8, doc=[])}
        odd |= {"half": line(seq=8, excerpt=HALF), "nan": line(seq=8, msg=math.nan)}
        for name, bad in odd.items():
            with self.subTest(odd=name):
                ps.APP.C.events_file.write_text(line() + "\n" + bad + "\n", encoding="utf-8")
                code, meta = self.call("GET", "/api/meta?light=1&ev=0", headers=BOB)
                self.assertEqual((code, meta["events"][0]["seq"]), (200, 7))
                json.dumps(meta, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
