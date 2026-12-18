"""The translation pair in the real viewer (docs/handbook/viewer.md §여러 문서 전환): the document entries' pair facts,
read on boot and on each light poll, what a moved pair_rev does, the link switch, and the pair place on the pages (the
reading point, the scroll to an answer's place and the arrival's flash).

PairDocsBase (tests/support/helpers_pair.py) serves ms and en as a linked pair through the route, with canned pair
answers copied from the spec's JSON; the plain BrowserBase run has one document in no pair.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py
"""

import json

from limn.pins.pairing.http import PAIR_STATE_UNREADABLE, PINS_MD_NOT_WRITTEN

from helpers_browser import VIEWPORTS, BrowserBase, settle, until
from helpers_pair import ALICE_BY, PAIR, PairDocsBase, place_answer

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
