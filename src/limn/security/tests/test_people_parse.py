"""One people.json row of another shape: what it says about a person's rights holds, and nothing in it breaks an answer."""

import itertools
import json
import math
import unittest

from hypothesis import given, settings, strategies as st

from limn.security.access import people_roles_of, person_role
from limn.security.people_parse import people_rows
from limn.security.people_store import people_text

from helpers import ps
from helpers_access import ALICE, B_LOGIN, BOB, AccessBase, member_set_role, write_access

HALF = "a\ud800b"  # half of a surrogate pair, as "\ud800" in a JSON file gives it; no UTF-8 text can hold it
UNUSABLE_TEXT = [True, 0, 1.5, [], {}, HALF]
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(st.characters()) | st.just(HALF),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=5), inner, max_size=3),
    max_leaves=6,
)
fields = st.sampled_from(["login", "name", "pic", "role", "first_seen", "last_seen", "later"])


class RowsOfAnotherShape(unittest.TestCase):
    """people_rows: who a document of people.json lists, whatever else its rows hold."""

    def test_a_row_with_an_unusable_name_still_restricts_its_person(self):
        """The login and the role decide what a person may do; dropping the row made a viewer an editor."""
        for field in ("name", "pic", "first_seen", "last_seen"):
            for value in UNUSABLE_TEXT:
                with self.subTest(field=field, value=value):
                    rows = people_rows({"people": [{"login": B_LOGIN, "role": "viewer", field: value}]})
                    self.assertEqual(rows, [{"login": B_LOGIN, "role": "viewer"}])
                    self.assertEqual(person_role(people_roles_of(rows), B_LOGIN), "viewer")

    def test_a_row_that_names_nobody_is_left_out(self):
        """Without a login that a request could carry there is nobody to restrict."""
        named = {"login": B_LOGIN, "name": "Bob"}
        for entry in ("junk", 3, None, [], {}, {"name": "x"}, *({"login": v} for v in ("", None, 3, [], HALF))):
            with self.subTest(entry=entry):
                self.assertEqual(people_rows({"people": [entry, named]}), [named])

    def test_a_document_that_is_no_people_file_has_no_rows_at_all(self):
        """None, which the store reads as "unreadable": never an empty list, which would make everyone an editor."""
        for document in (None, 3, "x", [], [1], {}, {"people": None}, {"people": {}}, {"people": "x"}):
            with self.subTest(document=document):
                self.assertIsNone(people_rows(document))

    def test_a_field_this_version_does_not_know_is_kept(self):
        """A row is written back whole, so a newer version's field outlives a visit to this one."""
        row = {"login": B_LOGIN, "later": {"a": [1, None]}, "role": "boss"}
        self.assertEqual(people_rows({"people": [row]}), [row])

    @settings(max_examples=300, deadline=None, database=None)
    @given(st.lists(st.dictionaries(fields, json_values, max_size=7) | json_values, max_size=4))
    def test_any_rows_can_be_judged_and_written(self, entries):
        """Whatever JSON the file holds: each row gives its login a role, the rows are stored as UTF-8, and reading them
        back gives the same rows. An unknown role is the narrowest one."""
        rows = people_rows({"people": entries})
        roles = people_roles_of(rows)
        for row in rows:
            self.assertIn(person_role(roles, row["login"]), ("owner", "editor", "viewer", "agent"))
        stored = people_text(list(rows)).encode("utf-8")
        again = people_rows(json.loads(stored))
        self.assertEqual(repr(again), repr(sorted(rows, key=lambda row: row["login"])))


class OddRowOnTheServer(AccessBase):
    """The same through HTTP, on an instance that admits everyone a header names."""

    def write(self, *rows):
        """people.json with these rows, as a person's editor would save it."""
        path = ps.APP.C.people_file
        path.write_text(json.dumps({"version": 1, "people": list(rows)}), encoding="utf-8")
        path.chmod(0o600)

    def test_a_listed_viewer_stays_one(self):
        """A viewer whose name is a number in the file changes nothing, and has the role the file gives."""
        self.write({"login": B_LOGIN, "name": 7, "role": "viewer"})
        self.assertEqual(self.call("GET", "/api/meta", headers=BOB)[1]["me"]["role"], "viewer")
        code, body = self.call("POST", "/api/rebuild", {}, headers=BOB)
        self.assertEqual((code, body["reason"]), (403, "viewer_only"))

    def test_somebody_elses_change_does_not_delete_the_row(self):
        """A change records who made it by writing the file anew, which took the rows it had dropped with it."""
        self.write({"login": B_LOGIN, "name": 7, "role": "owner"})
        self.assertTrue(ps.APP.people_directory.record({"login": "alice@example.com", "name": "Alice"}))
        listed = {row["login"]: row.get("role") for row in json.loads(ps.APP.C.people_file.read_text())["people"]}
        self.assertEqual(listed, {B_LOGIN: "owner", "alice@example.com": None})

    def test_the_people_are_listed_whatever_a_row_holds(self):
        """GET /api/people was a 500 for everybody while one text of the file was no Unicode, and no JSON for a number
        that is not finite."""
        odd = itertools.product(("login", "name", "pic", "last_seen", "role", "later"), (HALF, math.nan, math.inf))
        for turn, (field, value) in enumerate(odd, 1):
            with self.subTest(field=field, value=value):
                self.write({"login": B_LOGIN, "name": "Bob", field: value})
                code, body = self.call("GET", "/api/people", headers=ALICE)
                self.assertEqual(code, 200)
                json.dumps(body, allow_nan=False)
                self.assertTrue(
                    ps.APP.people_directory.record({"login": "alice@example.com", "name": "Alice"}, now=1e6 * turn)
                )

    def test_a_managed_instance_admits_the_person_the_row_names(self):
        """On a managed instance the dropped row locked its person out instead."""
        self.write({"login": B_LOGIN, "name": [], "role": "owner"})
        write_access(ps.APP.C.access_file, True, "2026-01-02 03:04:05", B_LOGIN)
        self.assertEqual(self.call("GET", "/api/access", headers=BOB)[0], 200)

    def test_the_command_line_sees_the_same_row(self):
        """`limn member role` finds the person, whom it said was no member."""
        self.write({"login": B_LOGIN, "name": 7, "role": "viewer"})
        self.assertEqual(member_set_role(ps.APP.C.state, B_LOGIN, "editor")["role"], "editor")


if __name__ == "__main__":
    unittest.main()
