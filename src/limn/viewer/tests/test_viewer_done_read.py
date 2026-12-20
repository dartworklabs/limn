"""Reading the done pins as result rows (docs/handbook/viewer.md §보관함).

[결과로 읽기] in the done section's head turns its archive rows into result rows: for every done pin, what was asked
(whole), what the agent said, the reference and the changed lines, all at once and read only. DoneReadFlows drives it in
the real viewer against the in-process server as a person (Alice); DoneReadLayout measures the rows against the design
system on the four device classes.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_done_read.py
"""

import json

from limn.pins.lifecycle import input as lifecycle_input
from limn.pins.lifecycle.rules import CloseRequest
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, edit_stored, ps
from helpers_access import ALICE, actor
from helpers_authority import post_authority
from helpers_browser import MEASURE, BrowserBase, fonts_ready, settle

A = actor(ALICE)
TOL = 0.5  # how far two edges or centres the design system lines up may differ, in CSS px
SEEN = "try{localStorage.setItem('pinPrefs',%s);}catch(e){}" % json.dumps(
    json.dumps({"coach": {"touch": 1, "mouse": 1, "sel": 1, "side": 1}})
)
# The device classes a screen change is shown on (docs/handbook/workflow.md §화면 변경은 PoC를 먼저 보인다).
DEVICES = {
    "desktop": {"viewport": {"width": 1440, "height": 900}},
    "desktop-mid": {"viewport": {"width": 1024, "height": 768}},
    "tablet": {"viewport": {"width": 768, "height": 1024}, "is_mobile": True, "has_touch": True},
    "fold": {"viewport": {"width": 673, "height": 841}, "is_mobile": True, "has_touch": True},
    "phone": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
}


class DoneReadBase(BrowserBase):
    """Five of Alice's pins an agent closed and Alice confirmed: two with a reply (one with a reference, one asked on two
    lines), one with changed lines only, one with a reply only and one with nothing said; and one pin still awaiting
    review."""

    def setUp(self):
        """The five done pins and the one awaiting review, and the viewer's identity Alice in the people directory."""
        super().setUp()
        ps.APP.people_directory.record(A)
        made = []
        for lo, note in ((4, "alpha"), (11, "beta first line\nbeta second line"), (18, "gamma"), (25, "delta")):
            made.append(add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": note}, A).record["id"])
        made.append(add_pin({"file": str(self.main), "lo": 30, "hi": 30, "page": 1, "note": "epsilon"}, A).record["id"])
        self.p1, self.p2, self.p3, self.p4, self.bare = made
        self.close(self.p1, reply="alpha fixed", ref="PR #9")
        self.close(self.p2, reply="beta fixed")
        self.close(self.p3, changes=(lifecycle_input.CloseChange(str(self.main.resolve()), 18, 19).record(),))
        self.close(self.p4, reply="delta fixed")
        self.close(self.bare)
        store = ps.APP.pin_lifecycle.context().store
        for pid in made:
            ps.APP.pin_lifecycle.confirm_pin(pid, post_authority(store, A, "confirm", pid))
        self.waiting = add_pin({"file": str(self.main), "lo": 33, "hi": 33, "page": 1, "note": "zeta"}, A).record["id"]
        self.close(self.waiting, reply="zeta fixed")

    def close(self, pid, **request):
        """Close pin pid as the agent would (it then awaits review), with request's reply, ref and changes."""
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.close_pin(
            pid, post_authority(store, dict(LOCAL_ACTOR), "close", pid), CloseRequest(**request)
        )

    def confirm(self, pid):
        """Confirm pin pid as Alice: it moves to the done section."""
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.confirm_pin(pid, post_authority(store, A, "confirm", pid))

    def add_done(self, lo, note, **request):
        """One more of Alice's pins at line lo, closed with request and confirmed; returns its id."""
        pid = add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": note}, A).record["id"]
        self.close(pid, **request)
        self.confirm(pid)
        return pid

    def done_page(self, open_done=True, **device):
        """The viewer as Alice with the pin panel open, and the done section expanded unless open_done is false."""
        page = self.open(0, init=SEEN, **(device or DEVICES["desktop"]))
        page.evaluate("open => {setSide(true); SECTION_OPEN.done = open; drawPins();}", open_done)
        if open_done and page.is_visible("#sheet-tabs"):
            page.click("#sheet-tabs [data-sec=done]")
        settle(page)
        return page

    def read(self, page):
        """Press [결과로 읽기] and wait for the result rows."""
        page.click("#done-read")
        page.wait_for_selector("#done-list .rv-row")
        settle(page)

    def rows(self, page):
        """The done section's result rows as drawn: id, text (each brought into view, so its text is laid out) and
        whether it has a box."""
        return page.evaluate(
            """() => [...document.querySelectorAll('#done-list .rv-row')].map(r => {r.scrollIntoView({block: 'nearest'});
              return {id: +r.dataset.id, text: r.innerText, box: !!r.querySelector('input')};})"""
        )


class DoneReadFlows(DoneReadBase):
    """Reading, the head button's states, collapsing, Esc, a redraw and the ways to a pin, in the real viewer."""

    def test_rows_show_every_result_and_the_whole_request_without_a_box(self):
        """Every done pin is a row, in the archive's order: its whole request (both lines), the agent's explanation, its
        reference and changed lines, or '설명 없이 닫힘'; no row has a box. The head's toggle keeps its name, pressed."""
        page = self.done_page()
        archive = page.evaluate("[...document.querySelectorAll('#done-list .arc-row')].map(r => +r.dataset.id)")
        self.assertEqual(page.get_attribute("#done-read", "aria-pressed"), "false")
        self.read(page)
        rows = self.rows(page)
        self.assertEqual([r["id"] for r in rows], archive)
        by = {r["id"]: r["text"] for r in rows}
        self.assertIn("alpha fixed", by[self.p1])
        self.assertIn("PR #9", by[self.p1])
        self.assertIn("beta first line\nbeta second line", by[self.p2])
        self.assertIn("바뀐 줄 L18-L19", by[self.p3])
        self.assertIn("설명 없음", by[self.p3])
        self.assertIn("설명 없이 닫힘", by[self.bare])
        self.assertNotIn("카드에서 확인", by[self.bare])
        self.assertFalse(any(r["box"] for r in rows))
        self.assertEqual(page.evaluate("document.querySelectorAll('#done-list .arc-row').length"), 0)
        self.assertEqual(page.get_attribute("#done-read", "aria-pressed"), "true")
        self.assertEqual(page.inner_text("#done-read").strip(), "결과로 읽기")
        # the review section is left as it was: cards, its own [골라서 확인] unpressed
        self.assertEqual(page.evaluate("document.querySelectorAll('#review-pins .pin.card').length"), 1)
        self.assertEqual(page.evaluate("REVIEW_PICK"), None)

    def test_reading_opens_a_folded_section_and_folding_it_ends_the_reading(self):
        """[결과로 읽기] on the folded head opens the section, remembered, and reads; folding the section ends the reading,
        so opening it again shows the archive rows."""
        page = self.done_page(open_done=False)
        self.assertTrue(page.is_visible("#done-read"))
        self.read(page)
        self.assertTrue(page.evaluate("SECTION_OPEN.done"))
        self.assertTrue(page.evaluate("JSON.parse(localStorage.getItem('pinPrefs')).sec.done"))
        page.click("#done-toggle")
        settle(page)
        self.assertFalse(page.evaluate("DONE_READ"))
        self.assertEqual(page.get_attribute("#done-read", "aria-pressed"), "false")
        page.click("#done-toggle")
        settle(page)
        self.assertGreater(page.evaluate("document.querySelectorAll('#done-list .arc-row').length"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('#done-list .rv-row').length"), 0)

    def test_pressing_it_again_brings_back_the_archive_rows(self):
        """[결과로 읽기] pressed again ends the reading: archive rows again, the button unpressed and keeping the focus."""
        page = self.done_page()
        self.read(page)
        page.click("#done-read")
        settle(page)
        self.assertEqual(page.evaluate("document.querySelectorAll('#done-list .rv-row').length"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('#done-list .arc-row').length"), 5)
        self.assertEqual(page.evaluate("document.activeElement.id"), "done-read")

    def test_the_head_button_is_there_only_while_the_section_lists_a_pin(self):
        """With no done pin the section is hidden and so is [결과로 읽기]; a reading whose last pin leaves the list ends."""
        page = self.done_page()
        self.read(page)
        for pid in (self.p1, self.p2, self.p3, self.p4, self.bare):
            ps.APP.pin_trash.drop_pin(pid, post_authority(ps.APP.pin_trash.context().store, A, "drop", pid))
        page.evaluate("loadPins()")
        page.wait_for_selector("#sec-done", state="hidden")
        settle(page)
        self.assertFalse(page.is_visible("#done-read"))
        self.assertFalse(page.evaluate("DONE_READ"))

    def test_esc_inside_the_section_ends_the_reading_and_gives_the_focus_to_the_button(self):
        """Esc pressed on a row's control ends the reading, archive rows again, and the focus goes to [결과로 읽기]."""
        page = self.done_page()
        self.read(page)
        page.keyboard.press("Shift")
        page.focus('#done-list .rv-row[data-id="%d"] .rv-chg' % self.p1)
        page.keyboard.press("Escape")
        settle(page)
        self.assertFalse(page.evaluate("DONE_READ"))
        self.assertEqual(page.evaluate("document.activeElement.id"), "done-read")

    def test_a_redraw_keeps_the_focus_on_the_same_row(self):
        """The 5-second sync redraws the rows; the focus on a row's [변경 보기] comes back to the same row's."""
        page = self.done_page()
        self.read(page)
        page.keyboard.press("Shift")
        page.focus('#done-list .rv-row[data-id="%d"] .rv-chg' % self.p2)
        page.evaluate("loadPins().then(() => drawPins())")
        settle(page)
        self.assertEqual(
            page.evaluate(
                "[+document.activeElement.closest('.rv-row').dataset.id, document.activeElement.dataset.act]"
            ),
            [self.p2, "change"],
        )

    def test_a_review_pick_that_ends_leaves_the_focus_in_the_done_rows(self):
        """With the review section picking and the done section reading, a sync that ends the pick (one review pin left)
        leaves the focus on the done row's control it was on: each section finds and gives back only its own focus."""
        other = add_pin({"file": str(self.main), "lo": 36, "hi": 36, "page": 1, "note": "eta"}, A).record["id"]
        self.close(other, reply="eta fixed")
        page = self.done_page()
        page.click("#review-pick")
        page.wait_for_selector("#review-pins .rv-row")
        self.read(page)
        page.keyboard.press("Shift")
        page.focus('#done-list .rv-row[data-id="%d"] .rv-chg' % self.p2)
        self.confirm(other)
        page.evaluate("loadPins()")
        page.wait_for_function("() => REVIEW_PICK === null")
        settle(page)
        self.assertEqual(
            page.evaluate(
                "[+document.activeElement.closest('.rv-row').dataset.id, document.activeElement.dataset.act]"
            ),
            [self.p2, "change"],
        )

    def test_starting_to_read_parks_an_open_reply_as_a_draft(self):
        """A reply being written on a done pin is parked when the reading starts - a result row has no place for it - so
        one Esc on a row ends the reading, and the pin's [답글] brings the text back."""
        page = self.done_page()
        page.click('#done-list .arc-row[data-id="%d"] [data-act=reply-open]' % self.p1)
        page.fill("#done-list .r-text", "draft words")
        self.read(page)
        self.assertEqual(page.evaluate("document.querySelectorAll('#list .r-text').length"), 0)
        page.keyboard.press("Shift")
        page.focus('#done-list .rv-row[data-id="%d"] .rv-chg' % self.p1)
        page.keyboard.press("Escape")
        settle(page)
        self.assertFalse(page.evaluate("DONE_READ"))
        page.click('#done-list .arc-row[data-id="%d"] [data-act=reply-open]' % self.p1)
        self.assertEqual(page.input_value("#done-list .r-text"), "draft words")

    def test_a_reply_box_opened_while_reading_ends_the_reading_and_keeps_its_text(self):
        """A reply box that opens on a done pin while the section reads (an undone reply comes back into its box) ends the
        reading, so the archive row shows the box, and the draft it opens with is not lost."""
        page = self.done_page()
        page.click('#done-list .arc-row[data-id="%d"] [data-act=reply-open]' % self.p1)
        page.fill("#done-list .r-text", "kept words")
        self.read(page)
        page.evaluate("id => openReply(id)", self.p1)
        settle(page)
        self.assertFalse(page.evaluate("DONE_READ"))
        self.assertEqual(page.input_value('#done-list .arc-row[data-id="%d"] .r-text' % self.p1), "kept words")

    def test_a_reading_a_reply_ends_gives_the_focus_to_the_button(self):
        """A sync that ends the reading because a pin with an open reply box joined the section (confirmed elsewhere) gives
        the focus on a result row to [결과로 읽기] instead of dropping it to the page."""
        page = self.done_page()
        page.evaluate("id => openReply(id)", self.waiting)
        self.read(page)
        page.keyboard.press("Shift")
        page.focus('#done-list .rv-row[data-id="%d"] .rv-chg' % self.p2)
        self.confirm(self.waiting)
        page.evaluate("loadPins()")
        page.wait_for_function("() => !DONE_READ")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "done-read")

    def test_a_reference_alone_shows_on_its_row(self):
        """A pin closed with a reference and nothing else shows the reference, as its archive row does, and '설명 없음'."""
        pid = self.add_done(36, "eta", ref="PR #12")
        page = self.done_page()
        self.read(page)
        text = {r["id"]: r["text"] for r in self.rows(page)}[pid]
        self.assertIn("PR #12", text)
        self.assertIn("설명 없음", text)
        self.assertNotIn("설명 없이 닫힘", text)

    def test_the_request_keeps_its_indents_and_wraps_a_long_word_on_a_phone(self):
        """The whole request keeps its line breaks and indents as written, and a long word with no break wraps inside the
        row on a 390px phone instead of running past the panel."""
        pid = self.add_done(36, "eta first\n    indented second\n" + "x" * 160, reply="eta fixed")
        page = self.done_page(**DEVICES["phone"])
        self.read(page)
        page.evaluate(
            "id => document.querySelector('#done-list .rv-row[data-id=\"' + id + '\"]').scrollIntoView()", pid
        )
        got = page.evaluate(
            """id => {const r = document.querySelector('#done-list .rv-row[data-id="' + id + '"]'), a = r.querySelector('.rv-ask'),
              l = document.querySelector('#list');
              return {text: a.innerText, row: r.scrollWidth <= r.clientWidth, list: l.scrollWidth <= l.clientWidth,
                inside: a.getBoundingClientRect().right <= r.getBoundingClientRect().right + 0.5};}""",
            pid,
        )
        self.assertIn("eta first\n    indented second\n", got["text"])
        self.assertTrue(got["row"] and got["list"] and got["inside"], got)

    def test_a_redraw_keeps_the_row_being_read_where_it_stands(self):
        """A sync that makes a row above the view taller (its pin's explanation now five lines) leaves the rows in view
        where they stood on screen (listKeep: the first row in view keeps its place)."""
        for lo in range(5, 37, 4):
            self.add_done(lo, "more %d" % lo, reply="fixed %d" % lo)
        page = self.done_page()
        self.read(page)
        ids = page.evaluate("[...document.querySelectorAll('#done-list .rv-row')].map(r => +r.dataset.id)")
        read = ids[8]
        y = "id => document.querySelector('#done-list .rv-row[data-id=\"' + id + '\"]').getBoundingClientRect().top"
        page.evaluate(
            "id => document.querySelector('#done-list .rv-row[data-id=\"' + id + '\"]').scrollIntoView({block: 'center'})",
            read,
        )
        settle(page)
        above = page.evaluate(
            """() => {const top = document.querySelector('#list').getBoundingClientRect().top;
              return +[...document.querySelectorAll('#done-list .rv-row')].filter(r => r.getBoundingClientRect().bottom < top)
                .pop().dataset.id;}"""
        )
        before = page.evaluate(y, read)
        edit_stored(
            lambda rows: [
                r.update(close_reply="\n".join("line %d" % i for i in range(5))) for r in rows if r["id"] == above
            ]
        )
        page.evaluate("loadPins()")
        page.wait_for_function(
            "id => (document.querySelector('#done-list .rv-row[data-id=\"' + id + '\"] .rv-ans') || {}).innerText.includes('line 4')",
            arg=above,
        )
        settle(page)
        self.assertAlmostEqual(page.evaluate(y, read), before, delta=1)

    def test_a_pin_reference_reaches_its_row_while_reading(self):
        """A '#N' of a done pin while the section reads goes to that pin's result row and flashes it; by keyboard the focus
        goes to its [변경 보기]."""
        page = self.done_page()
        self.read(page)
        page.evaluate("gotoPinRef(%d, true)" % self.p4)
        settle(page)
        self.assertEqual(
            page.evaluate(
                "[+document.activeElement.closest('.rv-row').dataset.id, document.activeElement.dataset.act]"
            ),
            [self.p4, "change"],
        )

    def test_change_on_a_row_opens_that_pins_change(self):
        """[변경 보기] on a result row opens the change view of that row's pin, as on an archive row."""
        page = self.done_page()
        self.read(page)
        page.evaluate(
            "window.__shown = []; const show = showChange; showChange = id => {__shown.push(id); show(id);}; 0"
        )
        page.click('#done-list .rv-row[data-id="%d"] .rv-chg' % self.p3)
        self.assertEqual(page.evaluate("__shown"), [self.p3])

    def test_the_button_reads_in_english(self):
        """In the English chrome the toggle is 'Read results' and its description says what it shows."""
        page = self.open(0, init=SEEN, lang="en", **DEVICES["desktop"])
        page.evaluate("setSide(true); SECTION_OPEN.done = true; drawPins()")
        settle(page)
        self.assertEqual(page.inner_text("#done-read").strip(), "Read results")
        self.assertIn("agent's explanation", page.get_attribute("#done-read", "data-tip"))


# The readings DoneReadLayout holds to the design system, from MEASURE's label and hit (window.__m).
GEOMETRY = """() => {
  const R = e => {const b = e.getBoundingClientRect(); return {x: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height,
    cx: b.left + b.width / 2, cy: b.top + b.height / 2};};
  const q = s => document.querySelector(s), hitH = e => {const h = __m.hit(e); return h.t + h.b;};
  const read = q('#done-read');
  const out = {chev: R(q('#done-toggle .ic')), read: R(read), readHit: hitH(read), head: R(q('#sec-done>.sec-head')),
    toggle: R(q('#done-toggle')), list: R(q('#done-list')), scroll: {sw: q('#list').scrollWidth, cw: q('#list').clientWidth}, rows: []};
  for (const row of document.querySelectorAll('#done-list .rv-row')) {
    const c = row.querySelector('.ck.rv-done'), h = row.querySelector('.rv-h'), chg = row.querySelector('.rv-chg');
    row.scrollIntoView({block: 'end'});
    out.rows.push({id: +row.dataset.id, row: R(row), check: R(c), h: R(h), chg: R(chg), lead: R(row.querySelector('.rv-ck')),
      keys: [...row.querySelectorAll('.rv-k')].map(R), ask: R(row.querySelector('.rv-ask')), ans: R(row.querySelector('.rv-ans')),
      ink: __m.label(h, c), chgInk: __m.label(chg, c), chgHit: hitH(chg), sw: row.scrollWidth, cw: row.clientWidth});}
  return out;}"""


class DoneReadLayout(DoneReadBase):
    """The result rows of the done section against the design system (docs/handbook/viewer.md §컴포넌트 규격, §글자 가운데,
    §한 겹 담기) on a desktop, a tablet, an unfolded foldable and a phone, in the bundled font: one check column centred
    under the head's chevron, the rows' text on one line under #N, '요청' and '설명' on one column, [변경 보기] on the
    head's right edge, every control centred on its line's cap height, whole-pixel heights, press areas of 24px (mouse)
    or 44px (touch), and nothing wider than the panel."""

    def test_the_rows_line_up_on_every_device(self):
        """The alignment rules of the spec, measured on the four device classes."""
        for name, device in DEVICES.items():
            with self.subTest(device=name):
                page = self.done_page(**device)
                self.assertEqual(fonts_ready(page), "loaded")
                line = "document.querySelector('#done-read').getBoundingClientRect().top-document.querySelector('#sec-done>.sec-head').getBoundingClientRect().top"
                before = page.evaluate(line)
                self.read(page)
                self.assertEqual(page.evaluate(line), before, name + ": the head's first line moved")
                page.evaluate(MEASURE)
                page.mouse.move(1, 1)
                settle(page)
                touch = bool(device.get("has_touch"))
                need = 44 if touch else 24
                g = page.evaluate(GEOMETRY)
                self.assertEqual(len(g["rows"]), 5)
                self.assertGreaterEqual(g["readHit"], need - TOL, name + ": [결과로 읽기]'s press area")
                sheet = page.is_visible("#sheet-tabs")
                centre = g["head"]["cy"] if sheet else g["toggle"]["cy"]
                self.assertAlmostEqual(g["read"]["cy"], centre, delta=TOL, msg=name + ": on the head's line")
                for row in g["rows"]:
                    where = "%s row #%d" % (name, row["id"])
                    self.assertAlmostEqual(
                        row["check"]["cx"],
                        g["rows"][0]["check"]["cx"] if sheet else g["chev"]["cx"],
                        delta=TOL,
                        msg=where + ": aligned checks",
                    )
                    self.assertEqual((row["check"]["w"], row["check"]["h"]), (16, 16), where + ": the box's place")
                    self.assertAlmostEqual(row["keys"][0]["x"], row["h"]["x"], delta=TOL, msg=where + ": text under #N")
                    self.assertAlmostEqual(row["keys"][1]["x"], row["h"]["x"], delta=TOL, msg=where)
                    self.assertAlmostEqual(row["ask"]["x"], row["ans"]["x"], delta=TOL, msg=where + ": 요청 and 설명")
                    self.assertAlmostEqual(row["chg"]["r"], g["read"]["r"], delta=TOL, msg=where + ": right edge")
                    self.assertAlmostEqual(abs(row["ink"]["cap"]), 0, delta=TOL, msg=where + ": #N's caps on the check")
                    self.assertAlmostEqual(abs(row["chgInk"]["cap"]), 0, delta=TOL, msg=where + ": [변경 보기]")
                    self.assertEqual((row["lead"]["h"], row["chg"]["h"]), (24, 24), where + ": the first line is 24px")
                    self.assertEqual(row["row"]["h"], round(row["row"]["h"]), where + ": the next row on a whole px")
                    self.assertGreaterEqual(row["chgHit"], need - TOL, where + ": [변경 보기]'s press area")
                    self.assertAlmostEqual(row["row"]["x"], g["list"]["x"], delta=TOL, msg=where + ": across the list")
                    self.assertAlmostEqual(row["row"]["r"], g["list"]["r"], delta=TOL, msg=where + ": across the list")
                    self.assertLessEqual(row["sw"], row["cw"], where + ": nothing wider than the row")
                self.assertLessEqual(g["scroll"]["sw"], g["scroll"]["cw"], name + ": nothing wider than the list")
                page.context.close()
