"""limn.security.people_store - people.json's record check, stored text and write, and the @-tag candidates, with no server.

This file pins the module's own contracts and its import boundary; PeopleOnTheServer at the end records people
through server.py (only people, throttled, atomic) and checks the HTTP side (a visit records the person, GET
/api/people). Roles are test_access.py.

Run: uv run pytest -q src/limn/collaboration/tests/test_people.py
"""

import ast
import contextlib
import io
import json
import os
import socket
import stat
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from limn.pins.application import people_facts
from limn.security import people_store as people
from limn.security.access import LOCAL_ACTOR
from limn.security.people_parse import is_actor, people_rows
from limn.security.people_store import (
    PeopleBook,
    PeopleUnreadable,
    UnreadableWarning,
    known_people,
    load_people,
    people_text,
    record_person,
)

from helpers import Base, add_pin, ps, req, split_resp

PEOPLE_PY = Path(people.__file__)


def agent(a):
    """The agent rule the server passes in: 'local' or an API-token login."""
    return a.get("login", "local") == "local" or str(a.get("login")).startswith("agent:")


def record(book, actor, now, role=None, default_role="editor", managed="not-managed"):
    """record_person on an instance whose access flag reads `managed`; the default is the unmanaged instance these
    tests run on, where a first visit still records a row."""
    return record_person(book, actor, now, role, default_role, lambda login: managed != "not-managed")


class ModuleBoundary(unittest.TestCase):
    """people.py sits below the server: the state dir, lock, memo, clock and agent rule come in as arguments."""

    def test_imports_only_the_standard_library_and_limn_files(self):
        """No server, HTTP, subprocess or clock import; of limn only the file helpers, the paths, the row parser, leaf
        modules, and the store of the readers of papers, which who is removed goes out of."""
        tree = ast.parse(PEOPLE_PY.read_text(encoding="utf-8"))
        modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(
            {m for m in modules if m.startswith("limn")},
            {
                "limn.platform.files",
                "limn.platform.text",
                "limn.runtime.paths",
                "limn.security.people_parse",
                "limn.security.readers_store",
                "limn.security.values",
            },
        )
        self.assertFalse({"http", "http.server", "urllib", "subprocess", "time"} & modules)

    def test_reads_no_server_global(self):
        """No run-argument object or server helper is named in the module."""
        tree = ast.parse(PEOPLE_PY.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"C", "PEOPLE_LOCK", "_PEOPLE_SEEN", "read_pins", "DEFAULT_ROLE", "LOCAL_ACTOR"})


class Records(unittest.TestCase):
    """people_rows(), is_actor() and people_text(): what a people.json entry may be and how it is stored."""

    def test_only_entries_with_a_login_are_kept(self):
        """Entries that name nobody are dropped, never raised; a bad name goes and its row stays, as it holds a role."""
        d = {
            "people": [
                {"login": "a", "name": "A"},
                {"login": ""},
                {"name": "x"},
                {"login": "b", "name": 3},
                "junk",
                {"login": "c", "pic": None},
            ]
        }
        self.assertEqual([x["login"] for x in people_rows(d)], ["a", "b", "c"])
        self.assertFalse(is_actor({"login": "a", "pic": 1}))
        self.assertFalse(is_actor("a"))

    def test_stored_text_is_sorted_versioned_and_keeps_non_ascii(self):
        """{"version": 1, "people": [...]} by login, one-space indent, newline at the end."""
        text = people_text([{"login": "b", "name": "서준"}, {"login": "a", "name": "A"}])
        self.assertEqual(
            text,
            json.dumps(
                {"version": 1, "people": [{"login": "a", "name": "A"}, {"login": "b", "name": "서준"}]},
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
        )

    def test_a_missing_file_reads_as_nobody(self):
        """load_people() of a file that does not exist is [] - a new instance has recorded no one yet."""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_people(Path(tmp) / "people.json"), [])

    def test_a_file_that_exists_but_cannot_be_used_is_unreadable_not_empty(self):
        """Truncated or invalid JSON, bytes that are not UTF-8, an empty file, a document of another shape and a
        directory are PeopleUnreadable naming the file - never [], which would read as "nobody has a role"."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "people.json"
            for raw in (b'{"version": 1, "peo', b"{", b"\xff\xfe", b"", b"[]", b'{"version": 1}', b'{"people": {}}'):
                p.write_bytes(raw)
                got = load_people(p)
                self.assertIsInstance(got, PeopleUnreadable, raw)
                self.assertIn(str(p), got.reason, raw)
            p.unlink()
            p.mkdir()
            self.assertIsInstance(load_people(p), PeopleUnreadable)

    def test_a_deeply_nested_file_is_unreadable_not_an_exception(self):
        """200,000 nested brackets are past the parser's depth: the RecursionError must not escape the read every
        request makes (it would answer 500 internal instead of 403 people_unreadable)."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "people.json"
            p.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
            got = load_people(p)
            self.assertIsInstance(got, PeopleUnreadable)
            self.assertIn(str(p), got.reason)


class Known(unittest.TestCase):
    """known_people(): the @-tag candidates from people.json rows and the pins."""

    def test_people_and_pin_actors_without_agents(self):
        """people.json first (with last_seen), then author, *_by and thread posters; agents and bad actors skipped."""
        rows = [{"login": "a@example.com", "name": "A", "last_seen": "t1"}]
        pins = [
            {
                "author": {"login": "b@example.com", "name": "B", "pic": "p"},
                "closed_by": {"login": "local", "name": "로컬"},
                "done_by": {"login": "agent:bot", "name": "bot"},
                "note": {"login": "n@example.com"},
                "thread": [
                    {"by": {"login": "a@example.com", "name": "Other", "pic": "q"}},
                    {"by": {"login": "b@example.com", "name": "B", "pic": "later"}},
                    {"by": {"login": ""}},
                    {"by": {"login": 7}},
                ],
            }
        ]
        self.assertEqual(
            known_people(rows, [actor for pin in pins for actor in people_facts(pin)], agent),
            {
                "a@example.com": {"login": "a@example.com", "name": "A", "last_seen": "t1", "pic": "q"},
                "b@example.com": {"login": "b@example.com", "name": "B", "pic": "p"},
            },
        )

    def test_a_name_falls_back_to_the_login(self):
        """An actor without a name is shown by login."""
        self.assertEqual(
            known_people([], [{"login": "z@example.com"}], agent),
            {"z@example.com": {"login": "z@example.com", "name": "z@example.com"}},
        )


class Candidates(unittest.TestCase):
    """candidates(): GET /api/people's order and roles."""

    def test_seen_people_first_then_by_name_each_with_its_role(self):
        """Everyone with a last_seen comes before everyone without; within each, names sort ignoring case. Each
        entry is a copy with the role role_of gives its login."""
        known = {
            "z@example.com": {"login": "z@example.com", "name": "zed"},
            "b@example.com": {"login": "b@example.com", "name": "Bob", "last_seen": "t"},
            "a@example.com": {"login": "a@example.com", "name": "amy"},
            "c@example.com": {"login": "c@example.com", "name": "Cy", "last_seen": "t"},
        }
        listed = people.candidates(known, lambda login: "owner" if login == "c@example.com" else "editor")
        self.assertEqual([p["name"] for p in listed], ["Bob", "Cy", "amy", "zed"])
        self.assertEqual([p["role"] for p in listed], ["editor", "owner", "editor", "editor"])
        self.assertNotIn("role", known["b@example.com"])


class Write(unittest.TestCase):
    """record_person(): when people.json is written, and what an entry keeps."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = PeopleBook(Path(self.tmp.name), threading.Lock(), {}, UnreadableWarning())

    def rows(self):
        """people.json as stored now."""
        return load_people(self.book.path)

    def test_a_first_visit_writes_a_private_entry_without_a_role(self):
        """first_seen/last_seen are the local time of now; no role field for the default role; mode 0600."""
        self.assertTrue(record(self.book, {"login": "a@example.com", "name": "A"}, 0.0, None, "editor"))
        (entry,) = self.rows()
        self.assertEqual(set(entry), {"login", "name", "first_seen", "last_seen"})
        self.assertEqual(stat.S_IMODE(os.stat(self.book.path).st_mode), 0o600)

    def test_a_given_role_is_kept_only_when_it_is_not_the_default(self):
        """The local owner is recorded as owner; 'editor' is not written."""
        record(self.book, {"login": "o@example.com", "name": "O"}, 0.0, "owner", "editor")
        record(self.book, {"login": "e@example.com", "name": "E"}, 0.0, "editor", "editor")
        self.assertEqual(
            {x["login"]: x.get("role") for x in self.rows()}, {"o@example.com": "owner", "e@example.com": None}
        )

    def test_an_unchanged_person_is_not_rewritten_within_the_touch_interval(self):
        """Same name and pic within PEOPLE_TOUCH_S: no write; a name change or a stale last_seen: a write."""
        actor = {"login": "a@example.com", "name": "A"}
        record(self.book, actor, 100.0, None, "editor")
        self.assertFalse(record(self.book, actor, 100.0 + people.PEOPLE_TOUCH_S - 1, None, "editor"))
        self.assertTrue(record(self.book, {"login": "a@example.com", "name": "A2", "pic": "p"}, 101.0, None, "editor"))
        self.assertEqual((self.rows()[0]["name"], self.rows()[0]["pic"]), ("A2", "p"))
        self.assertTrue(
            record(
                self.book,
                {"login": "a@example.com", "name": "A2", "pic": "p"},
                101.0 + people.PEOPLE_TOUCH_S,
                None,
                "editor",
            )
        )

    def test_a_new_name_or_a_new_picture_alone_is_written_at_once(self):
        """Either one is enough: the people list and the '@' menu show both."""
        for at, actor in enumerate(
            (
                {"login": "a@example.com", "name": "A", "pic": "p"},
                {"login": "a@example.com", "name": "A2", "pic": "p"},
                {"login": "a@example.com", "name": "A2", "pic": "q"},
            )
        ):
            self.assertTrue(record(self.book, actor, 100.0 + at, None, "editor"), actor)
            self.assertEqual((self.rows()[0]["name"], self.rows()[0]["pic"]), (actor["name"], actor["pic"]))

    def test_a_member_role_set_meanwhile_is_kept(self):
        """The file is re-read under the lock, so a role `limn member` wrote survives the visit."""
        self.book.path.write_text(
            people_text([{"login": "a@example.com", "name": "A", "role": "viewer"}]), encoding="utf-8"
        )
        record(self.book, {"login": "a@example.com", "name": "A"}, 0.0, "owner", "editor")
        self.assertEqual(self.rows()[0]["role"], "viewer")

    def test_a_clock_set_back_does_not_stop_the_record(self):
        """A record from a time that has not come yet - the clock ran ahead and was put right - says nothing about the
        last ten minutes: the next change is written, at its own time, and the one after it waits as ever."""
        actor = {"login": "a@example.com", "name": "A"}
        ahead, right = 100_000.0, 1_000.0
        self.assertTrue(record(self.book, actor, ahead, None, "editor"))
        self.assertTrue(record(self.book, actor, right, None, "editor"))
        self.assertEqual(self.rows()[0]["last_seen"], datetime.fromtimestamp(right).strftime("%Y-%m-%d %H:%M:%S"))
        self.assertFalse(record(self.book, actor, right + 1, None, "editor"))

    def test_a_failed_write_returns_false_and_is_not_memoised(self):
        """people.json that cannot be replaced (a directory) is a warning and False; the next call tries again."""
        self.book.path.mkdir()
        self.assertFalse(record(self.book, {"login": "a@example.com", "name": "A"}, 0.0, None, "editor"))
        self.assertEqual(self.book.seen, {})


class ManagedRecording(unittest.TestCase):
    """While access.json hands admission to people.json, the recorder updates rows and creates none: a row it created
    would be a membership, and the request that creates it may be one the owner has just revoked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = PeopleBook(Path(self.tmp.name), threading.Lock(), {}, UnreadableWarning())

    def rows(self):
        """people.json as stored now."""
        return load_people(self.book.path)

    def test_a_person_with_no_row_is_not_recorded_while_managed(self):
        """The race the flag closes: the owner removes a member, whose request is still running and ends in a record.
        Recreating the row would readmit them - with no role field, which reads as editor."""
        self.book.path.write_text(
            people_text([{"login": "o@example.com", "name": "O", "role": "owner"}]), encoding="utf-8"
        )
        before = self.book.path.read_bytes()
        self.assertFalse(record(self.book, {"login": "bob@example.com", "name": "Bob"}, 0.0, None, "editor", "managed"))
        self.assertEqual(self.book.path.read_bytes(), before)
        # The outcome is memoised like a write, so the same request's next POST does not retake the lock to decide
        # nothing again (see test_the_no_row_outcome_is_memoised_so_a_second_post_takes_no_lock).
        self.assertEqual(self.book.seen, {(str(self.book.path), "bob@example.com"): ("Bob", None, 0.0)})

    def test_an_existing_row_is_still_updated_while_managed(self):
        """A member's visit keeps being recorded: the name, the picture and last_seen are written, the role is not."""
        self.book.path.write_text(
            people_text([{"login": "a@example.com", "name": "old", "role": "viewer"}]), encoding="utf-8"
        )
        self.assertTrue(
            record(self.book, {"login": "a@example.com", "name": "A", "pic": "p"}, 0.0, None, "editor", "managed")
        )
        (entry,) = self.rows()
        self.assertEqual((entry["name"], entry["pic"], entry["role"]), ("A", "p", "viewer"))
        self.assertIn("last_seen", entry)

    def test_an_unusable_access_file_creates_no_row_either(self):
        """An unusable flag fails closed everywhere else; it must not be the one state that grows the member list."""
        self.assertFalse(record(self.book, {"login": "a@example.com", "name": "A"}, 0.0, None, "editor", "unusable"))
        self.assertFalse(self.book.path.exists())

    def test_an_unmanaged_instance_still_records_a_first_visit(self):
        """Today's behaviour, unchanged: without the flag the first changing POST of a person writes their row."""
        self.assertTrue(record(self.book, {"login": "a@example.com", "name": "A"}, 0.0, None, "editor"))
        self.assertEqual([x["login"] for x in self.rows()], ["a@example.com"])

    def test_the_no_row_outcome_is_memoised_so_a_second_post_takes_no_lock(self):
        """Under --auth local with the flag on, the local owner's every changing POST reaches this path - they hold
        owner authority without a row, so no row is created. It used to return from inside the cross-process lock
        without memoising, so each POST took the people flock and wrote nothing. The outcome is memoised like a
        write: the next POST of the same login inside PEOPLE_TOUCH_S never opens the transaction (the flag is read
        under the lock, so an unread flag is an unopened transaction), and past that life the path is tried again."""
        flags = []

        def row_admits(login):
            """Say the flag is on, and count the reads that happen under the lock."""
            flags.append(1)
            return True

        actor = {"login": "dana@example.com", "name": "Dana"}
        self.assertFalse(record_person(self.book, actor, 0.0, "owner", "editor", row_admits))
        self.assertEqual(self.book.seen, {(str(self.book.path), "dana@example.com"): ("Dana", None, 0.0)})
        self.assertFalse(record_person(self.book, actor, 1.0, "owner", "editor", row_admits))
        self.assertEqual(len(flags), 1)
        self.assertFalse(record_person(self.book, actor, people.PEOPLE_TOUCH_S, "owner", "editor", row_admits))
        self.assertEqual(len(flags), 2)
        self.assertFalse(self.book.path.exists())

    def test_the_flag_is_read_inside_the_lock(self):
        """The flag decides against the file the write is about to replace: it is read under the people lock, after
        the rows, not when the request began."""
        order = []
        real = people.load_people

        def watched(path):
            """Note the read of the rows, then read them."""
            order.append("rows")
            return real(path)

        def row_admits(login):
            """Note the read of the flag, and say the flag is on."""
            order.append("flag")
            self.assertTrue((self.book.state / ".people.lock").exists())
            return True

        with mock.patch.object(people, "load_people", watched):
            record_person(self.book, {"login": "a@example.com", "name": "A"}, 0.0, None, "editor", row_admits)
        self.assertEqual(order, ["rows", "flag"])
        self.assertFalse(self.book.path.exists())


class Unreadable(unittest.TestCase):
    """record_person() never rewrites a people.json it cannot read: that would erase every role in it, the owner's too."""

    def setUp(self):
        """A state folder whose people.json held an owner and is now truncated."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = PeopleBook(Path(self.tmp.name), threading.Lock(), {}, UnreadableWarning())
        self.good = people_text([{"login": "o@example.com", "name": "O", "role": "owner"}]).encode()
        self.book.path.write_bytes(self.good[:-9])

    def test_a_visit_writes_nothing_and_warns_once(self):
        """Every visit returns False and leaves the bytes as they were; only the first prints the warning, and
        nothing is memoised, so the visit is recorded next to the owner once the file reads again."""
        broken = self.book.path.read_bytes()
        with mock.patch("sys.stderr", io.StringIO()) as err:
            for now in (0.0, 1.0, 2.0 + people.PEOPLE_TOUCH_S):
                self.assertFalse(record(self.book, {"login": "a@example.com", "name": "A"}, now, None, "editor"))
        self.assertEqual(self.book.path.read_bytes(), broken)
        self.assertEqual(err.getvalue().count("warning:"), 1, err.getvalue())
        self.assertIn(str(self.book.path), err.getvalue())
        self.assertEqual(self.book.seen, {})
        self.book.path.write_bytes(self.good)
        self.assertTrue(record(self.book, {"login": "a@example.com", "name": "A"}, 3.0, None, "editor"))
        rows = load_people(self.book.path)
        self.assertEqual(
            [(x["login"], x.get("role")) for x in rows], [("a@example.com", None), ("o@example.com", "owner")]
        )

    def test_a_new_breakage_after_a_good_read_warns_again(self):
        """The warning is once per breakage, not once per process: a good read in between re-arms it."""
        warning, path = self.book.warning, self.book.path
        with mock.patch("sys.stderr", io.StringIO()) as err:
            warning.note(path, load_people(path))
            warning.note(path, load_people(path))
            path.write_bytes(self.good)
            warning.note(path, load_people(path))
            path.write_bytes(b"{")
            warning.note(path, load_people(path))
        self.assertEqual(err.getvalue().count("warning:"), 2, err.getvalue())


class PeopleOnTheServer(Base):
    """people.json through server.py: only people are recorded, at most every ten minutes unless they changed, written
    atomically; opening the viewer records the person, and GET /api/people adds the pins' actors."""

    S = {"login": "bob@example.com", "name": "Bob Park"}

    W = {"login": "wendy@example.com", "name": "Wendy Kim"}

    HS = {"Tailscale-User-Login": "bob@example.com", "Tailscale-User-Name": "Bob Park"}

    HW = {"Tailscale-User-Login": "wendy@example.com", "Tailscale-User-Name": "Wendy Kim"}

    def setUp(self):
        super().setUp()

    def test_people_json_records_humans_only_and_throttles(self):
        self.assertFalse(ps.APP.people_directory.record(dict(LOCAL_ACTOR)))
        self.assertFalse(ps.APP.C.people_file.exists())
        self.assertTrue(ps.APP.people_directory.record(dict(self.S, pic="https://p/s.png"), now=1000))
        # same value within 10 minutes — not written
        self.assertFalse(ps.APP.people_directory.record(dict(self.S, pic="https://p/s.png"), now=1100))
        self.assertTrue(
            ps.APP.people_directory.record(dict(self.S, name="Bob P."), now=1101)
        )  # written when the name changes
        self.assertTrue(ps.APP.people_directory.record(dict(self.W), now=2000))
        d = json.loads(ps.APP.C.people_file.read_text(encoding="utf-8"))
        self.assertEqual(d["version"], 1)
        self.assertEqual([p["login"] for p in d["people"]], [self.S["login"], self.W["login"]])
        s = d["people"][0]
        self.assertEqual((s["name"], s["pic"]), ("Bob P.", "https://p/s.png"))
        self.assertTrue(s["first_seen"] <= s["last_seen"])

    def test_people_json_write_is_atomic(self):
        ps.APP.people_directory.record(dict(self.S), now=1000)
        before = ps.APP.C.people_file.read_bytes()
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            self.assertFalse(ps.APP.people_directory.record(dict(self.W), now=2000))
        self.assertEqual(ps.APP.C.people_file.read_bytes(), before)  # the old file is unchanged (no half-written file)
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            ps.APP.notices.emit_events([{"type": "mention", "pin": 1, "to": ["x"]}])
        self.assertFalse(ps.APP.C.events_file.exists())

    def add_request(self):
        """The bytes of Bob's request for a new pin on main.tex."""
        body = json.dumps({"file": str(self.main), "lo": 4, "hi": 5}).encode()
        return req("POST", "/api/pin", body, {**self.HS, "Content-Type": "application/json"})

    def test_a_person_is_recorded_although_their_connection_dropped_before_the_answer(self):
        """The pin is saved whether or not its author is still there to read so - a phone that left the network - and
        with it the person: every POST that changed something counts in the member list (docs/handbook/api.md)."""
        client, server = socket.socketpair()
        with server:
            client.sendall(self.add_request())
            client.close()
            ps.Handler(server, ("127.0.0.1", 0), None)
        self.assertEqual(len(ps.APP.snapshot_pins()), 1)
        self.assertEqual([p["login"] for p in ps.APP.people_directory.load()], [self.S["login"]])

    def test_a_failure_to_record_a_person_never_sends_a_second_answer(self):
        """The write of people.json fails in a way nobody foresaw. The pin was saved and answered: a 500 after that
        answer would be read as the answer to the connection's next request."""
        unforeseen = mock.patch.object(people, "people_text", side_effect=UnicodeEncodeError("utf-8", "x", 0, 1, "odd"))
        with contextlib.redirect_stderr(io.StringIO()) as err, unforeseen:
            out = self.talk(self.add_request())
        self.assertEqual((split_resp(out)[0], out.count(b"HTTP/1.1 ")), (200, 1), out)
        self.assertIn("UnicodeEncodeError", err.getvalue())

    def test_reads_do_not_register_people_and_api_merges_pin_actors(self):
        """ADR-0027: only stored people and pin actors become candidates."""
        self.talk(req("GET", "/", headers=self.HW))
        self.talk(req("GET", "/api/meta?light=1", headers=self.HS))  # polling doesn't count
        self.assertEqual([p["login"] for p in ps.APP.people_directory.load()], [])
        add_pin({"file": str(self.main), "lo": 4, "hi": 5, "note": "x"}, dict(self.S)).record["id"]
        code, _, raw = split_resp(self.talk(req("GET", "/api/people", headers=self.HW)))
        d = json.loads(raw)
        self.assertEqual(sorted(p["login"] for p in d["people"]), [self.S["login"]])
        self.assertEqual(d["me"]["login"], self.W["login"])
        self.assertNotIn("local", [p["login"] for p in d["people"]])


if __name__ == "__main__":
    unittest.main()
