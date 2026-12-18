"""The `pair` a line pin of a linked translation pair carries in GET /api/pins and GET /api/pins/{id} (spec §5): where
its lines stand in the other document, computed at read time and never stored, and only while the pin's anchor stands
on its stored lines - the condition `boxes` follows, whatever the pin's state.

Run: uv run pytest -q src/limn/pins/listing/tests/test_pair_field.py
"""

import json
import os
from unittest import mock

from limn.runtime.documents import Doc, PairDecl
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, ps, req, set_config, split_resp

HEAD = "\\documentclass{article}\n\\begin{document}\n"
TAIL = "\\end{document}\n"
# Lines 3, 5 and 7 are the three paragraphs; 3 and 7 share their formula and citation with the other side, 5 shares
# nothing, so it pairs only by its place between them (a group).
KR = HEAD + "Gamma $x=1$ \\cite{k1} ref 42.\n\n가나다 라마바 사아자.\n\nEpsilon $w=5$ \\cite{k3}.\n" + TAIL
EN = HEAD + "Gamma words $x=1$ \\cite{k1} 42.\n\nPlain words here.\n\nEpsilon too $w=5$ \\cite{k3}.\n" + TAIL
PAIR_KEYS = {"doc", "ranges", "level", "how", "more", "after", "before"}


class PairFieldTest(Base):
    """A run serving ms (kr/main.tex) and en (en/main.tex), declared as the linked pair ms=en."""

    def setUp(self):
        """The two documents and the pair; no pairs.json, so the pair is linked."""
        super().setUp()
        self.kr = self.write("kr/main.tex", KR)
        self.en = self.write("en/main.tex", EN)
        paths = ps.APP.C.paths
        ps.APP.set_docs(
            [
                Doc("ms", "본문", "tex", self.kr.parent, self.kr, paths=paths),
                Doc("en", "English", "tex", self.en.parent, self.en, paths=paths),
            ]
        )
        self.addCleanup(ps.APP.set_docs, None)
        set_config(pairs=(PairDecl("ms", "en"),))

    def write(self, rel, text):
        """Write text to the manuscript file rel, making its folder; the path."""
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def pin(self, lo, hi=None, doc="ms", file=None, **extra):
        """Pin lines lo..hi (hi defaults to lo) of doc's file as the local agent; the new pin's id."""
        body = {"doc": doc, "file": str(file or self.kr), "lo": lo, "hi": hi or lo, "page": 1, "note": "n", **extra}
        return add_pin(body, dict(LOCAL_ACTOR)).record["id"]

    def get(self, path):
        """The decoded JSON of a GET that must answer 200."""
        status, _, body = split_resp(self.talk(req("GET", path)))
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def listed(self, pid, doc="ms"):
        """Pin pid's record in GET /api/pins?doc=<doc>&all=1."""
        return next(r for r in self.get("/api/pins?doc=%s&all=1" % doc) if r["id"] == pid)

    def edit(self, path, old, new):
        """Replace old by new in path with a reliably newer timestamp."""
        stamp = path.stat().st_mtime + 2
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        os.utime(path, (stamp, stamp))

    def store(self, change):
        """Rewrite pins.jsonl with change applied to each stored record (a dict), under the pin lock."""
        path = ps.APP.C.pins_jsonl
        with ps.APP.RT.pin_lock:
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            path.write_text("".join(json.dumps(change(r), ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    def test_a_line_pin_of_a_linked_pair_carries_pair(self):
        """A pin on one paragraph names the paragraph of the other document, from either side."""
        pid = self.pin(3)
        self.assertEqual(
            self.listed(pid)["pair"],
            {"doc": "en", "ranges": [{"file": "en/main.tex", "lo": 3, "hi": 3}], "level": "block", "how": "tokens"},
        )
        back = self.pin(7, doc="en", file=self.en)
        self.assertEqual(
            self.listed(back, "en")["pair"],
            {"doc": "ms", "ranges": [{"file": "kr/main.tex", "lo": 7, "hi": 7}], "level": "block", "how": "tokens"},
        )

    def test_a_pin_on_only_a_comment_line_inside_a_paragraph_carries_no_pair(self):
        """Spec §3: a comment line is in no block, also one a paragraph keeps whole; a pin on it alone has no pair, and
        a pin over it and a text line of the paragraph has the paragraph's."""
        self.write("kr/main.tex", KR.replace("ref 42.\n", "ref 42.\n% a note\nmore 42.\n", 1))
        self.assertNotIn("pair", self.listed(self.pin(4)))
        self.assertEqual(self.listed(self.pin(4, 5))["pair"]["level"], "block")

    def test_pair_sits_after_boxes_and_before_suggest_state(self):
        """pair comes right after boxes, and suggest_state stays the last field."""
        pid = self.pin(3, suggest={"base": "Gamma $x=1$ \\cite{k1} ref 42.", "text": "Gamma $x=1$ \\cite{k1}."})
        mark = {"boxes": [{"page": 1, "frac": [0.1, 0.1, 0.5, 0.05]}]}
        with mock.patch("limn.pins.listing.projection.line_marks", return_value=mark):
            keys = list(self.listed(pid))
        self.assertEqual(keys[-3:], ["boxes", "pair", "suggest_state"])

    def test_pair_has_no_page_and_no_boxes(self):
        """The pin's pair carries only the line facts of a place."""
        pair = self.listed(self.pin(5))["pair"]
        self.assertLessEqual(set(pair), PAIR_KEYS)

    def test_a_pin_over_three_blocks_answers_the_joined_range_and_the_least_precise_level(self):
        """Three paragraphs - two evidenced, one paired by its place - give one joined range, level group, how
        mixed."""
        self.assertEqual(
            self.listed(self.pin(3, 7))["pair"],
            {"doc": "en", "ranges": [{"file": "en/main.tex", "lo": 3, "hi": 7}], "level": "group", "how": "mixed"},
        )

    def test_no_pair_when_the_anchor_does_not_stand(self):
        """An open pin the maintenance run has not followed yet, a done pin after an edit and a lost pin carry no
        pair: their stored numbers may name other text."""
        open_pin, done_pin, lost_pin = self.pin(3), self.pin(5), self.pin(7)
        self.store(lambda r: dict(r, done=True, done_at="2026-01-01T00:00:00+00:00") if r["id"] == done_pin else r)
        self.edit(self.kr, "Gamma", "% moved\n\nGamma")
        record = self.listed(open_pin)
        self.assertEqual(record["lo"], 3)
        self.assertNotIn("pair", record)
        ps.APP.assembly.pins.startup.maintain()
        self.assertIn("pair", self.listed(open_pin))
        self.assertNotIn("pair", self.listed(done_pin))
        self.edit(self.kr, "Epsilon $w=5$ \\cite{k3}.", "Zeta.")
        ps.APP.assembly.pins.startup.maintain()
        self.assertNotIn("pair", self.listed(lost_pin))

    def test_a_done_pin_whose_anchor_stands_carries_pair(self):
        """A done pin whose text is still on its lines carries pair like an open one."""
        pid = self.pin(3)
        self.store(lambda r: dict(r, done=True, done_at="2026-01-01T00:00:00+00:00"))
        record = self.listed(pid)
        self.assertEqual(record["state"], "done")
        self.assertEqual(record["pair"]["ranges"], [{"file": "en/main.tex", "lo": 3, "hi": 3}])

    def test_no_pair_when_unlinked_unpaired_a_region_pin_or_too_large(self):
        """Switched off, no pair declared, a region pin and a pair too large to align: no pair."""
        pid = self.pin(3)
        with mock.patch("limn.pins.pairing.reading_service.TEXT_MAX", 10):
            self.assertNotIn("pair", self.listed(pid))
        self.edit(self.en, "Epsilon too", "Epsilon also")  # today's files differ from those found too large
        region = {"id": 99, "doc": "ms", "pdf": str(self.kr), "page": 1, "frac": [0.1, 0.1, 0.2, 0.2], "note": "r"}
        with ps.APP.C.pins_jsonl.open("a", encoding="utf-8") as out:
            out.write(json.dumps(region) + "\n")
        self.assertNotIn("pair", self.listed(99))
        self.assertIn("pair", self.listed(pid))
        ps.APP.C.pairs_file.write_text(
            json.dumps({"format": "limn-pairs/1", "links": {"ms=en": {"linked": False}}}) + "\n", encoding="utf-8"
        )
        self.assertNotIn("pair", self.listed(pid))
        ps.APP.C.pairs_file.unlink()
        self.assertIn("pair", self.listed(pid))
        set_config(pairs=())
        self.assertNotIn("pair", self.listed(pid))

    def test_a_pin_on_a_file_past_the_limit_carries_no_pair(self):
        """A file the document reads past its file limit is not among the files the alignment read: its pin carries
        no pair, as a partial read cannot say where it stands."""
        self.write("kr/sec.tex", "Gamma $x=1$ \\cite{k1} ref 42.\n")
        self.edit(self.kr, "Gamma $x=1$ \\cite{k1} ref 42.", "\\input{sec}")
        pid = self.pin(1, file=self.src / "kr" / "sec.tex")
        self.assertIn("pair", self.listed(pid))
        with mock.patch("limn.pins.pairing.reading_service.FILES_MAX", 1):
            self.edit(self.en, "Epsilon too", "Epsilon also")  # today's files differ, so the pair is computed again
            self.assertNotIn("pair", self.listed(pid))

    def test_pair_is_never_stored(self):
        """GETs that answer pair leave pins.jsonl byte for byte as it was."""
        pid = self.pin(3)
        before = ps.APP.C.pins_jsonl.read_bytes()
        self.assertIn("pair", self.listed(pid))
        self.assertIn("pair", self.get("/api/pins/%d" % pid)["pin"])
        self.assertEqual(ps.APP.C.pins_jsonl.read_bytes(), before)
        self.assertNotIn(b'"pair"', before)

    def test_a_pin_get_moves_no_stored_line_number(self):
        """A GET after an edit answers the stored numbers and writes none, though the pair is computed on today's
        files."""
        pid = self.pin(5)
        self.edit(self.kr, "Gamma", "% moved\n\nGamma")
        before = ps.APP.C.pins_jsonl.read_bytes()
        self.assertEqual(self.listed(pid)["lo"], 5)
        self.assertEqual(self.get("/api/pins/%d" % pid)["pin"]["lo"], 5)
        self.assertEqual(ps.APP.C.pins_jsonl.read_bytes(), before)

    def test_get_pin_by_id_carries_the_same_pair(self):
        """GET /api/pins/{id} carries the pair the list carries."""
        pid = self.pin(3, 7)
        self.assertEqual(self.get("/api/pins/%d" % pid)["pin"]["pair"], self.listed(pid)["pair"])
