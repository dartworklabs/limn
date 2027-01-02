"""The `boxes` a stored LaTeX line pin carries in GET /api/pins - where its lines print on the build on screen
(docs/adr/0049-pin-marks-follow-the-range.md).

A pin's mark is the area its line range covers, so the marks already on the page are drawn the way a fresh pick and a
snippet draw them. The field is computed on every read and never stored, like `rel`, `est`, `mark` and `state`, and
it is add-only: a client that does not know it reads the answer it always read. The forward pass runs `synctex view`
once per line of text, so these tests stub limn.pins.location.source.synctex_view and watch which lines it is asked
for - a listing that asks for a figure's element pin, a region pin or a document with no line pins at all would cost
one process per line for nothing.

Run: uv run pytest -q src/limn/pins/listing/tests/test_line_boxes.py
"""

import json
import os
import threading
import time
from unittest import mock

from limn.builds import built_source
from limn.pins.listing import service as listing_service
from limn.pins.location import source as pick_source
from limn.runtime.documents import Doc
from limn.security.access import LOCAL_ACTOR

import helpers_figure
from helpers import MINI_PDF, TEX, Base, add_pin, ps, req, split_resp
from helpers_access import ALICE_ACTOR, BOB_ACTOR
from helpers_figure import AUGUST_BOX, BUILD1, JULY_BOX, SCRIPT, b2_map, figure_doc, pin_from_pick, write_build

PAGE_PX = (1500, 1000)  # the page image the build on screen left
PAGE_W, PAGE_H = 720.0, 480.0  # its size in points at the fixture's 150 dpi
# One box per line of the manuscript's table (L12-L16), 16 pt apart - the leading the mark's padding is measured from.
TABLE_BOXES = {line: (1, 60.0, 100.0 + 16.0 * (line - 12), 300.0, 10.0) for line in range(12, 17)}
# The mark the three lines between the table's own \\begin and \\end (L13-L15) merge into: one piece, grown by half the
# 3 pt blank their leading leaves. L12 and L16 are the range's own delimiters and are not asked.
TABLE_MARK = [{"page": 1, "frac": [57.0 / PAGE_W, 113.0 / PAGE_H, 306.0 / PAGE_W, 48.0 / PAGE_H]}]
# A row added inside the tabular after the build read the file: its line is one no build ever read.
INSERTED = "cell deltaunique \\\\\nextra row epsilonrow \\\\"


class ListingBase(Base):
    """The fixture manuscript with a build on screen whose one page is PAGE_PX, and a stub of the forward pass."""

    def setUp(self):
        """The page folder of the build on screen, with one page image to take the page size from."""
        super().setUp()
        self.D = ps.APP.docs[0]
        self.pages = self.D.dir / "pages"
        self.pages.mkdir(parents=True, exist_ok=True)
        (self.pages / "page-1.png").write_bytes(helpers_figure.png_header(*PAGE_PX))
        (self.pages / self.D.pdf_name).write_bytes(b"%PDF-1.4\n%%EOF\n")
        self.calls = []

    def keep_built_source(self, text=TEX):
        """The build on screen kept main.tex as text, the way a LaTeX build publishes its source record."""
        record = built_source.encode({"main.tex": built_source.text_lines(text.encode("utf-8"))})
        (self.pages / built_source.SOURCE_NAME).write_text(record, encoding="utf-8")

    def write(self, text):
        """Replace the manuscript, leaving it newer than the build."""
        self.main.write_text(text, encoding="utf-8")

    def viewed(self, boxes=None):
        """A stub of synctex_view that records (file name, line) in self.calls and answers that line's box, if the
        test gave it one."""
        rows = {} if boxes is None else boxes

        def view(pdf, tex, line):
            """Record the call and answer the line's box."""
            self.calls.append((tex, line))
            row = rows.get(line)
            return [row] if row is not None else []

        return mock.patch.object(pick_source, "synctex_view", view)

    def listed(self, query="?all=1"):
        """GET /api/pins through the handler, by pin id."""
        code, _, body = split_resp(self.talk(req("GET", "/api/pins" + query)))
        self.assertEqual(code, 200, body)
        return {p["id"]: p for p in json.loads(body)}

    def stored(self):
        """The records in pins.jsonl as they are written, by pin id."""
        lines = ps.APP.C.pins_jsonl.read_text(encoding="utf-8").splitlines()
        return {r["id"]: r for r in (json.loads(line) for line in lines if line.strip())}


class BoxesThatTakeTooLong(ListingBase):
    """More boxes to measure than a browser waits for one answer, as after every build of a book with many pins."""

    def token(self):
        """What the light poll says the list is at."""
        code, _, body = split_resp(self.talk(req("GET", "/api/meta?light=1")))
        self.assertEqual(code, 200, body)
        return json.loads(body)["pins_rev"]

    def test_the_list_is_answered_without_them_and_the_poll_tells_when_they_are_there(self):
        """With its time used up the list answers the pin without the key; the token the viewers poll is the one it was
        until the boxes are measured, then another, and the list read for it holds them. The pin file is not touched,
        and a pin asked for on its own has its boxes at once."""
        self.keep_built_source()
        pid = self.add(12, 16)
        measuring, stored = threading.Event(), ps.APP.C.pins_jsonl.read_bytes()
        with self.viewed(TABLE_BOXES), mock.patch.object(listing_service, "MARKS_WAIT_S", -1.0):
            view = pick_source.synctex_view

            def slow(pdf, tex, line):
                """Answer once the test has read the list."""
                measuring.wait(30)
                return view(pdf, tex, line)

            with mock.patch.object(pick_source, "synctex_view", slow):
                before = self.token()
                self.assertNotIn("boxes", self.listed()[pid])
                self.assertEqual(self.token(), before)
                measuring.set()
                end = time.monotonic() + 30
                while self.token() == before and time.monotonic() < end:
                    time.sleep(0.005)
                self.assertNotEqual(self.token(), before)
                self.assertEqual(self.listed()[pid]["boxes"], TABLE_MARK)
                settled = self.token()
                self.listed()
                self.assertEqual(self.token(), settled)
        self.assertEqual(ps.APP.C.pins_jsonl.read_bytes(), stored)

    def test_one_pin_read_on_its_own_is_waited_for(self):
        """GET /api/pins/<id> measures one range, so it has its boxes whatever a list may spend."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES), mock.patch.object(listing_service, "MARKS_WAIT_S", -1.0):
            _, _, body = split_resp(self.talk(req("GET", "/api/pins/%d" % pid)))
        self.assertEqual(json.loads(body)["pin"]["boxes"], TABLE_MARK)


class ListedLineBoxes(ListingBase):
    """A LaTeX line pin on the build on screen: the mark its own lines draw."""

    def test_a_listed_line_pin_carries_the_boxes_of_its_range(self):
        """The pin holds the table's five lines, so its mark is the one block the three between its own \\begin and
        \\end merge into - the same pieces the same lines answer through a pick and through a snippet."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            pin = self.listed()[pid]
        self.assertEqual(pin["boxes"], TABLE_MARK)
        self.assertEqual(sorted(line for _, line in self.calls), [13, 14, 15])

    def test_the_boxes_follow_the_fields_the_answer_always_had(self):
        """boxes is add-only: every field of the answer before it is there, in its order, and boxes comes after them."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed():
            plain = self.listed()[pid]
        with self.viewed(TABLE_BOXES):
            marked = self.listed()[pid]
        self.assertNotIn("boxes", plain)
        self.assertEqual([k for k in marked if k != "boxes"], list(plain))

    def test_boxes_are_not_written_to_the_record(self):
        """The field is computed on every read: a listing that answers it leaves pins.jsonl as it was, and a client
        that sends `boxes` with a new pin has it discarded like any field the store does not keep."""
        self.keep_built_source()
        pid = add_pin(
            {"file": str(self.main), "lo": 12, "hi": 16, "page": 1, "note": "n", "boxes": [{"page": 1, "frac": []}]},
            dict(LOCAL_ACTOR),
        ).core.pid
        before = ps.APP.C.pins_jsonl.read_bytes()
        with self.viewed(TABLE_BOXES):
            self.assertEqual(self.listed()[pid]["boxes"], TABLE_MARK)
        self.assertNotIn("boxes", self.stored()[pid])
        self.assertEqual(ps.APP.C.pins_jsonl.read_bytes(), before)

    def test_one_pin_read_on_its_own_carries_the_same_boxes(self):
        """GET /api/pins/<id> renders one pin through the same list, so the mark does not depend on the route."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            code, _, body = split_resp(self.talk(req("GET", "/api/pins/%d" % pid)))
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["pin"]["boxes"], TABLE_MARK)

    def test_no_boxes_when_the_range_no_longer_stands(self):
        """One row added inside the tabular after the build: the pin's lines now hold a line no build ever read, so
        half the range's boxes are not passed off as the range's - the key is absent and nothing is asked for."""
        self.keep_built_source()
        self.write(TEX.replace("cell deltaunique \\\\", INSERTED, 1))
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            pin = self.listed()[pid]
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_a_build_that_kept_no_source_record_answers_no_boxes(self):
        """A build of an older Limn published no record of the lines it read, so the listing cannot tell whether the
        pin's range still stands on them. A pick there falls back to the build's numbers as they are; a stored pin
        does not - such a build is replaced by the next rebuild (spec D7)."""
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            pin = self.listed()[pid]
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_a_document_with_no_page_answers_no_boxes_and_asks_nothing(self):
        """A build that left no page image: there is no page size to measure a mark against, so the answer is the one
        the listing gave before marks followed the range."""
        self.keep_built_source()
        (self.pages / "page-1.png").unlink()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            pin = self.listed()[pid]
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_the_forward_pass_is_silent_for_the_range(self):
        """A build whose .synctex.gz holds nothing for those lines: the key is absent, never an empty list."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed():
            pin = self.listed()[pid]
        self.assertNotIn("boxes", pin)


class CachedAcrossRequests(ListingBase):
    """The run keeps the answers it has computed: the viewer polls GET /api/pins, and a listing that ran the forward
    pass again for every poll would hold up every other GET in the process."""

    def test_the_second_request_for_the_same_build_and_range_runs_synctex_once(self):
        """Two listings of the same pin on the same build: the three lines are asked for once, not six times."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            first = self.listed()[pid]
            second = self.listed()[pid]
        self.assertEqual(second["boxes"], TABLE_MARK)
        self.assertEqual(second["boxes"], first["boxes"])
        self.assertEqual(sorted(line for _, line in self.calls), [13, 14, 15])

    def test_a_new_build_identity_misses_the_cache(self):
        """A rebuild publishes new pages and a new PDF, so the answer of the build before it says nothing about where
        the lines print now: the range is asked for again."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            self.listed()
            self.calls.clear()
            after = self.D.dir / "pages-20260926110000"
            after.mkdir(parents=True)
            for name in ("page-1.png", self.D.pdf_name, built_source.SOURCE_NAME):
                (after / name).write_bytes((self.pages / name).read_bytes())
            (self.D.dir / "pages.cur").write_text(after.name, encoding="utf-8")
            pin = self.listed()[pid]
        self.assertEqual(pin["boxes"], TABLE_MARK)
        self.assertEqual(sorted(line for _, line in self.calls), [13, 14, 15])

    def test_an_edited_manuscript_misses_the_cache(self):
        """The answer depends on the file's text as well as the build's: a file written again is a new question, and
        a range that no longer stands whole in it loses its mark instead of keeping the one it had."""
        self.keep_built_source()
        pid = self.add(12, 16)
        with self.viewed(TABLE_BOXES):
            self.assertEqual(self.listed()[pid]["boxes"], TABLE_MARK)
            self.write(TEX.replace("cell deltaunique \\\\", INSERTED, 1))
            pin = self.listed()[pid]
        self.assertNotIn("boxes", pin)


class OtherPinsOnTheList(ListingBase):
    """What the pins that are not LaTeX line pins keep: a figure document's element pin, a region pin on a view-only
    PDF, and a listing with none of a manuscript's lines on it."""

    def setUp(self):
        """A LaTeX document ms, a figure document fig with BUILD1 on screen, and a view-only PDF rv with a page."""
        super().setUp()
        self.fig = figure_doc(self.src, ps.APP.C.paths)
        (self.src / "review.pdf").write_bytes(MINI_PDF)
        self.rv = Doc("rv", "리뷰어", "pdf", self.src, self.src / "review.pdf", paths=ps.APP.C.paths)
        self.ms = Doc("ms", "본문", "tex", self.src, self.main, paths=ps.APP.C.paths)
        ps.APP.set_docs([self.ms, self.fig, self.rv])
        self.addCleanup(ps.APP.set_docs, None)
        write_build(self.fig, BUILD1, b2_map())
        write_build(self.rv, BUILD1, None)

    def test_a_figure_pin_keeps_its_element_marks_and_gains_no_boxes(self):
        """A figure's mark comes from its element map, not from SyncTeX: the element pin still carries mark, mark_page
        and el_sync, and no line of its drawing script is asked for."""
        july = pin_from_pick(self.fig, JULY_BOX, ALICE_ACTOR, "글자를 키워 줘")
        with self.viewed({line: (1, 60.0, 100.0, 300.0, 10.0) for line in range(1, 141)}):
            pin = self.listed()[july]
        self.assertEqual([k for k in ("mark", "mark_page", "el_sync") if k in pin], ["mark", "mark_page", "el_sync"])
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_a_figure_line_pin_without_an_element_gains_nothing_either(self):
        """A pin on the lines of the drawing script: those lines are Python, not a manuscript a LaTeX build printed."""
        plain = add_pin(
            {"doc": "fig", "file": SCRIPT, "lo": 20, "hi": 22, "note": "선 굵기"}, dict(LOCAL_ACTOR)
        ).core.pid
        with self.viewed({line: (1, 60.0, 100.0, 300.0, 10.0) for line in range(1, 141)}):
            pin = self.listed()[plain]
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_a_region_pin_gets_neither_an_element_mark_nor_boxes(self):
        """A region of a view-only PDF is the whole location: it has no line range to draw and no element to follow."""
        region = add_pin(
            {"doc": "rv", "page": 1, "frac": [0.1, 0.2, 0.3, 0.4], "pdf_build": BUILD1, "note": "여기"},
            dict(BOB_ACTOR),
        ).core.pid
        with self.viewed(TABLE_BOXES):
            pin = self.listed()[region]
        self.assertEqual([k for k in ("boxes", "mark", "mark_page", "el_sync") if k in pin], [])
        self.assertEqual(self.calls, [])

    def test_a_listing_without_a_latex_line_pin_runs_synctex_zero_times(self):
        """An element pin, a figure script's lines and a region make the whole list: the forward pass is a process per
        line, and GET /api/pins answers every open pin of every document at once."""
        pin_from_pick(self.fig, JULY_BOX, ALICE_ACTOR, "글자를 키워 줘")
        pin_from_pick(self.fig, AUGUST_BOX, BOB_ACTOR, "색을 바꿔 줘")
        add_pin({"doc": "fig", "file": SCRIPT, "lo": 20, "hi": 22, "note": "선 굵기"}, dict(LOCAL_ACTOR))
        add_pin({"doc": "rv", "page": 1, "frac": [0, 0, 1, 1], "pdf_build": BUILD1, "note": "여기"}, dict(BOB_ACTOR))
        with self.viewed(TABLE_BOXES):
            listed = self.listed()
        self.assertEqual(len(listed), 4)
        self.assertEqual([p["id"] for p in listed.values() if "boxes" in p], [])
        self.assertEqual(self.calls, [])


# Boxes for the lines a build read: the first paragraph (L4-L5) and the body paragraph (L8-L9) of the fixture.
BODY_BOXES = {line: (1, 60.0, 100.0 + 16.0 * line, 300.0, 10.0) for line in (4, 5, 8, 9)}


class StoredLinesThatNoLongerHoldThePin(ListingBase):
    """A stored pin's mark is measured only while its anchor stands on its stored lines (#547). Line matching follows
    open pins alone and a lost anchor keeps its old numbers, so after an edit a closed or lost pin's lo..hi names the
    text that moved into its place - text the build also read, so the range stands whole there and would be measured
    as the pin's. The listing checks the anchor first and asks nothing for such a pin."""

    def shift(self, lines, edit=None):
        """Insert lines before L4 (and apply edit to the result), then let the run's upkeep re-match the open pins, as
        it does after any manuscript edit (the build stays the one that read the fixture)."""
        text = TEX.splitlines()
        text[3:3] = lines
        if edit is not None:
            text = edit(text)
        self.main.write_text("\n".join(text) + "\n", encoding="utf-8")
        os.utime(self.main, (time.time() + 5, time.time() + 5))
        ps.APP.assembly.pins.startup.maintain()

    def close(self, pid):
        """Close pin pid as the local agent does: it awaits review."""
        code, _, body = split_resp(self.talk(req("POST", "/api/pins/%d/close" % pid)))
        self.assertEqual(code, 200, body)

    def test_a_closed_pin_loses_its_mark_when_its_text_moves_away(self):
        """Three lines added above the body paragraph after one of two pins on it was closed: the open pin follows to
        L11-L12 and keeps the mark of its own text, while the closed pin's stored L8-L9 now hold the first paragraph's
        second line and a blank - read by the build as L5-L6 - so it gets no mark, and L5 is never asked about."""
        self.keep_built_source()
        open_pid, closed_pid = self.add(8, 9), self.add(8, 9)
        self.close(closed_pid)
        self.shift(["inserted 1", "inserted 2", "inserted 3"])
        with self.viewed(BODY_BOXES):
            listed = self.listed()
        self.assertEqual((listed[open_pid]["lo"], listed[open_pid]["sync"]), (11, "moved +3"))
        self.assertIn("boxes", listed[open_pid])
        self.assertEqual((listed[closed_pid]["state"], listed[closed_pid]["lo"]), ("review", 8))
        self.assertNotIn("boxes", listed[closed_pid])
        self.assertEqual(sorted({line for _, line in self.calls}), [8, 9])

    def test_a_lost_open_pin_loses_its_mark(self):
        """Lines added above and both of the pin's own lines rewritten: line matching finds neither its head nor its
        tail, marks the pin lost and keeps L8-L9, which now hold the first paragraph's text. No mark is measured for
        those numbers."""
        self.keep_built_source()
        pid = self.add(8, 9)
        new = {
            "Body line seven betaunique.": "A sentence nobody pinned.",
            "Body line eight gammaunique.": "Another sentence nobody pinned.",
        }

        def rewrite(text):
            """Replace the body paragraph's two lines with new words."""
            return [new.get(line, line) for line in text]

        self.shift(["inserted 1", "inserted 2", "inserted 3"], rewrite)
        with self.viewed(BODY_BOXES):
            pin = self.listed()[pid]
        self.assertEqual((pin["lo"], pin["hi"], pin["sync"], pin["stale"]), (8, 9, "lost", True))
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_a_file_that_cannot_be_read_gives_no_mark(self):
        """A manuscript that is no text any more (its bytes are UTF-16's, which TeX does not read either): the one read
        the mark and its anchor check share fails, so there is no mark and no line asked about."""
        self.keep_built_source()
        pid = self.add(8, 9)
        self.main.write_bytes(TEX.encode("utf-16"))
        with self.viewed(BODY_BOXES):
            pin = self.listed()[pid]
        self.assertNotIn("boxes", pin)
        self.assertEqual(self.calls, [])

    def test_a_few_stray_bytes_below_the_pin_leave_its_mark(self):
        """A manuscript with two bytes that are no UTF-8 on a line added at its end: TeX builds it, its lines are read,
        and the pin's own text still stands on them, so the mark stays."""
        self.keep_built_source()
        pid = self.add(8, 9)
        self.main.write_bytes(TEX.encode("utf-8") + b"\xff\xfe broken\n")
        with self.viewed(BODY_BOXES):
            pin = self.listed()[pid]
        self.assertIn("boxes", pin)
        self.assertEqual(sorted({line for _, line in self.calls}), [8, 9])
