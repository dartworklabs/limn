"""GET /api/pair (spec §8): a pair's facts as the document entries carry them, and how many bundles of each level its
alignment holds; the document rule and the paging values of the request.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_pair_http.py
"""

import json
import os
import re
import shutil
import subprocess
import unittest

from limn.pins.pairing.model import FileRel, LagRow, LineNo, Place, Span
from limn.pins.pairing.place_answer import lag_row_wire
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
        """The answer is the document entry's pair, the bundle counts by level and the lag list with its paging; a
        GET computes no list, so before the maintenance run has it is pending."""
        status, body = self.get("/api/pair?doc=ms")
        self.assertEqual(status, 200, body)
        self.assertEqual(
            list(body), ["pair", "blocks", "lag_state", "lag_n", "lag_error", "lag", "offset", "next_offset"]
        )
        self.assertEqual(body["blocks"], {"block": 2, "group": 1, "section": 0})
        self.assertEqual(
            {k: body[k] for k in ("lag_state", "lag_n", "lag_error", "lag", "offset", "next_offset")},
            {"lag_state": "pending", "lag_n": None, "lag_error": None, "lag": [], "offset": 0, "next_offset": None},
        )
        pair = body["pair"]
        self.assertRegex(pair.pop("pair_rev"), PAIR_REV)
        self.assertEqual(pair, {"doc": "en", "role": "source", "linked": True, "lag_state": "pending", "lag_n": None})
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

    def test_the_counts_and_the_rev_come_from_one_alignment_while_another_ask_aligns(self):
        """Another ask that aligns the pair again while this answer is made (here: while it counts) does not lend this
        answer its pair_rev: the counts and the rev are of the alignment this answer counted."""
        from unittest import mock

        from limn.pins.pairing import service as pair_service

        service = ps.APP.assembly.pins.commands.pairs
        kr = self.src / "kr" / "main.tex"
        self.get("/api/pair?doc=ms")
        kr.write_text(kr.read_text(encoding="utf-8") + "% one\n", encoding="utf-8")
        real = pair_service.blocks_by_level
        raced = []

        def counted_then_another(alignment):
            """Count, then let another ask align the pair on a newer file, once."""
            counts = real(alignment)
            if not raced:
                raced.append(True)
                kr.write_text(kr.read_text(encoding="utf-8") + "% two\n", encoding="utf-8")
                service.aligned(service.pair_for("ms"))
            return counts

        with mock.patch.object(pair_service, "blocks_by_level", counted_then_another):
            _, body = self.get("/api/pair?doc=ms")
        self.assertEqual(raced, [True])
        latest = next(d for d in self.get("/api/docs")[1]["docs"] if d["key"] == "ms")["pair"]["pair_rev"]
        self.assertNotEqual(body["pair"]["pair_rev"], latest)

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


class PairLagHttpTest(Base):
    """GET /api/pair's lag list (spec §8): ms=en in a real repository, the list computed by the pair service's refresh -
    the maintenance run's step - and read by the GET from memory."""

    def setUp(self):
        """The pair, committed in a new repository at the manuscript root."""
        super().setUp()
        if shutil.which("git") is None:
            self.skipTest("git not available")
        self.kr, self.en = serve_pair(self)
        self.git("init", "-q", "-b", "main")
        self.commit()

    def git(self, *args):
        """Plain git in the manuscript root, with fixed names and dates."""
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_AUTHOR_DATE": "2026-12-11T09:30:12+09:00",
            "GIT_COMMITTER_DATE": "2026-12-11T09:30:12+09:00",
        }
        subprocess.run(["git", *args], cwd=self.src, env=env, check=True, capture_output=True)

    def commit(self, *names):
        """Commit the named files below the root (both main files when none is named)."""
        for name in names or ("kr/main.tex", "en/main.tex"):
            self.git("add", "--", name)
        self.git("commit", "-qm", "edit")

    def edit(self, path, old, new):
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    def refresh(self):
        """What the maintenance run does before the pin lock."""
        ps.APP.assembly.pins.commands.pairs.refresh()

    def get(self, path):
        status, _, body = split_resp(self.talk(req("GET", path)))
        return status, json.loads(body)

    def test_lag_rows_and_paging(self):
        """Rows in the source's reading order; limit pages them and next_offset is the next page's offset, or null."""
        self.edit(self.kr, "ref 42.", "ref 42, once more.")
        self.edit(self.kr, "\\cite{k3}.", "\\cite{k3}, again.")
        self.commit("kr/main.tex")
        self.refresh()
        status, body = self.get("/api/pair?doc=ms")
        self.assertEqual(status, 200, body)
        self.assertEqual((body["lag_state"], body["lag_n"], body["lag_error"]), ("ready", 2, None))
        self.assertEqual([row["source"]["ranges"][0]["lo"] for row in body["lag"]], [3, 7])
        self.assertEqual((body["offset"], body["next_offset"]), (0, None))
        first = body["lag"][0]
        self.assertEqual((first["why"], first["level"]), ("changed", "block"))
        self.assertEqual(first["source"]["head"], "Gamma $x=1$ \\cite{k1} ref 42, once more.")
        self.assertEqual(first["translation"], {"ranges": [{"file": "en/main.tex", "lo": 3, "hi": 3}]})
        self.assertRegex(first["since"]["commit"], "^[0-9a-f]{7,}$")
        self.assertEqual(first["since"]["at"], "2026-12-11T09:30:12+09:00")
        status, page = self.get("/api/pair?doc=ms&limit=1")
        self.assertEqual((len(page["lag"]), page["offset"], page["next_offset"], page["lag_n"]), (1, 0, 1, 2))
        status, page = self.get("/api/pair?doc=ms&offset=1&limit=1")
        self.assertEqual((page["lag"], page["offset"], page["next_offset"]), (body["lag"][1:], 1, None))
        status, page = self.get("/api/pair?doc=ms&offset=5")
        self.assertEqual((page["lag"], page["next_offset"], page["lag_n"]), ([], None, 2))

    def test_lag_n_is_a_number_only_when_ready(self):
        """pending before the maintenance run computed it, ready with a count after, off when the link is off."""
        from helpers_pairs import write_links

        status, body = self.get("/api/pair?doc=ms")
        self.assertEqual((body["lag_state"], body["lag_n"], body["pair"]["lag_n"]), ("pending", None, None))
        self.refresh()
        status, body = self.get("/api/pair?doc=en")
        self.assertEqual((body["lag_state"], body["lag_n"], body["pair"]["lag_n"], body["lag"]), ("ready", 0, 0, []))
        write_links({"ms=en": {"linked": False}})
        status, body = self.get("/api/pair?doc=ms")
        self.assertEqual((body["lag_state"], body["lag_n"], body["pair"]["lag_state"]), ("off", None, "off"))

    def test_since_is_null_for_a_worktree_base(self):
        """Both sides edited and not committed: which came first cannot be told (unsure) and there is no commit."""
        self.edit(self.kr, "ref 42.", "ref 42, once more.")
        self.edit(self.en, "42.\n", "42, once more.\n")
        self.refresh()
        row = self.get("/api/pair?doc=ms")[1]["lag"][0]
        self.assertEqual((row["why"], row["since"]), ("unsure", None))

    def test_an_empty_side_has_empty_ranges_and_after_or_before(self):
        """A source paragraph removed whole: its translation is listed, the source side placed after a line."""
        self.edit(self.kr, "가나다 라마바 사아자.\n\n", "")
        self.commit("kr/main.tex")
        self.refresh()
        row = self.get("/api/pair?doc=ms")[1]["lag"][0]
        self.assertEqual((row["why"], row["level"]), ("source_removed", "group"))
        self.assertEqual(row["source"], {"ranges": [], "after": {"file": "kr/main.tex", "line": 3}})
        self.assertNotIn("head", row["source"])
        self.assertEqual(row["translation"]["ranges"], [{"file": "en/main.tex", "lo": 5, "hi": 5}])


class LagRowWireTest(unittest.TestCase):
    """One lag row as GET /api/pair writes it (limn.pins.pairing.place_answer.lag_row_wire)."""

    def test_a_side_past_eight_ranges_says_more_as_a_pair_place_does(self):
        """A side whose ranges were cut at eight carries more: true right after ranges, as the to of a pair place."""
        spans = tuple(Span(FileRel("kr/p%d.tex" % k), LineNo(1), LineNo(1)) for k in range(1, 9))
        source = Place("section", "limit", spans, more=True)
        translation = Place("section", "limit", (Span(FileRel("en/main.tex"), LineNo(3), LineNo(9)),))
        wire = lag_row_wire(LagRow("changed", "section", source, translation, "Gamma", None))
        self.assertEqual(list(wire["source"])[:2], ["ranges", "more"])
        self.assertIs(wire["source"]["more"], True)
        self.assertNotIn("more", wire["translation"])
