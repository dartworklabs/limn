"""The people store's member edits (pure) and its one write transaction."""

import contextlib
import fcntl
import json
import stat
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from limn.security.access import roles_of
from limn.security.people_store import (
    LastOwner,
    MemberChange,
    SecondFile,
    add_member,
    current_owner,
    people_transaction,
    remove_member,
    set_member_role,
)


def rows_of(*pairs):
    """people.json rows from (login, role) pairs; a role of None leaves the field out."""
    return [dict({"login": login, "name": login}, **({} if role is None else {"role": role})) for login, role in pairs]


class PureMemberEdits(unittest.TestCase):
    """add_member, set_member_role, remove_member edit the rows list in place and take no lock."""

    def test_add_appends_with_role_and_name(self):
        rows = rows_of(("bob@example.com", "owner"))
        entry, change = add_member(rows, "alice@example.com", "editor", None)
        self.assertEqual(entry, {"login": "alice@example.com", "name": "alice", "role": "editor"})
        self.assertEqual(rows[-1], entry)
        self.assertEqual(change, MemberChange("member_added", {"login": "alice@example.com", "role": "editor"}))
        entry, _ = add_member(rows, "carol@example.com", "viewer", "  Carol   C  ")
        self.assertEqual(entry["name"], "Carol C")

    def test_add_rejects_existing_login(self):
        rows = rows_of(("alice@example.com", "viewer"))
        with self.assertRaisesRegex(ValueError, "already a member"):
            add_member(rows, "alice@example.com", "editor", None)
        self.assertEqual(len(rows), 1)

    def test_add_rejects_invalid_login_and_role(self):
        rows = []
        with self.assertRaisesRegex(ValueError, "invalid login"):
            add_member(rows, "has space", "editor", None)
        with self.assertRaisesRegex(ValueError, "role must be one of"):
            add_member(rows, "alice@example.com", "boss", None)
        self.assertEqual(rows, [])

    def test_set_role_returns_none_when_absent(self):
        self.assertEqual(set_member_role(rows_of(("a@example.com", "owner")), "b@example.com", "viewer"), (None, None))

    def test_set_role_rejects_unknown_role(self):
        with self.assertRaisesRegex(ValueError, "role must be one of"):
            set_member_role(rows_of(("a@example.com", "editor")), "a@example.com", "boss")

    def test_set_role_changes_and_reports_previous(self):
        rows = rows_of(("a@example.com", None))
        hit, change = set_member_role(rows, "a@example.com", "viewer")
        self.assertEqual(hit["role"], "viewer")
        self.assertEqual(
            change,
            MemberChange("member_role", {"login": "a@example.com", "role": "viewer", "previous_role": "editor"}),
        )

    def test_set_role_same_role_makes_no_change(self):
        rows = rows_of(("a@example.com", "viewer"))
        hit, change = set_member_role(rows, "a@example.com", "viewer")
        self.assertEqual(hit["role"], "viewer")
        self.assertIsNone(change)

    def test_remove_returns_none_when_absent(self):
        self.assertEqual(remove_member(rows_of(("a@example.com", "owner")), "b@example.com"), (None, None))

    def test_remove_reports_previous_role(self):
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", None))
        hit, change = remove_member(rows, "b@example.com")
        self.assertEqual(hit["login"], "b@example.com")
        self.assertEqual(change, MemberChange("member_removed", {"login": "b@example.com", "previous_role": "editor"}))
        self.assertEqual([x["login"] for x in rows], ["a@example.com"])


class SeveralRowsOfOneLogin(unittest.TestCase):
    """A people.json edited by hand may hold two rows of one login. The last decides what the person may do
    (limn.security.access.roles_of), so an edit of the first alone would change nothing."""

    def test_removing_a_member_takes_every_row(self):
        """No row is left to admit them, and the record names the role they had."""
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "viewer"), ("b@example.com", "editor"))
        hit, change = remove_member(rows, "b@example.com")
        self.assertEqual(rows, rows_of(("a@example.com", "owner")))
        self.assertEqual(hit["role"], "editor")
        self.assertEqual(change, MemberChange("member_removed", {"login": "b@example.com", "previous_role": "editor"}))

    def test_a_role_is_set_in_every_row(self):
        """The role they get is the one given, whichever row is read; the record compares it with the one they had."""
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "viewer"), ("b@example.com", None))
        hit, change = set_member_role(rows, "b@example.com", "viewer")
        self.assertEqual((roles_of(rows)["b@example.com"], hit["role"]), ("viewer", "viewer"))
        self.assertEqual([x["role"] for x in rows], ["owner", "viewer", "viewer"])
        self.assertEqual(
            change,
            MemberChange("member_role", {"login": "b@example.com", "role": "viewer", "previous_role": "editor"}),
        )

    def test_the_last_owner_is_counted_by_person_and_by_the_row_that_decides(self):
        """Two rows of one owner are one owner, and an owner row that a later row overrules is none."""
        twice = [("a@example.com", "owner"), ("a@example.com", "owner"), ("b@example.com", "editor")]
        overruled = [("a@example.com", "owner"), ("b@example.com", "owner"), ("b@example.com", "viewer")]
        for pairs in (twice, overruled):
            with self.subTest(pairs=pairs):
                rows = rows_of(*pairs)
                with self.assertRaises(LastOwner):
                    remove_member(rows, "a@example.com")
                with self.assertRaises(LastOwner):
                    set_member_role(rows, "a@example.com", "viewer")
                self.assertEqual(rows, rows_of(*pairs))

    def test_a_step_that_leaves_only_an_overruled_owner_row_is_refused(self):
        """The transaction's own check reads the file as the server does."""
        with tempfile.TemporaryDirectory() as tmp:
            rows = rows_of(("a@example.com", "owner"), ("b@example.com", "owner"), ("b@example.com", "viewer"))
            path = Path(tmp) / "people.json"
            path.write_text(json.dumps({"version": 1, "people": rows}), encoding="utf-8")
            before = path.read_bytes()

            def drop_first(read):
                """Take a@example.com's row away behind the edits' back."""
                del read[0]
                return None, []

            with self.assertRaises(LastOwner):
                people_transaction(Path(tmp), drop_first, lambda action, details: None)
            self.assertEqual(path.read_bytes(), before)


class LastOwnerRule(unittest.TestCase):
    """An instance never ends up with no owner: both edits raise LastOwner instead of leaving none."""

    def test_remove_last_owner_raises(self):
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "editor"))
        with self.assertRaises(LastOwner) as got:
            remove_member(rows, "a@example.com")
        self.assertEqual(got.exception.login, "a@example.com")
        self.assertEqual(len(rows), 2)

    def test_demote_last_owner_raises(self):
        rows = rows_of(("a@example.com", "owner"))
        with self.assertRaises(LastOwner):
            set_member_role(rows, "a@example.com", "editor")
        self.assertEqual(rows[0]["role"], "owner")

    def test_keeping_the_owner_role_is_not_a_demotion(self):
        rows = rows_of(("a@example.com", "owner"))
        self.assertIsNone(set_member_role(rows, "a@example.com", "owner")[1])

    def test_remove_one_of_two_owners_is_allowed(self):
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "owner"))
        remove_member(rows, "a@example.com")
        self.assertEqual([x["login"] for x in rows], ["b@example.com"])

    def test_demote_one_of_two_owners_is_allowed(self):
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "owner"))
        set_member_role(rows, "a@example.com", "viewer")
        self.assertEqual(rows[0]["role"], "viewer")

    def test_remove_non_owner_is_allowed(self):
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "viewer"))
        remove_member(rows, "b@example.com")
        self.assertEqual([x["login"] for x in rows], ["a@example.com"])

    def test_replacing_an_owner_means_add_first_then_remove(self):
        rows = rows_of(("a@example.com", "owner"))
        add_member(rows, "b@example.com", "owner", None)
        remove_member(rows, "a@example.com")
        self.assertEqual([x["login"] for x in rows], ["b@example.com"])

    def test_last_owner_can_be_raised_inside_a_context_manager(self):
        """Raising passes through store_lock (a context manager), which sets __traceback__ on the exception."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "people.json").write_text(
                json.dumps({"version": 1, "people": rows_of(("a@example.com", "owner"))}), encoding="utf-8"
            )
            with self.assertRaises(LastOwner):
                people_transaction(Path(tmp), lambda rows: remove_member(rows, "a@example.com"), lambda a, d: None)


class CurrentOwner(unittest.TestCase):
    """current_owner: may this login still act for the owner, as the file stands now?"""

    def test_only_the_one_owner_row_of_that_login_counts(self):
        """Another owner's row, a lower role, a second row of the login, no row, and a file that cannot be read all
        say no."""
        both = rows_of(("a@example.com", "owner"), ("b@example.com", "editor"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "people.json"
            for rows, login, may in (
                (both, "a@example.com", True),
                (both, "b@example.com", False),
                (both, "c@example.com", False),
                (both + rows_of(("a@example.com", "owner")), "a@example.com", False),
            ):
                path.write_text(json.dumps({"version": 1, "people": rows}), encoding="utf-8")
                self.assertIs(current_owner(path, login), may, (login, len(rows)))
            path.write_text("{not json", encoding="utf-8")
            self.assertFalse(current_owner(path, "a@example.com"))


class Transaction(unittest.TestCase):
    """people_transaction: one lock, read, step, atomic write, audit lines in order - or nothing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"
        self.audited = []

    def audit(self, action, details):
        """The audit sink: records what the transaction reports."""
        self.audited.append((action, details))

    def test_transaction_writes_and_audits_in_order(self):
        def step(rows):
            _, first = add_member(rows, "b@example.com", "editor", None)
            _, second = add_member(rows, "a@example.com", "owner", "Ann")
            return "done", [first, second]

        self.assertEqual(people_transaction(self.state, step, self.audit), "done")
        path = self.state / "people.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([x["login"] for x in doc["people"]], ["a@example.com", "b@example.com"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(
            self.audited,
            [
                ("member_added", {"login": "b@example.com", "role": "editor"}),
                ("member_added", {"login": "a@example.com", "role": "owner"}),
            ],
        )

    def test_transaction_without_changes_audits_nothing(self):
        people_transaction(self.state, lambda rows: (None, []), self.audit)
        self.assertEqual(self.audited, [])

    def test_transaction_refuses_unusable_people_file(self):
        self.state.mkdir()
        path = self.state / "people.json"
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            people_transaction(self.state, lambda rows: (None, []), self.audit)
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(self.audited, [])

    def test_a_raising_step_writes_and_audits_nothing(self):
        self.state.mkdir()
        path = self.state / "people.json"
        before = json.dumps({"version": 1, "people": rows_of(("a@example.com", "owner"))})
        path.write_text(before, encoding="utf-8")
        with self.assertRaises(LastOwner):
            people_transaction(self.state, lambda rows: remove_member(rows, "a@example.com"), self.audit)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.audited, [])

    def test_a_step_that_leaves_no_owner_raises_and_writes_nothing(self):
        """The per-edit guard does not see a step that rewrites the rows wholesale; the transaction checks the result."""
        self.state.mkdir()
        path = self.state / "people.json"
        before = json.dumps({"version": 1, "people": rows_of(("a@example.com", "owner"), ("b@example.com", "editor"))})
        path.write_text(before, encoding="utf-8")

        def step(rows):
            rows[:] = [x for x in rows if x["login"] != "a@example.com"]
            return None, []

        with self.assertRaises(LastOwner) as caught:
            people_transaction(self.state, step, self.audit)
        self.assertEqual(caught.exception.login, "a@example.com")
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.audited, [])

    def test_a_step_that_demotes_the_only_owner_by_hand_raises(self):
        self.state.mkdir()
        (self.state / "people.json").write_text(
            json.dumps({"version": 1, "people": rows_of(("a@example.com", "owner"))}), encoding="utf-8"
        )

        def step(rows):
            rows[0]["role"] = "viewer"
            return None, []

        with self.assertRaises(LastOwner):
            people_transaction(self.state, step, self.audit)

    def test_a_file_without_an_owner_is_not_held_to_have_one(self):
        """Today's instances have no owner row; a step on them is not refused for that."""
        people_transaction(
            self.state, lambda rows: add_member(rows, "a@example.com", "editor", None)[:1] + ([],), self.audit
        )
        self.assertTrue((self.state / "people.json").exists())

    def second(self, put=lambda: None, staged=lambda: None, refused=()):
        """A second file whose stages run the two functions: `staged` before people.json changes, `put` after. The
        instance turns away `refused`."""

        @contextmanager
        def stage():
            staged()
            yield put

        return SecondFile(stage, MemberChange("second", {}), lambda logins: set(refused) & set(logins))

    def logins(self):
        """The logins people.json lists now."""
        rows = json.loads((self.state / "people.json").read_text(encoding="utf-8"))["people"]
        return [row["login"] for row in rows]

    def swap(self, rows):
        """A step that takes b out and puts c in."""
        return None, [remove_member(rows, "b@example.com")[1], add_member(rows, "c@example.com", "editor", None)[1]]

    def seed_two(self):
        """people.json with the owner a and the viewer b."""
        rows = rows_of(("a@example.com", "owner"), ("b@example.com", "viewer"))
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "people.json").write_text(json.dumps({"version": 1, "people": rows}), encoding="utf-8")

    def test_a_row_goes_only_after_the_second_file_is_in_place(self):
        """At every moment between the writes a row that goes is still there: without it a viewer would be a stranger,
        whom an open instance lets in as an editor. All of it happens under the lock, and the audit lines follow."""
        self.seed_two()
        seen = []

        def look():
            """What another process finds now."""
            seen.append((self.logins(), len(self.audited), self.lock_is_held()))

        people_transaction(self.state, self.swap, self.audit, self.second(put=look, staged=look))
        both = ["a@example.com", "b@example.com", "c@example.com"]
        self.assertEqual(seen, [(both[:2], 0, True), (both, 0, True)])
        self.assertEqual(self.logins(), ["a@example.com", "c@example.com"])
        self.assertEqual([action for action, _ in self.audited], ["member_removed", "member_added", "second"])
        self.assertEqual(stat.S_IMODE((self.state / "people.json").stat().st_mode), 0o600)

    def test_a_row_of_someone_turned_away_goes_before_the_second_file_changes(self):
        """The second file may let in whoever has a row. Someone who does not get in now has none by then, and the
        audit line of that stands whether or not the second file follows."""
        for lands in (True, False):
            with self.subTest(lands=lands):
                self.seed_two()
                self.audited.clear()
                seen = []

                def put(seen=seen, lands=lands):
                    """Note the rows of this moment, and fail unless the file is to land."""
                    seen.append(self.logins())
                    if not lands:
                        raise OSError("input/output error")

                with contextlib.nullcontext() if lands else self.assertRaises(OSError):
                    people_transaction(
                        self.state, self.swap, self.audit, self.second(put=put, refused=["b@example.com"])
                    )
                self.assertEqual(seen, [["a@example.com", "c@example.com"]])
                self.assertEqual(self.logins(), ["a@example.com", "c@example.com"])
                lines = ["member_removed", "member_added", *(["second"] if lands else [])]
                self.assertEqual([action for action, _ in self.audited], lines)

    def test_nothing_changes_when_the_step_raises_or_the_second_file_cannot_be_written(self):
        """A refused step never begins the second file, and a second file without room leaves people.json as it was."""
        self.seed_two()
        before = (self.state / "people.json").read_bytes()

        def full():
            """A disk without room."""
            raise OSError("disk full")

        ran = []
        with self.assertRaises(ValueError):
            people_transaction(
                self.state,
                lambda rows: add_member(rows, "has space", "editor", None),
                self.audit,
                self.second(staged=lambda: ran.append(1)),
            )
        with self.assertRaises(OSError):
            people_transaction(self.state, self.swap, self.audit, self.second(staged=full))
        self.assertEqual((ran, self.audited), ([], []))
        self.assertEqual((self.state / "people.json").read_bytes(), before)

    def test_a_second_file_that_cannot_be_put_in_place_leaves_the_added_rows_and_their_audit_lines(self):
        """The row that was to go is still there, and no line says that it went."""
        self.seed_two()

        def fail():
            """A disk that fails."""
            raise OSError("input/output error")

        with self.assertRaises(OSError):
            people_transaction(self.state, self.swap, self.audit, self.second(put=fail))
        self.assertEqual(self.logins(), ["a@example.com", "b@example.com", "c@example.com"])
        self.assertEqual([action for action, _ in self.audited], ["member_added"])

    def test_a_row_that_cannot_be_taken_out_last_is_not_audited_as_gone(self):
        """Both files stand with what they add; only the last write, which takes b out, fails."""
        self.seed_two()
        people = self.state / "people.json"

        def put():
            """Leave no place for the last write: a folder stands where people.json was."""
            people.rename(self.state / "kept.json")
            people.mkdir()

        with self.assertRaises(OSError):
            people_transaction(self.state, self.swap, self.audit, self.second(put=put))
        self.assertEqual([action for action, _ in self.audited], ["member_added", "second"])

    def lock_is_held(self):
        """Is the people lock held by some other descriptor right now (a non-blocking flock is refused)?"""
        with open(self.state / ".people.lock", "a+b") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    def test_transaction_holds_the_lock_while_the_step_runs(self):
        """store_lock does not nest: a second acquisition in the same process would block forever. So the step must
        find the lock already held - a non-blocking flock from another descriptor is refused - and never take it."""
        held = []

        def step(rows):
            with open(self.state / ".people.lock", "a+b") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    held.append(True)
                else:
                    held.append(False)
            return None, []

        people_transaction(self.state, step, self.audit)
        self.assertEqual(held, [True])

    def test_transaction_releases_the_lock_afterwards(self):
        people_transaction(self.state, lambda rows: (None, []), self.audit)
        with open(self.state / ".people.lock", "a+b") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_audit_runs_while_the_lock_is_held(self):
        held = []

        def audit(action, details):
            with open(self.state / ".people.lock", "a+b") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    held.append(True)
                else:
                    held.append(False)

        people_transaction(
            self.state, lambda rows: (None, [add_member(rows, "a@example.com", "owner", None)[1]]), audit
        )
        self.assertEqual(held, [True])


if __name__ == "__main__":
    unittest.main()
