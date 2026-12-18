"""GET /api/pair (spec §8): a pair's facts as the document entries carry them, and how many bundles of each level its
alignment holds; the document rule and the paging values of the request.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_pair_http.py
"""

import json
import re

from limn.runtime.documents import Doc

from helpers import Base, ps, req, split_resp
from helpers_pairs import serve_pair, write

PAIR_REV = re.compile(r"[0-9a-f]{12}")


class PairHttpTest(Base):
    """ms=en served through the app, with nt, a LaTeX document in no pair, after them."""

    def setUp(self):
        """The pair, and nt."""
        super().setUp()
        nt = write(self.src, "nt/main.tex", "\\documentclass{article}\n\\begin{document}\nNotes.\n\\end{document}\n")
        serve_pair(self, extra=(Doc("nt", "Notes", "tex", nt.parent, nt, paths=ps.APP.C.paths),))

    def get(self, path):
        """(status, decoded JSON body) of a GET."""
        status, _, body = split_resp(self.talk(req("GET", path)))
        return status, json.loads(body)

    def test_pair_answers_the_facts_and_the_block_counts(self):
        """The answer is the document entry's pair and the bundle counts by level; nothing else."""
        status, body = self.get("/api/pair?doc=ms")
        self.assertEqual(status, 200, body)
        self.assertEqual(list(body), ["pair", "blocks"])
        self.assertEqual(body["blocks"], {"block": 2, "group": 1, "section": 0})
        pair = body["pair"]
        self.assertRegex(pair.pop("pair_rev"), PAIR_REV)
        self.assertEqual(pair, {"doc": "en", "role": "source", "linked": True})
        status, docs = self.get("/api/docs")
        entry = next(d for d in docs["docs"] if d["key"] == "ms")
        self.assertEqual(self.get("/api/pair?doc=ms")[1]["pair"], entry["pair"])
        status, back = self.get("/api/pair?doc=en")
        self.assertEqual((back["pair"]["doc"], back["pair"]["role"]), ("ms", "translation"))
        self.assertEqual(back["blocks"], body["blocks"])

    def test_the_rev_beside_the_counts_is_that_of_the_alignment_counted(self):
        """With nothing remembered for today's files, the counts align the pair now; the pair_rev of the same answer is
        already that alignment's - the one /api/docs carries after it."""
        status, body = self.get("/api/pair?doc=ms")
        self.assertEqual(status, 200, body)
        entry = next(d for d in self.get("/api/docs")[1]["docs"] if d["key"] == "ms")
        self.assertEqual(body["pair"]["pair_rev"], entry["pair"]["pair_rev"])

    def test_a_document_in_no_pair_is_404_no_pair(self):
        """nt is served but in no pair."""
        status, body = self.get("/api/pair?doc=nt")
        self.assertEqual((status, body["reason"]), (404, "no_pair"))
        self.assertTrue(body["error"])

    def test_no_doc_means_the_first_document(self):
        """Without doc the first document, ms, is asked about."""
        status, body = self.get("/api/pair")
        self.assertEqual((status, body["pair"]["doc"], body["pair"]["role"]), (200, "en", "source"))

    def test_an_unknown_doc_is_404_unknown_doc(self):
        """A key no document has is refused before the pair is looked for."""
        status, body = self.get("/api/pair?doc=zz")
        self.assertEqual((status, body["reason"]), (404, "unknown_doc"))

    def test_bad_offset_and_bad_limit(self):
        """offset is a whole number from 0, limit one from 1 to 200; the limits themselves are answered."""
        for query, reason in (
            ("offset=-1", "bad_offset"),
            ("offset=x", "bad_offset"),
            ("offset=1.5", "bad_offset"),
            ("limit=0", "bad_limit"),
            ("limit=201", "bad_limit"),
            ("limit=x", "bad_limit"),
        ):
            with self.subTest(query=query):
                status, body = self.get("/api/pair?doc=ms&" + query)
                self.assertEqual((status, body["reason"]), (400, reason))
        for query in ("offset=0&limit=1", "offset=7&limit=200", "offset=&limit="):
            with self.subTest(query=query):
                self.assertEqual(self.get("/api/pair?doc=ms&" + query)[0], 200)
