"""POST /api/pair-link (spec §2 쓰기): the request, its answer - the changed pair's brief - and what it writes.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_link_http.py
"""

import json
import os
from unittest import mock

from limn.pins.store import PinStore
from limn.runtime.documents import Doc

from helpers import ps
from helpers_access import ALICE, AccessBase
from helpers_pairs import serve_pair, write, write_links

ALICE_BY = {"login": "alice@example.com", "name": "Alice Kim"}


class LinkHttpTest(AccessBase):
    """ms=en served through the app, with nt, a LaTeX document in no pair, after them. Alice, a tailnet person no
    people.json names yet, may change things; a recorded change adds her."""

    def setUp(self):
        """The pair and nt."""
        super().setUp()
        nt = write(self.src, "nt/main.tex", "\\documentclass{article}\n\\begin{document}\nNotes.\n\\end{document}\n")
        serve_pair(self, extra=(Doc("nt", "Notes", "tex", nt.parent, nt, paths=ps.APP.C.paths),))

    def link(self, body, path="/api/pair-link"):
        """POST body as Alice; (status, decoded body)."""
        return self.call("POST", path, body, ALICE)

    def stored(self):
        """pairs.json as stored."""
        return json.loads(ps.APP.C.pairs_file.read_text(encoding="utf-8"))

    def people(self):
        """The logins people.json holds, [] without the file."""
        path = ps.APP.C.people_file
        if not path.exists():
            return []
        return [row["login"] for row in json.loads(path.read_text(encoding="utf-8"))["people"]]

    def test_the_answer_is_the_changed_pairs_brief(self):
        """The answer is what /api/docs says of the pair afterwards."""
        code, answer = self.link({"doc": "ms", "linked": False})
        self.assertEqual(code, 200, answer)
        self.assertEqual(list(answer), ["doc", "role", "linked", "at", "by", "lag_state", "lag_n", "pair_rev"])
        self.assertEqual((answer["lag_state"], answer["lag_n"]), ("off", None))
        self.assertEqual(
            (answer["doc"], answer["role"], answer["linked"], answer["by"]), ("en", "source", False, ALICE_BY)
        )
        _, docs = self.call("GET", "/api/docs", headers=ALICE)
        self.assertEqual(next(d for d in docs["docs"] if d["key"] == "ms")["pair"], answer)

    def test_either_key_of_the_pair_names_it(self):
        """doc=en switches the same pair, answered from en's side."""
        code, answer = self.link({"doc": "en", "linked": False})
        self.assertEqual((code, answer["doc"], answer["role"]), (200, "ms", "translation"))
        self.assertFalse(self.stored()["links"]["ms=en"]["linked"])

    def test_the_same_value_writes_nothing_and_answers_200(self):
        """Linked with no file, and unlinked when the file says so: nothing is written and no one is recorded."""
        code, answer = self.link({"doc": "ms", "linked": True})
        self.assertEqual((code, answer["linked"]), (200, True))
        self.assertFalse(ps.APP.C.pairs_file.exists())
        write_links({"ms=en": {"linked": False}})
        before = ps.APP.C.pairs_file.stat().st_mtime_ns, ps.APP.C.pairs_file.read_bytes()
        code, answer = self.link({"doc": "ms", "linked": False})
        self.assertEqual((code, answer["linked"]), (200, False))
        self.assertEqual((ps.APP.C.pairs_file.stat().st_mtime_ns, ps.APP.C.pairs_file.read_bytes()), before)
        self.assertEqual(self.people(), [])

    def test_a_changed_value_records_who_and_when(self):
        """The entry names Alice and the time, and people.json has her afterwards."""
        self.assertEqual(self.link({"doc": "ms", "linked": False})[0], 200)
        entry = self.stored()["links"]["ms=en"]
        self.assertEqual((entry["linked"], entry["by"]), (False, ALICE_BY))
        self.assertRegex(entry["at"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertIsInstance(entry["ts"], float)
        self.assertIn("alice@example.com", self.people())

    def test_linked_must_be_a_json_boolean(self):
        """A string, a number, null or no value is refused before anything is read."""
        for body in (
            {"doc": "ms", "linked": "true"},
            {"doc": "ms", "linked": 1},
            {"doc": "ms", "linked": None},
            {"doc": "ms"},
        ):
            with self.subTest(body=body):
                code, answer = self.link(body)
                self.assertEqual((code, answer["reason"]), (400, "bad_linked"))
        self.assertFalse(ps.APP.C.pairs_file.exists())

    def test_a_document_in_no_pair_is_404_no_pair(self):
        """nt is served but in no pair."""
        code, answer = self.link({"doc": "nt", "linked": False})
        self.assertEqual((code, answer["reason"]), (404, "no_pair"))

    def test_doc_in_query_and_body_must_agree(self):
        """The document rule of every POST: a query doc and a body doc that differ are refused."""
        code, answer = self.link({"doc": "ms", "linked": False}, "/api/pair-link?doc=en")
        self.assertEqual((code, answer["reason"]), (400, "doc_mismatch"))
        self.assertFalse(ps.APP.C.pairs_file.exists())

    def test_an_unreadable_state_file_is_503_and_nothing_is_written(self):
        """pairs.json that cannot be opened (here a folder) is refused, and neither it nor pins.md changes."""
        ps.APP.C.pairs_file.mkdir()
        before = ps.APP.C.pins_md.read_bytes() if ps.APP.C.pins_md.exists() else None
        code, answer = self.link({"doc": "ms", "linked": False})
        self.assertEqual((code, answer["reason"]), (503, "pair_state_unreadable"))
        self.assertTrue(answer["error"])
        self.assertTrue(ps.APP.C.pairs_file.is_dir())
        self.assertEqual(ps.APP.C.pins_md.read_bytes() if ps.APP.C.pins_md.exists() else None, before)
        self.assertEqual(self.people(), [])

    def test_a_state_file_that_opens_again_is_read_again(self):
        """pairs.json that cannot be opened for its mode alone - same inode, size and modification time - answers 503;
        once it opens again it is read again, so the 503 is not remembered."""
        if os.geteuid() == 0:
            self.skipTest("root opens a file whatever its mode")
        write_links({"ms=en": {"linked": True}})
        path = ps.APP.C.pairs_file
        path.chmod(0)
        try:
            code, answer = self.link({"doc": "ms", "linked": False})
            self.assertEqual((code, answer["reason"]), (503, "pair_state_unreadable"))
        finally:
            path.chmod(0o600)
        code, answer = self.link({"doc": "ms", "linked": False})
        self.assertEqual((code, answer["linked"]), (200, False))
        self.assertEqual(self.stored()["links"]["ms=en"]["linked"], False)

    def test_each_switch_answers_the_value_it_wrote(self):
        """A later switch that lands between this one's write and its answer does not become this one's answer: it
        answers the value and the person it wrote."""
        real = PinStore.write_link

        def then_another(store, data, backup, render):
            """Write as the store writes, then let a later switch (linked, by no one) replace the file."""
            out = real(store, data, backup, render)
            write_links({"ms=en": {"linked": True}})
            return out

        with mock.patch.object(PinStore, "write_link", then_another):
            code, answer = self.link({"doc": "ms", "linked": False})
        self.assertEqual((code, answer["linked"], answer.get("by")), (200, False, ALICE_BY))

    def test_a_damaged_state_file_is_rewritten_even_for_the_same_value(self):
        """A damaged file reads as unlinked; asking unlinked still rewrites it, keeping its bytes in a .bak."""
        ps.APP.C.pairs_file.write_text("not json\n", encoding="utf-8")
        code, answer = self.link({"doc": "ms", "linked": False})
        self.assertEqual((code, answer["linked"]), (200, False))
        self.assertNotIn("link_error", answer)
        self.assertEqual(self.stored()["links"]["ms=en"]["linked"], False)
        backups = sorted(ps.APP.C.state.glob("pairs.json.corrupt-*.bak"))
        self.assertEqual([b.read_text(encoding="utf-8") for b in backups], ["not json\n"])
