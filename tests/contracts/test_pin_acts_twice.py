"""What each act on a pin leaves on it, from every state a pin can be in, and what the same act a second time adds.

An answer can be lost on the way, and two people can press the same button. So a request that finds its work done must
change nothing, whoever sends it (docs/handbook/domain.md §전이에 딸린 규칙): else the pin tells that somebody opened or
closed it who did not, and every page and agent takes a change for news that is none. `rev` is what they go by, so it
must rise with every change of a record and with nothing else. test_pin_life_walk.py holds the answers and the states
against the document; this holds the stored record.
"""

import itertools
import json
import unittest

from helpers import fresh_runtime, ps
from helpers_access import ALICE, BOB, AccessBase, token_create

NOTE = "Is this right? @Bob"
CLOSE = ("agent", "close", {"reply": "Done."})
# The acts that bring a new pin into each state.
STATES = {
    "open": [],
    "claimed": [("agent", "claim", {"eta_min": 20})],
    "awaiting review": [CLOSE],
    "done": [CLOSE, ("alice", "confirm", {})],
    "opened again": [CLOSE, ("alice", "reply", {"text": "Not yet."})],
    "in the Trash": [CLOSE, ("alice", "drop", {})],
}
# Acts whose work is done once it is done: the second request must find nothing to do. "read" is the revision that both
# senders saw before the first of them.
ONCE = (
    ("close", {"reply": "Done."}),
    ("confirm", {}),
    ("reopen", {"reason": "Look again."}),
    ("unclaim", {}),
    ("drop", {}),
    ("restore", {}),
    ("edit", {"note": "Other words. @Bob", "base_rev": "read"}),
    ("edit", {"assignee": "bob@example.com", "base_rev": "read"}),
)
# Acts that say or add something every time.
EVERY_TIME = (
    ("reply", {"text": "More."}),
    ("edit", {"note_append": "One more thing."}),
    ("claim", {"eta_min": 10}),
)
LOGINS = {"alice": "alice@example.com", "bob": "bob@example.com", "agent": "agent:worker"}


class ActsOnAPin(AccessBase):
    """Every act of every hand on a pin whose note calls Bob, in every state."""

    def setUp(self):
        """Pin 1 brought into each state once; the files it then has are what every act starts from."""
        super().setUp()
        people = [("alice@example.com", "Alice", "owner"), ("bob@example.com", "Bob", "editor")]
        self.set_people([{"login": login, "name": name, "role": role} for login, name, role in people])
        self.token = token_create(ps.APP.C.state, "worker")[1]
        pin = {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "note": NOTE}
        self.assertEqual(self.call("POST", "/api/pin", pin, ALICE)[0], 200)
        new = self.files()
        self.starts = {}
        for state, acts in STATES.items():
            self.put(new)
            for who, act, body in acts:
                self.assertEqual(self.act(who, act, body)[0], 200)
            self.starts[state] = self.files()

    def put(self, files: dict[str, bytes]) -> None:
        """The state folder with exactly these of the files that tell of the pin, as a server that starts finds it."""
        for path in self.paths():
            path.unlink(missing_ok=True)
            if path.name in files:
                path.write_bytes(files[path.name])
        fresh_runtime()

    def act(self, who: str, act: str, body: dict[str, object]) -> tuple[int, object]:
        """One act on pin 1 by one of LOGINS."""
        headers = {"alice": ALICE, "bob": BOB}.get(who)
        return self.call("POST", "/api/pins/1/" + act, body, headers, token=self.token if who == "agent" else None)

    def paths(self):
        """Every file that tells of the pin or of what became of it."""
        c = ps.APP.C
        return c.pins_jsonl, c.pins_md, c.seq, c.dropped, c.events_file

    def files(self) -> dict[str, bytes]:
        """The bytes of the files that are there."""
        return {p.name: p.read_bytes() for p in self.paths() if p.exists()}

    def stored(self) -> dict[str, object]:
        """The record of pin 1, in the list or in the Trash."""
        c = ps.APP.C
        rows = [json.loads(line) for p in (c.pins_jsonl, c.dropped) if p.exists() for line in p.open(encoding="utf-8")]
        self.assertEqual([row["id"] for row in rows], [1])
        return rows[0]

    def body(self, body: dict[str, object]) -> dict[str, object]:
        """A body with the pin's present revision filled in."""
        return {k: self.stored().get("rev", 0) if v == "read" else v for k, v in body.items()}

    def test_an_act_whose_work_is_done_changes_nothing_whoever_asks_again(self):
        """The same request a second time, from the same hand and from another, leaves every file as the first did."""
        for state, who, (act, body) in itertools.product(STATES, LOGINS, ONCE):
            with self.subTest(state=state, who=who, act=act, body=body):
                self.put(self.starts[state])
                sent = self.body(body)
                if self.act(who, act, sent)[0] != 200:
                    continue
                once = self.files()
                for again in LOGINS:
                    self.act(again, act, sent)
                    self.assertEqual(self.files(), once, "%s asked for it once more" % again)

    def test_the_revision_rises_with_the_record_and_only_the_one_who_acts_is_named(self):
        """rev goes up exactly when the record of a living pin changes. Every name and every entry of the thread that
        an act adds is the actor's, no entry goes, and whom the note calls stays called while the note says so."""
        for state, who, (act, body) in itertools.product(STATES, LOGINS, ONCE + EVERY_TIME):
            with self.subTest(state=state, who=who, act=act, body=body):
                self.put(self.starts[state])
                before = self.stored()
                self.act(who, act, self.body(body))
                after = self.stored()
                changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
                if "dropped_at" not in after:
                    self.assertEqual(after.get("rev", 0) > before.get("rev", 0), bool(changed - {"rev"}), changed)
                named = {after[k]["login"] for k in changed if k.endswith("_by") and after.get(k)}
                old, new = before.get("thread", []), after.get("thread", [])
                self.assertEqual(new[: len(old)], old)
                self.assertLessEqual(named | {entry["by"]["login"] for entry in new[len(old) :]}, {LOGINS[who]})
                self.assertIn("@Bob", after["note"])
                self.assertEqual(after["mentions"], ["bob@example.com"])


if __name__ == "__main__":
    unittest.main()
