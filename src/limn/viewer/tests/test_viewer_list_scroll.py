"""A long pin list while the PDF area scrolls (docs/handbook/viewer.md §목록 구획, issue #305).

Each page PDF.js draws for the first time adds its embedded fonts to document.fonts, and every font added makes the
browser lay out all the text in the page again. With the pin panel open that was every card in it: 127 cards made the
first wheel scroll through a 91-page figure document 77-84 long tasks (4.4-4.9s), and none with the panel folded. The
cards more than a view's height from the list's view are now left for the browser to skip (content-visibility:auto) at
the height each was drawn at (pins/view-list-scroll.ts lazyCards).

The cost is held by a count, not a duration: the layout objects the browser lays out after a font is added, read from a
Chrome trace (the Layout event's dirtyObjects), against the nodes the cards hold. The test adds fonts as PDF.js does (a
FontFace from bytes, a family no text uses) while it scrolls the PDF area, so it needs no PDF with embedded fonts. The
long tasks are only reported. What skipping must not change is held too: no card in view is skipped (it would be drawn
on whole pixels and clipped), every card stands at its drawn height (on the phone too, whose sheet opens after the first
draw), the view stays where it stands across a redraw that changed a card above it or took the card at its top to
another section or away, and a card changed while out of view shows what it holds now when it comes in. A read the list
makes again may be overtaken by a newer one (the light poll's every five seconds): the tests read it with loadPinsNow, which
answers whether the list shows a snapshot asked for since, and check what the list holds; a late answer from before the
change leaves the list and its view as the newer read drew them.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_list_scroll.py
"""

import json

from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.model import parse_pin
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, edit_pin, ps, record_of
from helpers_access import ALICE, actor
from helpers_authority import post_authority
from helpers_browser import KEPT_AND_REAL, BrowserBase, settle, until
from helpers_trace import SCROLL_ADDING_FONTS, laid_out, traced

DESKTOP = {"viewport": {"width": 1400, "height": 850}}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
NO_COACH = "try{localStorage.setItem('pinPrefs',JSON.stringify({coach:{touch:1,mouse:1,sel:1}}))}catch(e){}"

N_PINS = 300  # "hundreds of pins": more than twice the 127 the issue measured
NOTES = (
    "문단을 줄입니다",
    "이 식의 번호가 본문과 다릅니다. 앞 절의 정의를 따라 다시 매깁니다",
    "그림 3의 축 이름이 표와 다릅니다. 단위도 함께 적어 주세요. 범례는 아래로 내립니다",
    "오타",
)
# The DOM nodes (elements and text) the cards hold: the layout objects a layout of every card walks, near enough.
CARD_NODES = """() => {let n = 0; for (const c of document.querySelectorAll('#list .pin.card')) {
  const w = document.createTreeWalker(c); while (w.nextNode()) n++;} return n;}"""
# The card at the middle of the list's view: its id, its top in that view and whether it is drawn (not skipped). After a jump the browser
# draws the cards it brought into view a frame or two later; till then they stand at their guessed height.
AT_READING_POINT = """() => {const r = listScroller().getBoundingClientRect(), mid = (Math.max(r.top, 0) + Math.min(r.bottom, innerHeight)) / 2;
  const c = [...document.querySelectorAll('#list .pin.card')].find(c => c.getBoundingClientRect().bottom > mid);
  return [c.dataset.id, c.getBoundingClientRect().top - r.top, c.firstElementChild.checkVisibility({contentVisibilityAuto: true})];}"""
# Where the card of pin id stands in the list's view: its top less the scroller's (a chip the poll brings to the tool bar
# moves the whole panel, not the list in it).
IN_VIEW_TOP = """id => document.querySelector('#list .pin[data-id="' + id + '"]').getBoundingClientRect().top
  - listScroller().getBoundingClientRect().top"""
# The id of the first card whose bottom is below the top of the list's view.
TOP_CARD = """() => {const t = listScroller().getBoundingClientRect().top;
  return +[...document.querySelectorAll('#list .pin.card')].find(c => c.getBoundingClientRect().bottom > t).dataset.id;}"""
# The list section the card of pin id is drawn in (pins, review-pins, done-list), or null with no card for it.
SECTION_OF = """id => {const c = document.querySelector('#list .pin[data-id="' + id + '"]');
  return c ? c.closest('#pins,#review-pins,#done-list').id : null;}"""
# The note the card of pin id holds (its markup: a skipped card's innerText is empty).
NOTE_OF = """id => document.querySelector('#list .pin[data-id="' + id + '"] .note').textContent"""
# How many cards the browser skips now: their content is not drawn.
SKIPPED = """() => [...document.querySelectorAll('#list .pin.card')]
  .filter(c => !c.firstElementChild.checkVisibility({contentVisibilityAuto: true})).length"""
# The cards in the list's view the browser may skip (content-visibility not visible): none should be. Skipping contains a
# card, which draws its parts on whole pixels and clips what reaches past its edge.
HELD_IN_VIEW = """() => {const r = listScroller().getBoundingClientRect();
  return [...document.querySelectorAll('#list .pin.card')].filter(c => {const b = c.getBoundingClientRect();
    return b.bottom > r.top && b.top < r.bottom && getComputedStyle(c).contentVisibility !== 'visible';}).map(c => c.dataset.id);}"""
# The cards whose height as they stand now is not the one they are drawn at (read with the skipping taken off every card,
# then put back): [id, standing, drawn].
HEIGHTS = """() => {const cs = [...document.querySelectorAll('#list .pin.card')], at = cs.map(c => c.getBoundingClientRect().height);
  cs.forEach(c => { c.style.contentVisibility = 'visible'; }); const drawn = cs.map(c => c.getBoundingClientRect().height);
  cs.forEach(c => { c.style.contentVisibility = ''; });
  return cs.map((c, i) => [c.dataset.id, at[i], drawn[i]]).filter(r => Math.abs(r[1] - r[2]) > 0.01);}"""


# An IntersectionObserver whose reports can be held on their way (__held, a list while they are): what a browser has queued
# for an observer still comes after disconnect(), unless takeRecords() took it.
HELD_REPORTS = """(() => {const Real = IntersectionObserver; window.__held = null;
  window.IntersectionObserver = class extends Real {
    constructor(said, options) {const queue = [];
      super(entries => {queue.push(...entries); const say = () => {if (queue.length) said(queue.splice(0), this);};
        if (window.__held) window.__held.push(say); else say();}, options);
      this.queue = queue;}
    takeRecords() {return [...this.queue.splice(0), ...super.takeRecords()];}};})()"""


class ReportsOnTheirWay(BrowserBase):
    """A list short enough to be laid out as one, whose cards change their height."""

    WHO = ALICE

    def test_a_report_from_before_the_cards_changed_does_not_bring_the_old_heights_back(self):
        """The observer has seen the cards, and the font comes in before it says so: each card out of view then stands at
        the height it has in the new font, not at the one the late report tells."""
        for at in range(30):
            place = {"file": str(self.main), "lo": 3 + at, "hi": 4 + at, "page": 1 + at % 2}
            add_pin({**place, "note": "%s (%d)" % (NOTES[1], at)}, actor(ALICE))
        page = self.open(30, init=HELD_REPORTS)
        until(page, "document.querySelectorAll('#list .pin.card.lazy').length > 10")
        before, _ = page.evaluate(KEPT_AND_REAL)
        page.evaluate("__held = []; lazyAgain()")
        until(page, "__held.length > 0")
        page.evaluate("""() => {const look = new CSSStyleSheet(); look.replaceSync('#list .pin.card *{line-height:40px!important}');
          document.adoptedStyleSheets = [...document.adoptedStyleSheets, look];
          lazyAgain(); const late = __held; __held = null; late.forEach(say => say());}""")
        until(page, "document.querySelectorAll('#list .pin.card.lazy').length > 10")
        settle(page)
        kept, real = page.evaluate(KEPT_AND_REAL)
        self.assertEqual(kept, real)
        self.assertGreater(min(kept), max(before))


class ManyCardsWhileThePdfScrolls(BrowserBase):
    """Three hundred open pins in the open panel of a 1400x850 desktop."""

    WHO = ALICE

    def setUp(self):
        """Three hundred open pins over the demo manuscript's lines, their notes one to three lines long, stored in one
        write. add_pin makes each pin alone in the live list, which is emptied after it (the ids still count up, from
        pins.seq), and then all go in together. Added one after another, each add read, synced and rendered again every
        pin before it (45,150 pins over the 300 writes, about a minute a test) to store the same pins."""
        super().setUp()
        who = actor(ALICE)
        store = ps.APP.pin_editing.context().store
        made = []
        for i in range(N_PINS):
            made.append(
                add_pin(
                    {
                        "file": str(self.main),
                        "lo": 3 + i % 30,
                        "hi": 4 + i % 30,
                        "page": 1 + i % 2,
                        "note": NOTES[i % len(NOTES)] + " (%d)" % i,
                    },
                    who,
                )
            )
            store.transact(lambda pins: (pins.clear(), True))
        self.pins = [pin.record for pin in made]
        store.transact(lambda pins: (pins.extend(made), True))

    def skipping(self, page, cond, msg):
        """Wait until cond holds: the browser skips a card a frame after the observer's report that marks it, itself a
        task after the frame that drew it, so a draw's skipping can still be on its way once the page has settled."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeout  # the module loads without Playwright

        try:
            page.wait_for_function(cond, timeout=8000)
        except PlaywrightTimeout:
            self.fail(msg)

    def test_a_font_added_while_the_pdf_scrolls_lays_out_the_cards_in_view_only(self):
        """Eight fonts added as the PDF area scrolls: no layout walks more than a third of what the cards hold. Before the
        fix every one of them laid out all 300 cards again (all their nodes and the rest of the page)."""
        page = self.open(N_PINS)
        self.assertEqual(page.evaluate("document.querySelectorAll('#list .pin.card').length"), N_PINS)
        nodes = page.evaluate(CARD_NODES)
        long, events = traced(page, SCROLL_ADDING_FONTS, 8)
        laid = laid_out(events)
        self.assertTrue(laid, "no layout in the trace")
        self.assertLess(
            max(laid),
            nodes // 3,
            "a font added while the PDF area scrolled laid out %d objects; the cards hold %d nodes (layouts %s, long tasks %s ms)"
            % (max(laid), nodes, sorted(laid, reverse=True)[:8], long),
        )

    def test_sorting_the_cards_reads_their_styles_once(self):
        """Every card sorted anew, as after a first draw or a new width: the browser works the page's styles out a few
        times, not once for each card that goes far."""
        page = self.open(N_PINS)
        self.skipping(page, "(%s)()>200" % SKIPPED, "the far cards are not skipped")
        _, events = traced(
            page,
            "async () => {lazyAgain(); while ((%s)() < 200 || GUESSED.size) await new Promise(requestAnimationFrame);}"
            % SKIPPED,
            None,
        )
        styled = [e for e in events if e.get("name") == "UpdateLayoutTree"]
        self.assertTrue(styled, "no style work in the trace")
        self.assertLess(len(styled), N_PINS // 5)

    def test_a_redraw_lays_out_the_cards_in_view_only(self):
        """The list drawn again after a change elsewhere: a far card that is drawn from the same text stands at the
        height it had, so the browser does not lay it out to learn it."""
        page = self.open(N_PINS)
        self.skipping(page, "(%s)()>200" % SKIPPED, "the far cards are not skipped")
        nodes = page.evaluate(CARD_NODES)
        _, events = traced(
            page,
            "async () => {drawPins(); for (let i = 0; i < 4; i++) await new Promise(requestAnimationFrame);}",
            None,
        )
        laid = laid_out(events)
        self.assertTrue(laid, "no layout in the trace")
        self.assertLess(max(laid), nodes // 3)
        self.assertEqual(page.evaluate(HELD_IN_VIEW), [], "cards in view that the browser may skip")
        self.assertEqual(page.evaluate(HEIGHTS), [], "cards that stand at another height than they are drawn at")

    def test_a_redraw_leaves_the_list_where_it_stands(self):
        """Down the list - on the phone in the sheet opened after the boot's draw - every card stands at the height it is
        drawn at, and after someone makes the note of a card above the view twelve times as long, the list read again
        leaves the card at the reading point where it was (the draw makes new cards, so the browser's own scroll anchoring
        cannot hold it)."""
        rev = {p["id"]: p["rev"] for p in self.pins}
        for name, device in (("desktop", DESKTOP), ("phone", PHONE)):
            with self.subTest(band=name):
                page = self.open(N_PINS, init=NO_COACH, **device)
                page.evaluate("setSide(true)")
                settle(page)
                self.skipping(page, "(%s)() > %d" % (SKIPPED, N_PINS // 2), "the cards out of view are drawn")
                self.assertEqual(page.evaluate(HELD_IN_VIEW), [], "cards in view that the browser may skip")
                self.assertEqual(
                    page.evaluate(HEIGHTS), [], "cards that stand at another height than they are drawn at"
                )
                page.evaluate("() => {const S = listScroller(); S.scrollTop = S.scrollHeight * 0.6;}")
                page.wait_for_function("(%s)()[2]" % AT_READING_POINT, timeout=8000)
                settle(page)
                pid, top, _ = page.evaluate(AT_READING_POINT)
                above = page.evaluate(
                    """() => {const t = listScroller().getBoundingClientRect().top;
                      return +[...document.querySelectorAll('#list .pin.card')].filter(c => c.getBoundingClientRect().bottom < t).pop().dataset.id;}"""
                )
                longer = ("%s님이 고친 메모입니다. " % name * 12).strip()
                rec = record_of(edit_pin(above, {"note": longer, "base_rev": rev[above]}, actor(ALICE)))
                rev[above] = rec["rev"]
                self.assertTrue(page.evaluate("loadPinsNow()"), "the list was not read again")
                settle(page)
                self.assertEqual(page.evaluate(NOTE_OF, above), longer, "the list read again lacks the edit")
                self.assertEqual(
                    page.evaluate(IN_VIEW_TOP, pid),
                    top,
                    "the list moved under the reading point at a redraw",
                )
                self.assertEqual(
                    page.evaluate(HEIGHTS), [], "cards that stand at another height than they are drawn at"
                )
                self.assertEqual(page.evaluate(HELD_IN_VIEW), [], "cards in view that the browser may skip")

    def test_a_poll_that_takes_the_top_card_away_leaves_the_view_where_it_stands(self):
        """Down the list, the card at the top of the view leaves it with a poll - first an agent closes its pin, which goes
        to 검토 대기 below every open card, then the next top card's pin is deleted. Each time the view stays where it
        stood, held by the next card in view of the same section: followed into 검토 대기, it jumped past every open card."""
        page = self.open(N_PINS, init=NO_COACH, **DESKTOP)
        page.evaluate("() => {const S = listScroller(); S.scrollTop = S.scrollHeight * 0.6;}")
        page.wait_for_function("(%s)()[2]" % AT_READING_POINT, timeout=8000)
        settle(page)
        for how in ("closed by an agent", "deleted"):
            with self.subTest(how=how):
                pid, top, _ = page.evaluate(AT_READING_POINT)
                first = page.evaluate(TOP_CARD)
                self.assertNotEqual(first, int(pid))
                if how == "deleted":
                    ps.APP.pin_trash.drop_pin(
                        first, post_authority(ps.APP.pin_trash.context().store, actor(ALICE), "drop", first)
                    )
                else:
                    store = ps.APP.pin_lifecycle.context().store
                    ps.APP.pin_lifecycle.close_pin(
                        first, post_authority(store, dict(LOCAL_ACTOR), "close", first), CloseRequest(reply="고침")
                    )
                self.assertTrue(page.evaluate("loadPinsNow()"), "the list was not read again")
                settle(page)
                self.assertEqual(
                    page.evaluate(SECTION_OF, first),
                    "review-pins" if how != "deleted" else None,
                    "the list read again still shows the card at the top as open",
                )
                self.assertEqual(
                    page.evaluate(IN_VIEW_TOP, pid),
                    top,
                    "the view moved when the card at its top was %s" % how,
                )

    def test_a_late_answer_from_before_a_change_leaves_the_list_as_the_newer_read_drew_it(self):
        """Down the list, a read of it is answered from the server as it stands, and only then does an agent close the pin of
        the card at the top of the view; that answer reaches the page late. The light poll, asked after it and answered
        after the close, comes first: the card goes to 검토 대기 and the view stays where it stood. The late answer, older
        than what the list shows, is not drawn: the card does not come back among the open ones and the view does not
        move. The poll's timer is stopped so that only these two reads run, in this order."""
        page = self.open(N_PINS, init=NO_COACH, **DESKTOP)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("LIGHT_INFLIGHT")  # a poll the timer had started: done before the reads below
        page.evaluate("() => {const S = listScroller(); S.scrollTop = S.scrollHeight * 0.6;}")
        page.wait_for_function("(%s)()[2]" % AT_READING_POINT, timeout=8000)
        settle(page)
        pid, top, _ = page.evaluate(AT_READING_POINT)
        first = page.evaluate(TOP_CARD)
        self.assertNotEqual(first, int(pid))
        store = ps.APP.pin_lifecycle.context().store
        late = []  # [the answer from before the close, the route it is held on]

        def answer_then_close(route):
            """The first pin read from here on: answer it from the server as it stands and hold the answer, then close the
            pin of the card at the top of the view. Every later read goes on as usual."""
            if late:
                return route.fallback()
            late.extend([self.answer(route.request), route])
            ps.APP.pin_lifecycle.close_pin(
                first, post_authority(store, dict(LOCAL_ACTOR), "close", first), CloseRequest(reply="고침")
            )

        page.route("**/api/pins?all=1", answer_then_close)
        page.evaluate("() => { window.lateRead = loadPins(); }")  # the read whose answer is held: not awaited
        # The poll's meta sees the close, and its read draws the list and puts the view back, all before it resolves. The
        # page is not settled here: the held read is a fetch in flight till it is answered.
        page.evaluate("pollLight()")
        self.assertEqual(len(late), 2, "no pin read was held")
        self.assertEqual(
            [page.evaluate(SECTION_OF, first), page.evaluate(IN_VIEW_TOP, pid)],
            ["review-pins", top],
            "after the poll: the card at the top of the view, its section; the reading point, its top",
        )
        held, route = late
        route.fulfill(**held)
        page.evaluate("window.lateRead")  # the late answer reached the page and the read is over
        settle(page)
        self.assertEqual(
            [page.evaluate(SECTION_OF, first), page.evaluate(IN_VIEW_TOP, pid)],
            ["review-pins", top],
            "the late answer from before the close was drawn over the poll's",
        )

    def test_a_card_changed_out_of_view_comes_in_with_what_it_holds_now(self):
        """A card near the end of the list, out of view and skipped, gets a note twelve times as long from someone else; the
        list is read again. Scrolled into view, it is drawn with the new note, at the new note's height."""
        page = self.open(N_PINS)
        self.assertEqual(page.evaluate(HEIGHTS), [], "cards that stand at another height than they are drawn at")
        far = self.pins[2]["id"]  # newest first, so near the end of the list: out of view
        longer = ("다른 사람이 고친 메모입니다. " * 12).strip()
        self.assertEqual(
            record_of(edit_pin(far, {"note": longer, "base_rev": self.pins[2]["rev"]}, actor(ALICE)))["note"], longer
        )
        self.assertTrue(page.evaluate("loadPinsNow()"), "the list was not read again")
        settle(page)
        self.assertEqual(page.evaluate(HEIGHTS), [], "cards that stand at another height than they are drawn at")
        card = "#list .pin[data-id='%d']" % far
        self.skipping(
            page,
            "!document.querySelector(%s).firstElementChild.checkVisibility({contentVisibilityAuto: true})"
            % json.dumps(card),
            "the card out of view is drawn: cards are not skipped",
        )
        page.evaluate("s => document.querySelector(s).scrollIntoView({block: 'center'})", card)
        settle(page)
        drawn = page.evaluate(
            """s => {const c = document.querySelector(s), n = c.querySelector('.note'), h = c.getBoundingClientRect().height;
              c.style.contentVisibility = 'visible'; const d = c.getBoundingClientRect().height; c.style.contentVisibility = '';
              return [c.firstElementChild.checkVisibility({contentVisibilityAuto: true}), n.textContent, h, d];}""",
            card,
        )
        self.assertEqual(drawn[:2], [True, longer])
        self.assertAlmostEqual(drawn[2], drawn[3], delta=0.01)


# The same counts and measures over the done section's rows, archive rows or result rows, in place of the cards.
DONE_ROWS = "#done-list>[data-id]"
N_DONE = 300


class ManyDoneRows(BrowserBase):
    """Three hundred done pins in the open panel of a 1400x850 desktop, the done section shown."""

    WHO = ALICE

    def setUp(self):
        """Three hundred pins Alice closed herself, with answers one to three lines long: one pin made and closed for each
        of the answers, and the rest stored as copies of those under the ids that follow."""
        super().setUp()
        who = actor(ALICE)
        store = ps.APP.pin_lifecycle.context().store
        for i, note in enumerate(NOTES):
            made = add_pin({"file": str(self.main), "lo": 3 + i, "hi": 4 + i, "page": 1 + i % 2, "note": note}, who)
            pid = made.record["id"]
            ps.APP.pin_lifecycle.close_pin(pid, post_authority(store, who, "close", pid), CloseRequest(reply=note * 2))

        def copies(pins):
            """The closed pins again and again under new ids, till the list holds them all."""
            for pid in range(len(pins) + 1, N_DONE + 1):
                pins.append(parse_pin({**pins[pid % len(NOTES)].record, "id": pid}))
            return None, True

        store.transact(copies)

    def done_page(self):
        """The viewer with every done row drawn, once the browser skips the far ones."""
        page = self.open(0, init=NO_COACH, **DESKTOP)
        page.evaluate("setSide(true)")
        page.click("#sheet-tabs [data-sec=done]")
        page.wait_for_function("n => document.querySelectorAll('#done-list>[data-id]').length === n", arg=N_DONE)
        settle(page)
        return page

    def of_rows(self, script):
        """One of the module's card scripts, over the done rows."""
        return script.replace(".pin.card", DONE_ROWS)

    def assert_skips_far_rows_only(self, page, kind):
        """The rows out of view are skipped at the heights they are drawn at, and none in view is; the list drawn again
        styles and lays out the rows near the view, not every one."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeout  # the module loads without Playwright

        self.assertEqual(page.evaluate("document.querySelectorAll('#done-list>%s').length" % kind), N_DONE)
        try:
            page.wait_for_function("(%s)() > 200" % self.of_rows(SKIPPED), timeout=8000)
        except PlaywrightTimeout:
            self.fail("the far rows are not skipped")
        nodes = page.evaluate(self.of_rows(CARD_NODES))
        _, events = traced(
            page,
            "async () => {drawPins(); for (let i = 0; i < 4; i++) await new Promise(requestAnimationFrame);}",
            None,
        )
        laid = laid_out(events)
        self.assertTrue(laid, "no layout in the trace")
        self.assertLess(max(laid), nodes // 3)
        self.assertEqual(page.evaluate(self.of_rows(HELD_IN_VIEW)), [], "rows in view that the browser may skip")
        self.assertEqual(page.evaluate(self.of_rows(HEIGHTS)), [], "rows that stand at another height than drawn")

    def test_a_redraw_lays_out_the_archive_rows_in_view_only(self):
        """The done section as archive rows. Every one was styled and laid out again at each change anyone made."""
        self.assert_skips_far_rows_only(self.done_page(), ".arc-row")

    def test_a_redraw_lays_out_the_result_rows_in_view_only(self):
        """The done section read as result rows, which hold each request and answer whole."""
        page = self.done_page()
        page.click("#done-read")
        settle(page)
        self.assert_skips_far_rows_only(page, ".rv-row")

    def test_a_redraw_leaves_the_done_rows_where_they_stand(self):
        """Down the done rows, a redraw keeps the row at the reading point in its place, and an answer opened there grows
        its row alone."""
        page = self.done_page()
        page.evaluate("() => {const S = listScroller(); S.scrollTop = S.scrollHeight * 0.6;}")
        at = self.of_rows(AT_READING_POINT)
        page.wait_for_function("(%s)()[2]" % at, timeout=8000)
        settle(page)
        pid, top, _ = page.evaluate(at)
        page.evaluate("drawPins()")
        settle(page)
        self.assertEqual(page.evaluate(at), [pid, top, True])
        row = "#done-list>[data-id='%s']" % pid
        page.click(row + " [data-act=arc-toggle][data-key='o:%s']" % pid)
        page.wait_for_selector(row + " .arc-orig")
        settle(page)
        self.assertEqual(page.evaluate(at)[:2], [pid, top])
        self.assertEqual(page.evaluate(self.of_rows(HEIGHTS)), [], "rows that stand at another height than drawn")
