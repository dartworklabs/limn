"""The translation pair in the real viewer (docs/handbook/viewer.md §여러 문서 전환): the document entries' pair facts,
read on boot and on each light poll, what a moved pair_rev does, the link switch, the pair place on the pages (the
reading point, the scroll to an answer's place and the arrival's flash), and the user tab switch that lands on the pair
place.

PairDocsBase (tests/support/helpers_pair.py) serves ms and en as a linked pair through the route, with canned pair
answers copied from the spec's JSON; the plain BrowserBase run has one document in no pair.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py
"""

import json
import statistics
from urllib.parse import parse_qs, urlparse

from limn.pins.pairing.http import PAIR_STATE_UNREADABLE, PINS_MD_NOT_WRITTEN

from helpers import add_pin, ps
from helpers_access import ALICE, actor
from helpers_browser import VIEWPORTS, BrowserBase, settle, until
from helpers_pair import ALICE_BY, BUILD, PAIR, SIDES, TRANSLATION_FILE, PairDocsBase, place_answer

# Every request whose path is a pair path.
PAIR_PATH = "/api/pair"
# The link switch wherever it stands, and where it stands in the nav bar's document row, the documents popover and the
# navigation sheet's documents.
SWITCH = "[data-act=pair-link]"
ROW_SWITCH = "#doc-links>[data-act=pair-link]"
MENU_SWITCH = "#doc-pop>[data-act=pair-link]"
SHEET_SWITCH = "#ns-docs>[data-act=pair-link]"
# What the switch at a selector says (null when there is none): pressed or not, its icon, its words, its tip, its name,
# whether it can be pressed, and whether it is shown.
SWITCH_STATE = """(selector) => {const b = document.querySelector(selector); if (!b) return null;
  const icon = b.querySelector(':scope>.ic');
  return {pressed: b.getAttribute('aria-pressed'), icon: icon ? [...icon.classList].find(c => c.startsWith('ic-')) : null,
    text: b.querySelector(':scope>.lbl').textContent, tip: b.dataset.tip, label: b.getAttribute('aria-label'),
    disabled: b.getAttribute('aria-disabled'), shown: !b.hidden && b.getClientRects().length > 0};}"""
# The row's shown links and switch in order: a link's document key, 'switch' for the switch ([+N] left out).
ROW_ORDER = """() => [...document.querySelectorAll('#doc-links>*')].filter(e => !e.hidden && e.id !== 'doc-more')
  .map(e => e.dataset.doc || (e.dataset.act === 'pair-link' ? 'switch' : e.id))"""
# What the status line says: each message's title, description and kind.
LINE_SAYS = "LINE.map(n=>[n.title,n.desc,n.kind])"
# Puts the documents in the order of the keys given and draws the row again.
ORDER_DOCS = "(keys) => {const entries = keys.map(key => docInfo(key)); setDocs(entries); drawDocTabs();}"
# The row as docFit left it after giving the bar this right padding (less room for the links).
SQUEEZE = """(pad) => {document.querySelector('#doc-nav').style.paddingRight = pad + 'px'; docFit();
  const row = document.querySelector('#doc-links'), more = document.querySelector('#doc-more'),
    link = key => document.querySelector('#doc-links>[data-doc=' + key + ']'),
    menu = document.querySelector('#doc-pop>[data-act=pair-link]'), button = document.querySelector('#doc-links>[data-act=pair-link]');
  return {ms: !link('ms').hidden, more: more.hidden ? null : more.dataset.fit, scrolls: row.scrollWidth > row.clientWidth,
    row: !!button && !button.hidden, menu: !!menu && !menu.hidden};}"""
# The switch's look in the row: its height, top and bottom, the centres of its icon, its words (cap height) and a
# shown link's words.
SWITCH_INK = """() => {const b = document.querySelector('#doc-links>[data-act=pair-link]'), r = b.getBoundingClientRect(),
  c = e => {const x = e.getBoundingClientRect(); return x.top + x.height / 2;},
  link = document.querySelector('#doc-links>[data-doc]:not([hidden]) .lbl');
  return {h: r.height, edges: [r.top, r.bottom], icon: (x => [x.width, x.height])(b.querySelector(':scope>.ic').getBoundingClientRect()),
    icon_off: c(b.querySelector(':scope>.ic')) - c(b.querySelector(':scope>.lbl')), link_off: c(link) - c(b.querySelector(':scope>.lbl'))};}"""


class PairPoll(PairDocsBase):
    """The light poll keeps each document entry's pair; a new pair_rev forgets the remembered pair place, counts a pair
    touch and reads the pins again."""

    def test_a_new_pair_rev_forgets_the_remembered_answer(self):
        """The link switched off elsewhere while this tab remembers a pair place: the next light poll holds the new pair
        facts, the remembered place is gone and the pins are read again; switching to en then asks no pair path."""
        page = self.view()
        self.assertEqual(page.evaluate("docInfo('ms').pair"), PAIR["ms"])
        page.evaluate("clearInterval(LIGHT_TIMER)")  # the poll below is the only one
        page.evaluate(
            "rememberPlace('1 0.400 0.300 x 1f3a9c0d2b47','ms',%s)" % json.dumps(place_answer("ms", PAIR["ms"]))
        )
        touches = page.evaluate("PAIR_TOUCHES")
        pin_reads = []
        page.on("request", lambda r: pin_reads.append(r.url) if "/api/pins?" in r.url else None)
        self.switch_link(False, {"login": "bob@example.com", "name": "Bob Park"})
        page.evaluate("pollLight()")
        until(page, "PAIR_MEMO===null")
        settle(page)
        self.assertEqual(page.evaluate("docInfo('ms').pair"), self.pair["ms"])
        self.assertEqual(page.evaluate("docInfo('en').pair.linked"), False)
        self.assertEqual(page.evaluate("PAIR_TOUCHES"), touches + 1)
        self.assertEqual(len(pin_reads), 1, pin_reads)
        self.pair_requests.clear()
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertEqual(self.pair_requests, [])

    def test_the_same_pair_rev_reads_no_pins(self):
        """A light poll whose pair facts did not move keeps the remembered place and reads no pins."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("rememberPlace('k','ms',%s)" % json.dumps(place_answer("ms", PAIR["ms"])))
        pin_reads = []
        page.on("request", lambda r: pin_reads.append(r.url) if "/api/pins?" in r.url else None)
        page.evaluate("pollLight()")
        settle(page)
        self.assertEqual(page.evaluate("PAIR_MEMO && PAIR_MEMO.key"), "k")
        self.assertEqual(pin_reads, [])


class PairPollUnpaired(BrowserBase):
    """An instance with no pair asks no pair path."""

    def setUp(self):
        """BrowserBase's run, with every request the page makes logged."""
        super().setUp()
        self.requests: list[str] = []

    def route(self, route):
        """Log the request, then route it as BrowserBase does."""
        self.requests.append(route.request.url)
        return super().route(route)

    def test_an_unpaired_instance_sends_no_pair_request(self):
        """Boot and five seconds of the plain viewer - a light poll and the timer's own - send no request to a pair
        path, and its document has no pair."""
        page = self.open(0)
        page.evaluate("pollLight()")
        page.wait_for_timeout(5000)
        settle(page)
        self.assertGreaterEqual(sum("light=1" in url for url in self.requests), 2, self.requests)
        self.assertEqual([url for url in self.requests if PAIR_PATH in url], [])
        self.assertEqual(page.evaluate("(docInfo(DOC)||{}).pair===undefined"), True)

    def test_an_unpaired_instance_draws_no_switch(self):
        """The plain viewer has no link switch anywhere."""
        page = self.open(0)
        self.assertEqual(page.locator(SWITCH).count(), 0)


class PairSwitch(PairDocsBase):
    """The pair's link switch (docs/handbook/viewer.md §여러 문서 전환): on a paired document only, between the pair links
    in the nav bar (after the source link when they are apart, on top of the documents popover when the source link is
    folded, in the navigation sheet's documents on a phone); its state read through icon and name, its tip saying who
    switched it and when; pressed by the roles that may change it while the connection holds, a refusal said on the
    status line."""

    THIRD = "nt=Notes:notes.pdf"

    def state(self, page, selector=ROW_SWITCH):
        """What the switch at selector says (SWITCH_STATE)."""
        return page.evaluate(SWITCH_STATE, selector)

    def link_posts(self):
        """The POST /api/pair-link requests the page sent."""
        return [path for path in self.pair_requests if path.startswith("/api/pair-link")]

    def pressed_becomes(self, page, value, selector=ROW_SWITCH):
        """Wait until the switch at selector says aria-pressed value."""
        until(
            page,
            "(b=>!!b&&b.getAttribute('aria-pressed')===%s)(document.querySelector(%s))"
            % (json.dumps(value), json.dumps(selector)),
        )

    def test_switch_shows_only_on_paired_documents(self):
        """ms and en show the switch in the row; the third document, in no pair, shows none anywhere."""
        page = self.view()
        self.assertTrue(self.state(page)["shown"])
        for doc, shown in (("en", True), ("nt", False), ("ms", True)):
            page.evaluate("switchDoc(%s)" % json.dumps(doc))
            page.wait_for_function("DOC===%s" % json.dumps(doc))
            settle(page)
            if shown:
                self.assertTrue(self.state(page)["shown"], doc)
            else:
                self.assertEqual(page.locator(SWITCH).count(), 0, doc)

    def test_state_reads_by_icon_and_name(self):
        """On: pressed, the link icon and '연결 켜짐', named '번역 짝 연결'; a press sends {doc, linked:false} and the same
        element turns off: not pressed, the unlink icon and '연결 꺼짐'."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        on = self.state(page)
        self.assertEqual(
            (on["pressed"], on["icon"], on["text"], on["label"], on["disabled"]),
            ("true", "ic-link", "연결 켜짐", "번역 짝 연결", None),
        )
        bodies = []
        page.on("request", lambda r: bodies.append(r.post_data) if "/api/pair-link" in r.url else None)
        page.evaluate("window.__switch = document.querySelector(%s)" % json.dumps(ROW_SWITCH))
        page.click(ROW_SWITCH)
        self.pressed_becomes(page, "false")
        off = self.state(page)
        self.assertEqual((off["icon"], off["text"], off["label"]), ("ic-unlink", "연결 꺼짐", "번역 짝 연결"))
        self.assertEqual([json.loads(body) for body in bodies], [{"doc": "ms", "linked": False}])
        self.assertTrue(page.evaluate("document.querySelector(%s)===window.__switch" % json.dumps(ROW_SWITCH)))

    def test_the_switch_speaks_english_on_an_english_screen(self):
        """An English screen: 'Link on', named 'Translation pair link', its tip 'On from the start'."""
        page = self.view(lang="en")
        state = self.state(page)
        self.assertEqual(
            (state["text"], state["label"], state["tip"]), ("Link on", "Translation pair link", "On from the start")
        )

    def test_tip_says_who_and_when(self):
        """Linked from the start the tip says so; switched off by Alice elsewhere, after the next poll it names her and
        the time as a pin's time reads ('12-18 14:02')."""
        page = self.view()
        self.assertEqual(self.state(page)["tip"], "처음부터 켜져 있습니다")
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.switch_link(False, ALICE_BY)
        page.evaluate("pollLight()")
        self.pressed_becomes(page, "false")
        tip = self.state(page)["tip"]
        self.assertIn("Alice Kim님이 ", tip)
        self.assertIn("12-18 14:02에 껐습니다", tip)

    def test_viewer_role_cannot_press(self):
        """The viewer role sees the switch but cannot press it: aria-disabled, its tip ending in why, and a click sends
        nothing and changes nothing."""
        self.role = "viewer"
        page = self.view()
        state = self.state(page)
        self.assertEqual((state["shown"], state["disabled"]), (True, "true"))
        self.assertEqual(state["tip"], "처음부터 켜져 있습니다 · 보기 권한은 바꿀 수 없습니다")
        page.click(ROW_SWITCH, force=True)
        settle(page)
        self.assertEqual(self.link_posts(), [])
        self.assertEqual(self.state(page)["pressed"], "true")

    def test_offline_cannot_press(self):
        """Two light polls without an answer (the connection lost): the switch cannot be pressed and a click sends
        nothing; the next answered poll lets it be pressed again."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.meta_down = True
        page.evaluate("pollLight()")
        page.evaluate("pollLight()")
        until(page, "offlineNow()")
        self.assertEqual(self.state(page)["disabled"], "true")
        page.click(ROW_SWITCH, force=True)
        settle(page)
        self.assertEqual(self.link_posts(), [])
        self.meta_down = False
        page.evaluate("pollLight()")
        until(page, "!offlineNow()")
        self.assertIsNone(self.state(page)["disabled"])

    def test_unreadable_state_file_says_why(self):
        """link_error 'unreadable': the pair reads unlinked, and the tip says the state file could not be read."""
        for facts in self.pair.values():
            facts.update(linked=False, link_error="unreadable", lag_state="off", lag_n=None)
        page = self.view()
        state = self.state(page)
        self.assertEqual((state["pressed"], state["icon"], state["text"]), ("false", "ic-unlink", "연결 꺼짐"))
        self.assertEqual(state["tip"], "연결 꺼짐(연결 상태 파일을 읽지 못함)")

    def test_a_503_says_why_and_keeps_the_state(self):
        """A 503 (the state file cannot be opened, nothing changed): the status line says the switch failed and why, and
        the switch stays on and can be pressed again."""
        self.link_refusal = (503, {"error": PAIR_STATE_UNREADABLE, "reason": "pair_state_unreadable"})
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.click(ROW_SWITCH)
        until(page, "LINE.some(n=>n.source==='pair-link')")
        self.assertIn(["번역 짝 연결 바꾸기 실패", PAIR_STATE_UNREADABLE, "err"], page.evaluate(LINE_SAYS))
        state = self.state(page)
        self.assertEqual((state["pressed"], state["text"], state["disabled"]), ("true", "연결 켜짐", None))
        self.assertEqual(len(self.link_posts()), 1)

    def test_a_500_shows_the_new_value_and_says_pins_md_was_not_written(self):
        """A 500 pins_md_not_written: the link did change - the switch reads the pair again and shows it off - and the
        status line says pins.md was not written."""
        self.link_refusal = (500, {"error": PINS_MD_NOT_WRITTEN, "reason": "pins_md_not_written"})
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.switch_link(False, ALICE_BY)  # what the server wrote before pins.md failed
        page.click(ROW_SWITCH)
        self.pressed_becomes(page, "false")
        until(page, "LINE.some(n=>n.source==='pair-link')")
        self.assertIn([*PINS_MD_NOT_WRITTEN.split(" — ", 1), "warn"], page.evaluate(LINE_SAYS))
        self.assertTrue(any(path.startswith("/api/pair?") for path in self.pair_requests), self.pair_requests)
        self.assertIn("12-18 14:02에 껐습니다", self.state(page)["tip"])

    def test_a_change_elsewhere_shows_at_the_next_poll(self):
        """The link switched off elsewhere: the next light poll's new pair_rev and linked turn the same switch off, and
        the focus it had stays on it."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.focus(ROW_SWITCH)
        page.evaluate("window.__switch = document.querySelector(%s)" % json.dumps(ROW_SWITCH))
        self.switch_link(False, ALICE_BY)
        page.evaluate("pollLight()")
        self.pressed_becomes(page, "false")
        state = self.state(page)
        self.assertEqual((state["icon"], state["text"]), ("ic-unlink", "연결 꺼짐"))
        same = "document.querySelector(%s)===window.__switch&&document.activeElement===window.__switch"
        self.assertTrue(page.evaluate(same % json.dumps(ROW_SWITCH)))

    def test_switch_stands_between_adjacent_pair_links(self):
        """The pair links side by side: the switch stands between them, in either order and on either document."""
        page = self.view()
        self.assertEqual(page.evaluate(ROW_ORDER), ["ms", "switch", "en", "nt"])
        page.evaluate(ORDER_DOCS, ["nt", "en", "ms"])
        self.assertEqual(page.evaluate(ROW_ORDER), ["nt", "en", "switch", "ms"])
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertEqual(page.evaluate(ROW_ORDER), ["nt", "en", "switch", "ms"])

    def test_switch_follows_the_source_link_when_the_pair_links_are_apart(self):
        """A document between the pair links: the switch stands right after the source link."""
        page = self.view(doc="en")
        page.evaluate(ORDER_DOCS, ["ms", "nt", "en"])
        self.assertEqual(page.evaluate(ROW_ORDER), ["ms", "switch", "nt", "en"])
        page.evaluate(ORDER_DOCS, ["en", "nt", "ms"])
        self.assertEqual(page.evaluate(ROW_ORDER), ["en", "nt", "ms", "switch"])

    def test_the_switch_counts_in_the_row_fit(self):
        """Squeezing the row step by step on en: the row never scrolls, the switch stands in the row exactly while the
        source link does and on top of the documents popover otherwise, and the ladder still reaches [+N] and the
        chooser."""
        page = self.view(doc="en")
        seen = set()
        for pad in range(0, 1300, 10):
            fit = page.evaluate(SQUEEZE, pad)
            seen.add((fit["ms"], fit["more"]))
            self.assertFalse(fit["scrolls"], (pad, fit))
            self.assertEqual((fit["row"], fit["menu"]), (fit["ms"], not fit["ms"]), (pad, fit))
        self.assertIn((True, None), seen)
        self.assertIn((False, "more"), seen)
        self.assertTrue({(False, "name"), (False, "icon")} & seen, seen)

    def test_a_folded_source_link_puts_the_switch_on_top_of_the_documents_popover(self):
        """The source link folded under [+N]: the popover shows the switch above its rows, Shift+Tab from the current
        row reaches it and Tab goes back to the row, and a press there switches the link with the popover left open."""
        page = self.view(doc="en")
        pad = next(
            pad
            for pad in range(0, 1300, 10)
            if (lambda fit: fit["more"] == "more" and not fit["ms"])(page.evaluate(SQUEEZE, pad))
        )
        self.assertEqual(page.evaluate(SQUEEZE, pad)["more"], "more")
        page.click("#doc-more")
        page.wait_for_selector("#doc-pop:not([hidden])")
        order = page.evaluate(
            "[...document.querySelector('#doc-pop').children].filter(e => !e.hidden).map(e => e.id || e.dataset.act)"
        )
        self.assertEqual(order, ["pair-link", "doc-pop-list"])
        self.assertTrue(self.state(page, MENU_SWITCH)["shown"])
        focused = "(document.activeElement.dataset.act||'')+':'+(document.activeElement.dataset.doc||'')"
        self.assertEqual(page.evaluate(focused), "doc:en")
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(focused), "pair-link:")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(focused), "doc:en")
        page.click(MENU_SWITCH)
        self.pressed_becomes(page, "false", MENU_SWITCH)
        self.assertFalse(page.is_hidden("#doc-pop"))

    def test_the_switch_stands_on_the_links_ink_centre(self):
        """Desktop (mouse) and 768x1024 (touch): the switch is the row's control height (28, 36 on touch) on whole
        pixels, its 16px icon's centre and its words' cap-height centre within 0.5px of each other and of a shown link's
        words."""
        for name, height in (("desktop 1440x900", 28), ("tablet 768x1024", 36)):
            with self.subTest(viewport=name):
                page = self.view(VIEWPORTS[name])
                ink = page.evaluate(SWITCH_INK)
                self.assertEqual(ink["h"], height)
                self.assertTrue(all(edge == round(edge) for edge in ink["edges"]), ink)
                self.assertEqual(ink["icon"], [16, 16])
                self.assertLessEqual(abs(ink["icon_off"]), 0.5, ink)
                self.assertLessEqual(abs(ink["link_off"]), 0.5, ink)

    def test_phone_switch_is_in_the_move_sheet_document_list(self):
        """390x844: no row is drawn; the navigation sheet shows the switch on top of its document list, and a press there
        switches the link with the sheet left open."""
        page = self.view(VIEWPORTS["phone 390x844"])
        self.assertFalse(page.is_visible(ROW_SWITCH))
        page.click("#btn-pos")
        page.wait_for_selector("#nav-sheet[open]")
        settle(page)
        state = self.state(page, SHEET_SWITCH)
        self.assertEqual((state["shown"], state["pressed"], state["text"]), (True, "true", "연결 켜짐"))
        self.assertTrue(
            page.evaluate(
                "document.querySelector(%s).nextElementSibling.id==='ns-docs-list'" % json.dumps(SHEET_SWITCH)
            )
        )
        page.click(SHEET_SWITCH)
        self.pressed_becomes(page, "false", SHEET_SWITCH)
        self.assertTrue(page.evaluate("document.querySelector('#nav-sheet').open"))


# The flash boxes on the pages: how many, and each one's flash class and place as written.
FLASH_BOXES = """() => [...document.querySelectorAll('.sel[data-pair-flash]')].map(b => ({page: b.parentElement.id,
  flash: b.classList.contains('flash'), place: [b.style.left, b.style.top, b.style.width, b.style.height]}))"""
# The one paragraph box the canned answers give the source (SIDES['ms'].boxes).
SOURCE_BOX = {"page": 1, "frac": [0.1, 0.29, 0.8, 0.03]}


class PairPlace(PairDocsBase):
    """The pair place on the pages (pdf/view-pair-place.ts, reached through documents' pairPlaces seam): the reading point
    a pair-place request starts from, the scroll that puts an answer's place at the depth the reading point stood, and
    the arrival's flash, which is no selection."""

    def desktop(self):
        """ms on a 1440x900 window, its one page drawn."""
        return self.view({"viewport": {"width": 1440, "height": 900}})

    def test_reading_point_is_centre_and_a_third_down(self):
        """The point is the free area's horizontal centre, a third of its height down, read on the page under it: x the
        fraction there - about half across the page, which stands a little right of the pane's middle (the mark badges'
        margin is on its left) -, y the fraction there, depth its px under the pane top, pageHeight the page's px height.
        No page under the point, or no build on screen, reads no point."""
        page = self.desktop()
        got = page.evaluate(
            """() => {const area = popoverFreeArea(), box = document.getElementById('p1').getBoundingClientRect(),
              x = (area.left + area.right) / 2, y = area.top + (area.bottom - area.top) / 3;
              return {point: pairPlaces().readingPoint(), x: (x - box.left) / box.width, y: (y - box.top) / box.height,
                height: box.height, depth: y - document.querySelector('#left').getBoundingClientRect().top};}"""
        )
        point = got["point"]
        self.assertEqual(point["page"], 1)
        self.assertAlmostEqual(point["x"], got["x"], places=6)
        self.assertAlmostEqual(point["x"], 0.5, delta=0.05)
        self.assertAlmostEqual(point["y"], got["y"], places=6)
        self.assertAlmostEqual(point["depth"], got["depth"], places=6)
        self.assertAlmostEqual(point["pageHeight"], got["height"], places=6)
        self.assertIsNone(
            page.evaluate(
                """() => {const box = document.getElementById('p1'); box.style.transform = 'translateX(-5000px)';
                  const point = pairPlaces().readingPoint(); box.style.transform = ''; return point;}"""
            )
        )
        self.assertIsNone(
            page.evaluate(
                """() => {const build = META.pages_build; META.pages_build = '';
                  const point = pairPlaces().readingPoint(); META.pages_build = build; return point;}"""
            )
        )

    def test_place_at_puts_y_at_depth(self):
        """placeAt(1, y, depth) scrolls the pages so that y down page 1 stands depth px under the pane top (within 2px),
        and the pages stay there once the jump has settled."""
        page = self.desktop()
        geometry = page.evaluate(
            """() => {const pane = document.querySelector('#left'), box = document.getElementById('p1').getBoundingClientRect();
              return {room: pane.scrollHeight - pane.clientHeight, height: box.height,
                top: box.top - pane.getBoundingClientRect().top + pane.scrollTop};}"""
        )
        self.assertGreater(geometry["room"], 40, geometry)
        fraction, scroll_top = 0.6, geometry["room"] // 2
        depth = geometry["top"] - scroll_top + fraction * geometry["height"]
        page.evaluate("([y, depth]) => pairPlaces().placeAt(1, y, depth)", [fraction, depth])
        stands = """(y) => {const box = document.getElementById('p1').getBoundingClientRect();
          return box.top + y * box.height - document.querySelector('#left').getBoundingClientRect().top;}"""
        until(page, lambda: abs(page.evaluate(stands, fraction) - depth) <= 2)
        settle(page)
        self.assertLessEqual(abs(page.evaluate(stands, fraction) - depth), 2)

    def test_flash_boxes_come_and_go(self):
        """flashBoxes draws one flashing box per piece on its page, placed by the piece's fractions (a piece on a page not
        drawn draws nothing), a second call takes the first call's boxes away, and none is left 1.5s later."""
        page = self.desktop()
        boxes = page.evaluate(
            "() => {pairPlaces().flashBoxes([{page: 1, frac: [0.2, 0.5, 0.6, 0.05]}]);"
            "pairPlaces().flashBoxes([%s, {page: 9, frac: [0, 0, 1, 1]}]); return (%s)();}"
            % (json.dumps(SOURCE_BOX), FLASH_BOXES)
        )
        self.assertEqual(boxes, [{"page": "p1", "flash": True, "place": ["10%", "29%", "80%", "3%"]}])
        page.wait_for_timeout(1500)
        self.assertEqual(page.evaluate(FLASH_BOXES), [])

    def test_flash_boxes_go_with_reduced_motion_too(self):
        """With reduced motion no animation runs to end, and the box still stands only as long as the flash would."""
        page = self.desktop()
        page.emulate_media(reduced_motion="reduce")
        shown = page.evaluate(
            "(piece) => {pairPlaces().flashBoxes([piece]);"
            "return [...document.querySelectorAll('.sel[data-pair-flash]')].map(b => b.getAnimations().length);}",
            SOURCE_BOX,
        )
        self.assertEqual(shown, [0])
        page.wait_for_timeout(1500)
        self.assertEqual(page.evaluate(FLASH_BOXES), [])

    def test_arrival_boxes_are_not_a_selection(self):
        """The flash is no selection (Review Focus 3): with its box on the page - and the select mode on - the composer
        holds no pick and no box, no pending box or popover stands, and the box is gone at the next press on the page,
        which itself makes no selection."""
        page = self.desktop()
        state = page.evaluate(
            """(piece) => {pairPlaces().flashBoxes([piece]); setSelectMode(true);
              document.querySelectorAll('.sel[data-pair-flash]').forEach(b => b.getAnimations().forEach(a => a.pause()));
              return {boxes: document.querySelectorAll('.sel[data-pair-flash]').length, current: COMPOSE.current,
                box: COMPOSE.box, composer: document.querySelector('#composer').hidden,
                pending: document.querySelectorAll('.sel.pending').length, parts: selectionParts('compose').length,
                popover: pageSelection().popoverOpen()};}""",
            SOURCE_BOX,
        )
        self.assertEqual(
            state,
            {"boxes": 1, "current": None, "box": None, "composer": True, "pending": 0, "parts": 0, "popover": False},
        )
        box = page.evaluate(
            "(b => ({x: b.left + b.width / 2, y: b.top + b.height * 0.7}))"
            "(document.getElementById('p1').getBoundingClientRect())"
        )
        page.mouse.move(box["x"], box["y"])
        page.mouse.down()
        self.assertEqual(page.evaluate(FLASH_BOXES), [])
        page.mouse.up()
        settle(page)
        self.assertEqual(
            page.evaluate("[COMPOSE.current, COMPOSE.box, document.querySelectorAll('.sel').length]"), [None, None, 0]
        )


# The partner's link in the nav bar's document row, and the pair-place requests a switch or a hover sends.
EN_LINK = "#doc-links>[data-doc=en]"
PLACE_GLOB = "**/api/pair-place*"
# Where a fraction y down page 1 stands under the PDF pane's top (px); the pane's scroll; how many flash boxes stand.
STANDS = """(y) => {const box = document.getElementById('p1').getBoundingClientRect();
  return box.top + y * box.height - document.querySelector('#left').getBoundingClientRect().top;}"""
SCROLL = "document.querySelector('#left').scrollTop"
FLASHING = "document.querySelectorAll('.sel.flash[data-pair-flash]').length"
# What the status line says of an arrival: its title and kind, null while it says nothing.
ARRIVAL_SAYS = "(n => n ? [n.title, n.kind] : null)(LINE.find(n => n.source === 'pair-arrival'))"
# Whether the remembered pair place is the one for the reading point now, on the build and pair revision now.
MEMO_FITS = """!!PAIR_MEMO && PAIR_MEMO.key === pointKey(pairPlaces().readingPoint(), META.pages_build,
  docInfo(DOC).pair.pair_rev)"""
# Records, at the first frame after the next click, the document on screen and where y down its page 1 stands.
FIRST_FRAME = """(y) => {window.__first = null; document.addEventListener('click', () => requestAnimationFrame(() => {
  const box = document.getElementById('p1').getBoundingClientRect();
  window.__first = {doc: DOC, stands: box.top + y * box.height - document.querySelector('#left').getBoundingClientRect().top};
}), {capture: true, once: true});}"""
# Records, for the next click: how long its handlers took (capture on the window to the window's bubble) and how long
# until the first frame after them, with the document on screen and whether its page 1 stands then.
CLICK_TO_FRAME = """() => {window.__paint = null; let start = 0;
  window.addEventListener('click', () => { start = performance.now(); }, {capture: true, once: true});
  window.addEventListener('click', () => { const handled = performance.now() - start;
    requestAnimationFrame(() => { window.__paint = {doc: DOC, page: !!document.getElementById('p1'), handled,
      frame: performance.now() - start}; }); }, {once: true});}"""

# The side pane's [짝 자리로] (split/view.ts) and what it says: whether it is there and shown, its words shown or only
# its icon (data-fit), its name, its tip, whether it can be pressed and whether it waits for an answer.
SIDE_PAIR = "#split-pair"
SIDE_PAIR_STATE = """() => {const b = document.querySelector('#split-pair'); if (!b) return null;
  const icon = b.querySelector(':scope>.ic'), words = b.querySelector(':scope>.lbl');
  return {shown: !b.hidden && b.getClientRects().length > 0, text: words.textContent,
    words: words.getClientRects().length > 0, icon: icon ? [...icon.classList].find(c => c.startsWith('ic-')) : null,
    label: b.getAttribute('aria-label'), tip: b.dataset.tip, disabled: b.getAttribute('aria-disabled'),
    busy: b.getAttribute('aria-busy')};}"""
# Where a fraction y down the side pane's page 1 stands under the side pane's top (px), and that pane's reading depth: a
# third of its height.
SIDE_STANDS = """(y) => {const body = document.querySelector('#split-body'),
  box = body.querySelector('.sp-pg[data-page="1"]').getBoundingClientRect();
  return box.top + y * box.height - body.getBoundingClientRect().top;}"""
SIDE_DEPTH = "document.querySelector('#split-body').clientHeight / 3"
SIDE_SCROLL = "document.querySelector('#split-body').scrollTop"
SIDE_FLASHING = "document.querySelectorAll('#split-body .sp-pg>.sel.flash[data-pair-flash]').length"
MAIN_FLASHING = "document.querySelectorAll('#doc .sel[data-pair-flash]').length"
# The main pane as the side pane must leave it: its document, whether META is the one kept in window.__meta, its scroll
# and the view it keeps for its document.
MAIN_STATE = """() => ({doc: DOC, meta: META === window.__meta, scroll: document.querySelector('#left').scrollTop,
  kept: JSON.stringify(keptView(DOC) || null)})"""
# What the status line says of the side pane's pair place: its title and kind, null while it says nothing.
SIDE_SAYS = "(n => n ? [n.title, n.kind] : null)(LINE.find(n => n.source === 'split-pair'))"
# What the head's chooser needs for its document's whole name and the width it has (test_viewer_split.py CHOOSER_ROOM),
# with whether [−][+] stand.
SIDE_CHOOSER_ROOM = """() => {
  const c = document.querySelector('#split-doc'), s = getComputedStyle(c), probe = document.createElement('select');
  for (const k of ['fontFamily', 'fontSize', 'fontStyle', 'fontWeight', 'fontStretch', 'letterSpacing',
    'textTransform', 'paddingLeft', 'paddingRight', 'borderLeftStyle', 'borderLeftWidth', 'borderRightStyle',
    'borderRightWidth', 'appearance']) probe.style[k] = s[k];
  probe.style.cssText += ';position:absolute;visibility:hidden;width:auto;min-width:0;max-width:none';
  probe.add(new Option(c.options[c.selectedIndex].text));
  c.parentElement.append(probe);
  const need = probe.getBoundingClientRect().width;
  probe.remove();
  return {need, room: c.getBoundingClientRect().width,
          zoom: !!document.querySelector('#split-zoom-in').getClientRects().length};
}"""


class PairSide(PairDocsBase):
    """The side pane and the pair (docs/handbook/viewer.md §나란히 보기, 번역 짝과의 이음매): opened without a named
    document beside a linked document it shows the partner first, and while it shows the main document's linked partner
    its head's [짝 자리로] moves the side pane - and only the side pane - to the pair place of the main pane's reading
    point, at the side pane's own reading depth, with the flash there."""

    THIRD = "nt=Notes:notes.pdf"

    def open_split(self, page):
        """Press [나란히 보기] (or [더보기]'s row where the nav bar has no button) and wait until the pane shows its
        document's pages."""
        if page.is_visible("#split-open"):
            page.click("#split-open")
        else:
            page.click("#btn-more")
            page.click("#m-split")
        self.wait_drawn(page)

    def wait_drawn(self, page):
        """Wait until the side pane has drawn its document's pages, settled."""
        page.wait_for_function("SPLIT.open && !!document.querySelector('#split-body .sp-pg img')", timeout=10000)
        settle(page)

    def choose(self, page, doc):
        """Choose document doc in the side pane's head and wait until it is drawn."""
        page.select_option("#split-doc", doc)
        page.wait_for_function("SPLIT.doc===%s" % json.dumps(doc))
        self.wait_drawn(page)

    def side(self, page):
        """What [짝 자리로] says (SIDE_PAIR_STATE), null when the head has none."""
        return page.evaluate(SIDE_PAIR_STATE)

    def opened(self, dev=None):
        """ms on screen, the side pane open on en beside it, the main pane scrolled a little down and its META kept in
        window.__meta, the light poll stopped and the requests logged so far forgotten."""
        page = self.view(dev)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.open_split(page)
        self.assertEqual(page.evaluate("SPLIT.doc"), "en")
        page.evaluate("document.querySelector('#left').scrollTop = 40")
        settle(page)
        page.evaluate("window.__meta = META")
        self.pair_requests.clear()
        return page

    def place_requests(self):
        """The GET /api/pair-place requests answered so far."""
        return [path for path in self.pair_requests if path.startswith("/api/pair-place")]

    def stays(self, page, side_scroll):
        """After the answer had time to move the side pane (300ms) and the page settled: the side pane still scrolled
        to side_scroll, no flash box anywhere and nothing said."""
        page.wait_for_timeout(300)
        settle(page)
        self.assertEqual(page.evaluate(SIDE_SCROLL), side_scroll)
        self.assertEqual(page.evaluate(SIDE_FLASHING + "+" + MAIN_FLASHING), 0)

    def test_opening_beside_a_linked_document_shows_its_partner(self):
        """The side pane shown last on this device was the third document, yet [나란히 보기] beside ms opens on en, and
        beside en on ms; a side document the address names opens as it does today."""
        page = self.view()
        page.evaluate("savePrefs({splitDoc: 'nt'})")
        self.open_split(page)
        self.assertEqual(page.evaluate("[DOC, SPLIT.doc, location.hash]"), ["ms", "en", "#doc=ms&side=en"])
        page.click("#split-close")
        page.evaluate("savePrefs({splitDoc: 'nt'})")
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.open_split(page)
        self.assertEqual(page.evaluate("[DOC, SPLIT.doc]"), ["en", "ms"])
        page.click("#split-close")
        page.evaluate("location.hash = '#doc=en&side=nt'")
        self.wait_drawn(page)
        self.assertEqual(page.evaluate("[DOC, SPLIT.doc]"), ["en", "nt"])

    def test_opening_with_the_link_off_is_as_today(self):
        """The link off: [나란히 보기] opens on the document shown last (the third), as it does with no pair."""
        self.switch_link(False, None)
        page = self.view()
        page.evaluate("savePrefs({splitDoc: 'nt'})")
        self.open_split(page)
        self.assertEqual(page.evaluate("[DOC, SPLIT.doc]"), ["ms", "nt"])

    def test_button_only_beside_the_linked_partner(self):
        """[짝 자리로] stands while the side document is the main document's linked partner, either way round, and follows
        what changes that: the document chosen in the head, a main tab switch and a link switched elsewhere (the next
        light poll). It has the link icon and its words, its name and a tip."""
        page = self.opened()
        state = self.side(page)
        self.assertEqual(
            (state["shown"], state["text"], state["words"], state["icon"], state["label"], state["disabled"]),
            (True, "짝 자리로", True, "ic-link", "짝 자리로", None),
        )
        self.assertTrue(state["tip"])
        self.choose(page, "nt")
        self.assertIsNone(self.side(page))
        self.choose(page, "en")
        self.assertTrue(self.side(page)["shown"])
        page.evaluate("switchDocByTab('nt')")
        page.wait_for_function("DOC==='nt'")
        settle(page)
        self.assertIsNone(self.side(page))
        page.evaluate("switchDocByTab('en')")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertIsNone(self.side(page), "the side shows the main document itself")
        self.choose(page, "ms")
        self.assertTrue(self.side(page)["shown"], "en on the main pane, its partner ms on the side")
        self.switch_link(False, ALICE_BY)
        page.evaluate("pollLight()")
        until(page, "!document.querySelector('#split-pair')")
        self.switch_link(True, ALICE_BY)
        page.evaluate("pollLight()")
        until(page, "!!document.querySelector('#split-pair')")

    def test_the_button_stands_on_its_words_ink_centre(self):
        """Desktop: [짝 자리로] is the small button's height on whole pixels, its 16px icon's centre and its words'
        cap-height centre within 0.5px of each other, and its middle on the head's other buttons' middle."""
        page = self.opened(VIEWPORTS["desktop 1440x900"])
        ink = page.evaluate(
            """() => {const b = document.querySelector('#split-pair'), r = b.getBoundingClientRect(),
              c = e => {const x = e.getBoundingClientRect(); return x.top + x.height / 2;},
              icon = b.querySelector(':scope>.ic');
              return {h: r.height, edges: [r.top, r.bottom], icon: [icon.getBoundingClientRect().width,
                icon.getBoundingClientRect().height], icon_off: c(icon) - c(b.querySelector(':scope>.lbl')),
                head_off: c(b) - c(document.querySelector('#split-swap'))};}"""
        )
        self.assertEqual(ink["h"], 24)
        self.assertTrue(all(edge == round(edge) for edge in ink["edges"]), ink)
        self.assertEqual(ink["icon"], [16, 16])
        self.assertLessEqual(abs(ink["icon_off"]), 0.5, ink)
        self.assertLessEqual(abs(ink["head_off"]), 0.5, ink)

    def test_no_button_without_a_pair(self):
        """An instance whose documents are in no pair: the side pane's head has no [짝 자리로]."""
        self.pair = {}
        page = self.view()
        self.open_split(page)
        self.assertEqual(page.evaluate("SPLIT.doc"), "en")
        self.assertIsNone(self.side(page))

    def test_press_places_the_pair_place_at_the_reading_depth_and_flashes(self):
        """A press asks the pair place of the main pane's reading point on ms; en's paragraph then stands a third of the
        side pane's height under its top (within 2px) and flashes inside the side pane, the side pane keeps that spot,
        and the main pane - its document, META, scroll and kept view - is as it was."""
        page = self.opened()
        main = page.evaluate(MAIN_STATE)
        point = page.evaluate("pairPlaces().readingPoint()")
        page.click(SIDE_PAIR)
        until(page, "%s > 0" % SIDE_FLASHING)
        depth = page.evaluate(SIDE_DEPTH)
        self.assertLessEqual(abs(page.evaluate(SIDE_STANDS, SIDES["en"]["y"]) - depth), 2)
        self.assertEqual(page.evaluate(MAIN_FLASHING), 0)
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#split-body .sel[data-pair-flash]')].map(b => "
                "[b.parentElement.dataset.page, b.style.left, b.style.top, b.style.width, b.style.height])"
            ),
            [["1", "10%", "62%", "80%", "3%"]],
        )
        requests = self.place_requests()
        self.assertEqual(len(requests), 1, requests)
        query = parse_qs(urlparse(requests[0]).query)
        self.assertEqual(
            (query["doc"], query["page"], query["pdf_build"], query["y"]),
            (["ms"], ["1"], [BUILD], [str(point["y"])]),
        )
        self.assertEqual(page.evaluate(MAIN_STATE), main)
        self.assertEqual(
            page.evaluate("JSON.stringify(sideSpot('en'))"), page.evaluate("JSON.stringify(readPageSpot())")
        )
        settle(page)
        self.assertIsNone(self.side(page)["busy"])
        self.assertEqual(page.evaluate(MAIN_STATE), main)
        self.assertIsNone(page.evaluate(SIDE_SAYS))

    def test_a_late_answer_after_the_side_document_changed_is_dropped(self):
        """The answer held while the side pane's visit or the main pane's moved on (Review Focus 6) - another document
        chosen in the head, the pane closed, the pane drawn again for a new build, the main pane switched away and back -
        moves nothing, flashes nothing and says nothing once it comes."""
        page = self.opened()

        def held_through(change):
            release = self.hold(page, PLACE_GLOB)
            page.click(SIDE_PAIR)
            until(page, "document.querySelector('#split-pair').getAttribute('aria-busy') === 'true'")
            change()
            side_scroll = page.evaluate(SIDE_SCROLL)
            release()
            self.stays(page, side_scroll)
            self.assertIsNone(page.evaluate(SIDE_SAYS))

        def choose_another():
            page.select_option("#split-doc", "nt")
            page.wait_for_function("SPLIT.doc==='nt'")

        held_through(choose_another)
        self.choose(page, "en")

        def close():
            page.click("#split-close")
            page.wait_for_function("!SPLIT.open")

        held_through(close)
        self.open_split(page)
        self.assertEqual(page.evaluate("SPLIT.doc"), "en")

        def redraw():
            visit = page.evaluate("SPLIT.visit")
            page.evaluate("docInfo('en').pages_build = 'pages-20261218100000'; refreshSide()")
            self.assertEqual(page.evaluate("SPLIT.visit"), visit + 1)
            page.wait_for_function("!!document.querySelector('#split-body .sp-pg img')")

        held_through(redraw)

        def away_and_back():
            page.evaluate("switchDoc('nt')")
            page.wait_for_function("DOC==='nt'")
            page.evaluate("switchDoc('ms')")
            page.wait_for_function("DOC==='ms' && !!document.getElementById('p1')")

        held_through(away_and_back)
        self.assertEqual(len(self.place_requests()), 4)

    def test_none_and_place_error_stay_and_say_why(self):
        """A level none answer and one whose arriving side is not printed (to.place_error) leave the side pane where it
        is and say why on the status line; an answer measured on another build than the one the side pane shows leaves
        it too, unsaid."""
        page = self.opened()
        side_scroll = page.evaluate(SIDE_SCROLL)
        main = page.evaluate(MAIN_STATE)
        self.place = {"pair": "en", "linked": True, "level": "none", "reason": "no_text_here"}
        page.click(SIDE_PAIR)
        until(page, "LINE.some(n => n.source === 'split-pair')")
        self.assertEqual(page.evaluate(SIDE_SAYS), ["이 자리에서 본문 줄을 찾지 못했습니다", "info"])
        self.stays(page, side_scroll)
        self.place = place_answer("ms", self.pair["ms"])
        self.place["to"] = {"ranges": SIDES["en"]["ranges"], "boxes": [], "place_error": "not_in_build"}
        page.click(SIDE_PAIR)
        until(page, "LINE.some(n => n.source === 'split-pair' && n.title.startsWith('짝 자리가'))")
        self.assertEqual(page.evaluate(SIDE_SAYS), ["짝 자리가 빌드에 없어 기억한 자리로 왔습니다", "info"])
        self.stays(page, side_scroll)
        page.evaluate("sourceOk('split-pair')")
        self.assertIsNone(page.evaluate(SIDE_SAYS))
        self.place = place_answer("ms", self.pair["ms"])
        self.place["to"]["pdf_build"] = "pages-20261218100000"
        page.click(SIDE_PAIR)
        until(page, lambda: len(self.place_requests()) == 3)
        self.stays(page, side_scroll)
        self.assertIsNone(page.evaluate(SIDE_SAYS))
        self.assertEqual(page.evaluate(MAIN_STATE), main)

    def test_side_flash_is_not_a_selection(self):
        """The side pane's flash is no selection: with its box standing - and the select mode on - the composer holds no
        pick and no box and no pending box or popover stands; a press on the main pane's page takes it away and itself
        makes no selection."""
        page = self.opened()
        page.click(SIDE_PAIR)
        until(page, "%s > 0" % SIDE_FLASHING)
        state = page.evaluate(
            """() => {setSelectMode(true);
              document.querySelectorAll('.sel[data-pair-flash]').forEach(b => b.getAnimations().forEach(a => a.pause()));
              return {boxes: document.querySelectorAll('#split-body .sel[data-pair-flash]').length, current: COMPOSE.current,
                box: COMPOSE.box, composer: document.querySelector('#composer').hidden,
                pending: document.querySelectorAll('.sel.pending').length, parts: selectionParts('compose').length,
                popover: pageSelection().popoverOpen()};}"""
        )
        self.assertEqual(
            state,
            {"boxes": 1, "current": None, "box": None, "composer": True, "pending": 0, "parts": 0, "popover": False},
        )
        box = page.evaluate(
            "(b => ({x: b.left + b.width / 2, y: b.top + b.height * 0.7}))"
            "(document.getElementById('p1').getBoundingClientRect())"
        )
        page.mouse.move(box["x"], box["y"])
        page.mouse.down()
        self.assertEqual(page.evaluate(SIDE_FLASHING), 0)
        page.mouse.up()
        settle(page)
        self.assertEqual(
            page.evaluate("[COMPOSE.current, COMPOSE.box, document.querySelectorAll('.sel').length]"), [None, None, 0]
        )

    def test_offline_cannot_press(self):
        """Two light polls without an answer (the connection lost): [짝 자리로] cannot be pressed and a click asks
        nothing; the next answered poll lets it be pressed again."""
        page = self.opened()
        self.meta_down = True
        page.evaluate("pollLight()")
        page.evaluate("pollLight()")
        until(page, "offlineNow()")
        self.assertEqual(self.side(page)["disabled"], "true")
        page.click(SIDE_PAIR, force=True)
        settle(page)
        self.assertEqual(self.place_requests(), [])
        self.meta_down = False
        page.evaluate("pollLight()")
        until(page, "!offlineNow()")
        self.assertIsNone(self.side(page)["disabled"])

    def test_phone_head_keeps_the_document_name_whole(self):
        """On the phones and the foldable's outer screen the head shows the side document's whole name with [짝 자리로]
        in it: the button gives up its words before [−][+] go, and keeps its name either way; as its icon alone it is
        as wide as the head's other icon buttons."""
        for name in ("phone 390x844", "fold outer 344x882", "phone 320x720"):
            with self.subTest(device=name):
                page = self.opened(VIEWPORTS[name])
                fit = page.evaluate(SIDE_CHOOSER_ROOM)
                self.assertLessEqual(fit["need"], fit["room"] + 0.5, fit)
                state = self.side(page)
                self.assertTrue(state["shown"], state)
                self.assertEqual((state["label"], state["icon"]), ("짝 자리로", "ic-link"))
                if not fit["zoom"]:
                    self.assertFalse(state["words"], "[−][+] went while the button kept its words")
                if not state["words"]:
                    widths = page.evaluate(
                        "['#split-pair', '#split-swap'].map(s => document.querySelector(s).getBoundingClientRect().width)"
                    )
                    self.assertEqual(widths[0], widths[1], widths)

    def test_a_name_longer_than_the_widest_chooser_keeps_the_zoom(self):
        """A side document's name longer than the chooser at its widest (its max-width): [짝 자리로] gives up its words,
        which widens the chooser to that width, and [−][+] stay, since their going would not widen it more."""
        page = self.opened()
        long_name = "English translation of the manuscript, revised for the second round of review"
        widest = page.evaluate(
            """(name) => {docInfo('en').name = name; document.querySelector('#split-doc option[value=en]').textContent = name;
              fitSplitHead(); const head = document.querySelector('#split-head'), style = getComputedStyle(head);
              return Math.min(260, (head.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)) / 2);}""",
            long_name,
        )
        room = page.evaluate(SIDE_CHOOSER_ROOM)
        self.assertGreater(room["need"], room["room"] + 0.5, room)
        self.assertAlmostEqual(room["room"], widest, delta=1)
        self.assertTrue(room["zoom"], room)
        self.assertFalse(self.side(page)["words"])


class PairSwitchLanding(PairDocsBase):
    """A user tab switch between the linked pair's documents (docs/handbook/viewer.md §여러 문서 전환) lands on the
    paragraph that matches the one being read: a cached document draws at its remembered spot at once, and an answer that
    comes within 250 ms in the same visit, measured on the build on screen and with no input since, brings that paragraph
    to the height the leaving one stood at and flashes it; a hovered link's answer, asked ahead, makes the first draw the
    pair place. Every other route of a switch, an unlinked or offline pair and a document with no build ask nothing."""

    THIRD = "nt=Notes:notes.pdf"

    def cached(self, page):
        """en read (its meta cached) and ms back on screen, by switches that ask nothing, settled; self.spot is the scroll
        en's remembered spot draws at (the top of its page 1), and the requests logged so far are forgotten."""
        spots = []
        for doc in ("en", "ms", "en", "ms"):
            page.evaluate("k => switchDoc(k)", doc)
            page.wait_for_function("DOC===%s" % json.dumps(doc))
            settle(page)
            spots.append(page.evaluate(SCROLL))
        self.spot = spots[2]
        self.assertGreater(self.spot, 0)
        self.pair_requests.clear()

    def place_requests(self):
        """The GET /api/pair-place requests answered so far."""
        return [path for path in self.pair_requests if path.startswith("/api/pair-place")]

    def pair_depth(self, page, leaving="ms"):
        """Where the pair place should stand under the pane top (px) for a switch from the reading point now: the
        point's depth, moved by how far the leaving block's first line (SIDES[leaving], on the page and build the point
        is read on) stands from the point."""
        point = page.evaluate("pairPlaces().readingPoint()")
        return point["depth"] + (SIDES[leaving]["y"] - point["y"]) * point["pageHeight"]

    def lands(self, page, depth, arriving="en"):
        """Wait until the arriving block's first line (SIDES[arriving]) stands depth px under the pane top, within 2px;
        it is not the remembered spot."""
        until(page, lambda: abs(page.evaluate(STANDS, SIDES[arriving]["y"]) - depth) <= 2)
        self.assertNotEqual(page.evaluate(SCROLL), self.spot)

    def stays(self, page, scroll):
        """After the answer had time to move the view (400ms) and the page settled: the pane still scrolled to scroll
        and no flash box standing."""
        page.wait_for_timeout(400)
        settle(page)
        self.assertEqual(page.evaluate(SCROLL), scroll)
        self.assertEqual(page.evaluate(FLASHING), 0)

    def test_a_cached_document_draws_before_any_pair_answer(self):
        """The pair-place answer held back: the click has already drawn en, its page standing at its remembered spot,
        and no pair-place request has been answered."""
        page = self.view()
        self.cached(page)
        release = self.hold(page, PLACE_GLOB)
        page.click(EN_LINK)
        drawn = page.evaluate(
            "() => ({doc: DOC, page: !!document.querySelector('#doc #p1') "
            "&& document.getElementById('p1').getBoundingClientRect().height > 0, scroll: %s})" % SCROLL
        )
        self.assertEqual(drawn, {"doc": "en", "page": True, "scroll": self.spot})
        self.assertEqual(self.place_requests(), [])
        release()

    def test_an_answer_inside_250ms_moves_to_the_pair_place_and_flashes(self):
        """The answer comes at once: en's paragraph stands at the height ms's stood (its first line where the leaving
        block's first line stood from the reading point) and flashes; the request named ms, its build and page 1."""
        page = self.view()
        self.cached(page)
        depth = self.pair_depth(page)
        page.click(EN_LINK)
        until(page, "%s > 0" % FLASHING)
        self.lands(page, depth)
        requests = self.place_requests()
        self.assertEqual(len(requests), 1, requests)
        query = parse_qs(urlparse(requests[0]).query)
        self.assertEqual((query["doc"], query["page"], query["pdf_build"]), (["ms"], ["1"], [BUILD]))

    def test_an_answer_after_250ms_is_dropped(self):
        """The answer held 400ms: en stays at its remembered spot, with no flash."""
        page = self.view()
        self.cached(page)
        release = self.hold(page, PLACE_GLOB)
        page.click(EN_LINK)
        page.wait_for_timeout(400)
        release()
        self.stays(page, self.spot)
        self.assertEqual(len(self.place_requests()), 1)

    def test_a_late_answer_after_leaving_and_coming_back_is_dropped(self):
        """ms -> en -> ms while the answer is held (Review Focus 1): its late answer does not move ms."""
        page = self.view()
        self.cached(page)
        release = self.hold(page, PLACE_GLOB)
        page.click(EN_LINK)
        page.evaluate("switchDoc('ms')")
        self.assertEqual(page.evaluate("DOC"), "ms")
        release()
        self.stays(page, self.spot)
        self.assertEqual(page.evaluate("DOC"), "ms")

    def test_a_late_answer_after_coming_back_to_the_arrival_is_dropped(self):
        """ms -> en -> ms -> en while the answer is held: the second visit of en is another visit, so the answer the first
        one asked does not move it."""
        page = self.view()
        self.cached(page)
        release = self.hold(page, PLACE_GLOB)
        page.click(EN_LINK)
        page.evaluate("() => {switchDoc('ms'); switchDoc('en');}")
        self.assertEqual(page.evaluate("DOC"), "en")
        release()
        self.stays(page, self.spot)

    def test_an_answer_for_another_build_is_dropped(self):
        """The answer measured en's place on another build than the one en shows (a rebuild between the request and the
        answer, Review Focus 2): en stays at its remembered spot."""
        self.place = place_answer("ms", self.pair["ms"])
        self.place["to"]["pdf_build"] = "pages-20261218100000"
        page = self.view()
        self.cached(page)
        page.click(EN_LINK)
        until(page, lambda: len(self.place_requests()) == 1)
        self.stays(page, self.spot)

    def test_a_scroll_in_between_drops_the_answer(self):
        """A wheel turned while the answer is held (the page has had its wheel event before the answer comes): the answer
        no longer moves the view."""
        page = self.view()
        self.cached(page)
        release = self.hold(page, PLACE_GLOB)
        page.click(EN_LINK)
        page.evaluate(
            "window.__wheeled = false; addEventListener('wheel', () => { window.__wheeled = true; }, {once: true})"
        )
        page.mouse.wheel(0, 40)
        until(page, "window.__wheeled")
        scroll = page.evaluate(SCROLL)
        release()
        self.stays(page, scroll)

    def test_a_hovered_link_makes_the_first_draw_the_pair_place(self):
        """The pointer on en's link asks the pair place ahead; the click after its answer asks nothing more, and the first
        frame after the click already shows en's paragraph at the height ms's stood."""
        page = self.view()
        self.cached(page)
        depth = self.pair_depth(page)
        page.hover(EN_LINK)
        until(page, "PAIR_MEMO!==null")
        self.assertEqual(len(self.place_requests()), 1)
        page.evaluate(FIRST_FRAME, SIDES["en"]["y"])
        page.click(EN_LINK)
        until(page, "window.__first!==null")
        first = page.evaluate("window.__first")
        self.assertEqual(first["doc"], "en")
        self.assertLessEqual(abs(first["stands"] - depth), 2, (first, depth))
        settle(page)
        self.assertEqual(len(self.place_requests()), 1)

    def test_group_level_says_it_came_to_the_start(self):
        """A group answer: en goes to the group's first line and the status line says it could not tell the paragraph
        (Task 0 Step 3 #8)."""
        self.place = {**place_answer("ms", self.pair["ms"]), "level": "group"}
        page = self.view()
        self.cached(page)
        depth = self.pair_depth(page)
        page.click(EN_LINK)
        self.lands(page, depth)
        self.assertEqual(page.evaluate(ARRIVAL_SAYS), ["짝 문단을 가리지 못해 구간 첫머리로 왔습니다", "info"])

    def test_none_stays_and_says_why(self):
        """A level none answer: en stays at its remembered spot, with no flash, and the status line says why."""
        self.place = {"pair": "en", "linked": True, "level": "none", "reason": "no_text_here"}
        page = self.view()
        self.cached(page)
        page.click(EN_LINK)
        until(page, "LINE.some(n => n.source === 'pair-arrival')")
        self.assertEqual(page.evaluate(ARRIVAL_SAYS), ["이 자리에서 본문 줄을 찾지 못했습니다", "info"])
        self.stays(page, self.spot)

    def test_ctrl_pgdn_and_alt_digit_use_the_pair_place(self):
        """Ctrl+PgDn from ms lands on en's paragraph and Alt+1 from en on ms's, each asking on the document it leaves;
        Alt+3 to the third document, in no pair, asks nothing."""
        page = self.view()
        self.cached(page)
        depth = self.pair_depth(page)
        page.keyboard.press("Control+PageDown")
        self.lands(page, depth)
        until(page, "%s > 0" % FLASHING)
        page.evaluate("document.querySelectorAll('.sel[data-pair-flash]').forEach(box => box.remove())")
        page.keyboard.press("Alt+Digit1")
        page.wait_for_function("DOC==='ms'")
        until(page, "%s > 0" % FLASHING)
        docs = [parse_qs(urlparse(path).query)["doc"] for path in self.place_requests()]
        self.assertEqual(docs, [["ms"], ["en"]])
        settle(page)
        page.keyboard.press("Alt+Digit3")
        page.wait_for_function("DOC==='nt'")
        settle(page)
        self.assertEqual(len(self.place_requests()), 2)

    def test_a_pin_jump_does_not_ask_for_a_pair_place(self):
        """jumpPin to a pin of en switches to en and asks no pair place."""
        pin = add_pin(
            {"doc": "en", "file": str(ps.APP.C.src / TRANSLATION_FILE), "lo": 4, "hi": 4, "page": 1, "note": "n"},
            actor(ALICE),
        )
        page = self.view()
        self.cached(page)
        page.evaluate("id => jumpPin(id)", pin.record["id"])
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertEqual(self.place_requests(), [])

    def test_the_address_does_not_ask_for_a_pair_place(self):
        """An address naming en (#doc=en) switches to en and asks no pair place."""
        page = self.view()
        self.cached(page)
        page.evaluate("location.hash = '#doc=en'")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertEqual(self.place_requests(), [])

    def test_link_off_switches_as_today(self):
        """The link off: a click on en draws it at its remembered spot and asks no pair place."""
        self.switch_link(False, None)
        page = self.view()
        self.cached(page)
        page.click(EN_LINK)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate(SCROLL)), ("en", self.spot))
        self.assertEqual(self.place_requests(), [])

    def test_no_build_sends_no_point_request(self):
        """ms showing no build (Review Focus 4): neither the hover nor the click on en asks a pair place, and en draws
        at its remembered spot."""
        page = self.view()
        self.cached(page)
        page.evaluate("META.pages_build = ''")
        page.hover(EN_LINK)
        page.click(EN_LINK)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate(SCROLL)), ("en", self.spot))
        self.assertEqual(self.place_requests(), [])

    def test_offline_goes_to_the_remembered_spot(self):
        """The connection lost (two light polls without an answer): a click on en draws it at its remembered spot and
        asks no pair place."""
        page = self.view()
        self.cached(page)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.meta_down = True
        page.evaluate("pollLight()")
        page.evaluate("pollLight()")
        until(page, "offlineNow()")
        page.click(EN_LINK)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate(SCROLL)), ("en", self.spot))
        self.assertEqual(self.place_requests(), [])

    def test_first_draw_timing_is_unchanged(self):
        """A cached switch by a click on en takes no longer to its first frame paired than unpaired: rounds alternate an
        unpaired switch (no pair facts on the entries), a paired one whose answer is still out and a paired one whose
        answer was asked ahead, each from the same scroll of ms; the medians of the paired ones stay within one frame
        (17ms) of the unpaired one's."""
        page = self.view()
        self.cached(page)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("window.__pairs = {ms: docInfo('ms').pair, en: docInfo('en').pair}")
        times = {"unpaired": [], "asking": [], "remembered": []}
        for round_index in range(6):
            for mode in times:
                page.evaluate(
                    "(paired) => {for (const key of ['ms', 'en']) docInfo(key).pair = paired ? window.__pairs[key] "
                    ": undefined; drawDocTabs();}",
                    mode != "unpaired",
                )
                page.evaluate("k => switchDoc(k)", "ms")
                page.wait_for_function("DOC==='ms'")
                page.evaluate("(top) => {document.querySelector('#left').scrollTop = top;}", 20 + 9 * round_index)
                settle(page)
                if mode == "remembered":
                    page.hover(EN_LINK)
                    until(page, MEMO_FITS)
                    settle(page)
                else:
                    page.mouse.move(0, 0)
                page.evaluate(CLICK_TO_FRAME)
                page.click(EN_LINK)
                until(page, "window.__paint!==null")
                paint = page.evaluate("window.__paint")
                self.assertEqual((paint["doc"], paint["page"]), ("en", True), mode)
                if round_index:  # the first round warms up
                    times[mode].append(paint)
                settle(page)
        frame = {mode: statistics.median(p["frame"] for p in got) for mode, got in times.items()}
        handled = {mode: statistics.median(p["handled"] for p in got) for mode, got in times.items()}
        print("first frame median ms", frame, "handlers median ms", handled)
        self.assertLessEqual(frame["asking"] - frame["unpaired"], 17, (frame, handled))
        self.assertLessEqual(frame["remembered"] - frame["unpaired"], 17, (frame, handled))
