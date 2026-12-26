"""The translation pair in the real viewer (docs/handbook/viewer.md §여러 문서 전환): the document entries' pair facts,
read on boot and on each light poll, what a moved pair_rev does, the link switch, the pair place on the pages (the
reading point, the scroll to an answer's place and the arrival's flash), the user tab switch that lands on the pair
place, and the list of the paragraphs whose source is ahead of the translation.

PairDocsBase (tests/support/helpers_pair.py) serves ms and en as a linked pair through the route, with canned pair
answers copied from the spec's JSON; the plain BrowserBase run has one document in no pair.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py
"""

import json
import statistics
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from limn.pins.pairing.http import PAIR_STATE_UNREADABLE, PINS_MD_NOT_WRITTEN

from helpers import add_pin, blank_png, ps
from helpers_access import ALICE, actor
from helpers_browser import VIEWPORTS, BrowserBase, settle, until
from helpers_pair import (
    ALICE_BY,
    BUILD,
    LAG_ROW,
    PAIR,
    PDF_READY,
    SIDES,
    SOURCE_FILE,
    TRANSLATION_FILE,
    PairDocsBase,
    place_answer,
)

# Every request whose path is a pair path.
PAIR_PATH = "/api/pair"
# A control's opacity as drawn.
OPACITY = "b => getComputedStyle(b).opacity"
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

    def test_a_link_switch_made_here_reads_the_pins_at_the_next_poll(self):
        """This tab switches the link off: its answer keeps the new pair_rev on both entries, so the next light poll sees
        no pair_rev move of its own, and still reads the pins once - their pair places moved with the link -; the poll
        after reads none."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.click(ROW_SWITCH)
        until(page, "docInfo('ms').pair.linked === false && docInfo('en').pair.linked === false")
        settle(page)
        pin_reads = []
        page.on("request", lambda r: pin_reads.append(r.url) if "/api/pins?" in r.url else None)
        page.evaluate("pollLight()")
        settle(page)
        self.assertEqual(len(pin_reads), 1, pin_reads)
        page.evaluate("pollLight()")
        settle(page)
        self.assertEqual(len(pin_reads), 1, pin_reads)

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
        until(page, lambda: sum("light=1" in url for url in self.requests) > 1)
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

    def test_a_press_switches_both_documents_at_once(self):
        """A press off answered: the partner's entry reads it too before any poll - the link off, the new pair_rev and who
        switched it, its own role kept - so en shows the switch off at once."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.click(ROW_SWITCH)
        self.pressed_becomes(page, "false")
        partner = page.evaluate("docInfo('en').pair")
        self.assertEqual(
            (partner["doc"], partner["role"], partner["linked"], partner["pair_rev"], partner["by"]),
            ("ms", "translation", False, self.pair["en"]["pair_rev"], ALICE_BY),
        )
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        self.assertEqual(self.state(page)["pressed"], "false")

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
        self.assertEqual(page.eval_on_selector(ROW_SWITCH, OPACITY), "0.65")  # off for good: dimmed as disabled is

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
        self.assertEqual(page.eval_on_selector(ROW_SWITCH, OPACITY), "1")  # held for a while: its look stays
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

    def pointed_page(self):
        """The window and page 1's box, the free area's middle as a fraction of the page's width, and a helper that
        reads the reading point."""
        page = self.desktop()
        box = page.evaluate(
            """() => {const box = document.getElementById('p1').getBoundingClientRect(), area = popoverFreeArea();
              return {left: box.left, top: box.top, width: box.width, height: box.height,
                middle: ((area.left + area.right) / 2 - box.left) / box.width};}"""
        )
        return page, box

    def test_reading_point_stands_where_the_mouse_last_moved_on_a_page(self):
        """A mouse move over a main-pane page puts the reading point there across the page (its height unchanged),
        carrying the free area's middle to ask again at; the point keeps it after the mouse leaves the page, and a move
        off the pages changes nothing. Until then the point stands at the middle and carries none."""
        page, box = self.pointed_page()
        self.assertNotIn("middle", page.evaluate("pairPlaces().readingPoint()"))
        before = page.evaluate("pairPlaces().readingPoint()")
        page.mouse.move(box["left"] + 0.8 * box["width"], box["top"] + 0.2 * box["height"])
        point = page.evaluate("pairPlaces().readingPoint()")
        self.assertAlmostEqual(point["x"], 0.8, delta=0.002)
        self.assertAlmostEqual(point["middle"], box["middle"], places=6)
        self.assertAlmostEqual(point["y"], before["y"], places=6)
        page.mouse.move(box["left"] - 20, 4)
        self.assertAlmostEqual(page.evaluate("pairPlaces().readingPoint()")["x"], 0.8, delta=0.002)

    def test_a_tap_on_a_page_points_and_a_drag_or_a_cancelled_press_does_not(self):
        """A finger's press and lift on a page within 10px is a tap there; one that travels farther is a drag and the
        point stays, as it does for a press the browser cancels (a scroll took it over)."""
        page, box = self.pointed_page()
        press = """([kind, x, y, endX]) => {const target = document.getElementById('p1'),
          event = (type, at) => target.dispatchEvent(new PointerEvent(type, {pointerId: 7, pointerType: 'touch',
            clientX: at, clientY: y, bubbles: true, isPrimary: true}));
          event('pointerdown', x); if (kind === 'cancel') event('pointercancel', x); event('pointerup', endX);
          return pairPlaces().readingPoint().x;}"""
        left, y = box["left"], box["top"] + 0.3 * box["height"]
        tap = page.evaluate(press, ["tap", left + 0.3 * box["width"], y, left + 0.3 * box["width"] + 6])
        self.assertAlmostEqual(tap, (0.3 * box["width"] + 6) / box["width"], delta=0.002)
        drag = page.evaluate(press, ["tap", left + 0.7 * box["width"], y, left + 0.7 * box["width"] + 40])
        self.assertAlmostEqual(drag, tap, places=6)
        cancelled = page.evaluate(press, ["cancel", left + 0.7 * box["width"], y, left + 0.7 * box["width"]])
        self.assertAlmostEqual(cancelled, tap, places=6)

    def test_no_finger_of_a_pinch_is_a_tap(self):
        """Two fingers down together are a pinch, which the viewer zooms itself without the browser cancelling either:
        lifting the still second finger, or the first, leaves the point where the last tap put it. A tap after the pinch
        counts again."""
        page, box = self.pointed_page()
        script = """([steps, y]) => {const target = document.getElementById('p1');
          for (const [type, id, x] of steps) target.dispatchEvent(new PointerEvent(type, {pointerId: id,
            pointerType: 'touch', clientX: x, clientY: y, bubbles: true, isPrimary: id === 1}));
          return pairPlaces().readingPoint().x;}"""
        y = box["top"] + 0.3 * box["height"]

        def at(fraction):
            return box["left"] + fraction * box["width"]

        tap = page.evaluate(script, [[["pointerdown", 1, at(0.7)], ["pointerup", 1, at(0.7)]], y])
        self.assertAlmostEqual(tap, 0.7, delta=0.002)
        second_lifted = [
            ["pointerdown", 1, at(0.6)],
            ["pointerdown", 2, at(0.2)],
            ["pointerup", 2, at(0.2)],
            ["pointerup", 1, at(0.6)],
        ]
        self.assertAlmostEqual(page.evaluate(script, [second_lifted, y]), tap, places=6)
        first_lifted = [
            ["pointerdown", 1, at(0.3)],
            ["pointerdown", 2, at(0.8)],
            ["pointerup", 1, at(0.3)],
            ["pointerup", 2, at(0.8)],
        ]
        self.assertAlmostEqual(page.evaluate(script, [first_lifted, y]), tap, places=6)
        again = page.evaluate(script, [[["pointerdown", 1, at(0.4)], ["pointerup", 1, at(0.4)]], y])
        self.assertAlmostEqual(again, 0.4, delta=0.002)

    def test_a_pen_tap_counts_beside_a_resting_finger_and_a_lost_lift_blocks_nothing(self):
        """A pen is the primary pointer of its own type: its tap counts while a finger rests, and the finger's lift after
        it is no tap. A press whose lift the page never heard of, a pen's or a finger's, leaves the next tap counting."""
        page, box = self.pointed_page()
        script = """([steps, y]) => {const target = document.getElementById('p1');
          for (const [type, id, x, kind] of steps) target.dispatchEvent(new PointerEvent(type, {pointerId: id,
            pointerType: kind, clientX: x, clientY: y, bubbles: true, isPrimary: true}));
          return pairPlaces().readingPoint().x;}"""
        y = box["top"] + 0.3 * box["height"]

        def at(fraction):
            return box["left"] + fraction * box["width"]

        pen_beside_finger = [
            ["pointerdown", 1, at(0.6), "touch"],
            ["pointerdown", 2, at(0.2), "pen"],
            ["pointerup", 2, at(0.2), "pen"],
            ["pointerup", 1, at(0.6), "touch"],
        ]
        self.assertAlmostEqual(page.evaluate(script, [pen_beside_finger, y]), 0.2, delta=0.002)
        pen_lift_lost = [["pointerdown", 3, at(0.5), "pen"], ["pointerdown", 4, at(0.4), "touch"]]
        pen_lift_lost.append(["pointerup", 4, at(0.4), "touch"])
        self.assertAlmostEqual(page.evaluate(script, [pen_lift_lost, y]), 0.4, delta=0.002)
        finger_lift_lost = [["pointerdown", 5, at(0.3), "touch"], ["pointerdown", 6, at(0.45), "touch"]]
        finger_lift_lost.append(["pointerup", 6, at(0.45), "touch"])
        self.assertAlmostEqual(page.evaluate(script, [finger_lift_lost, y]), 0.45, delta=0.002)

    def test_the_focus_on_a_page_points_at_its_centre(self):
        """An element on a page that takes the focus puts the point at its centre across the page."""
        page, _box = self.pointed_page()
        got = page.evaluate(
            """() => {const target = document.getElementById('p1'), button = document.createElement('button');
              button.style.cssText = 'position:absolute;left:20%;top:30%;width:10px;height:10px';
              target.appendChild(button); button.focus();
              const box = target.getBoundingClientRect(), own = button.getBoundingClientRect(),
                x = pairPlaces().readingPoint().x;
              button.remove(); return {x, centre: ((own.left + own.right) / 2 - box.left) / box.width};}"""
        )
        self.assertAlmostEqual(got["x"], got["centre"], places=6)
        self.assertAlmostEqual(got["x"], 0.2, delta=0.02)

    def test_a_place_pointed_out_of_the_free_area_reads_at_the_middle(self):
        """A pointed x that the page's zoom carries out of the free area leaves the point at the area's middle, with no
        middle to ask again at."""
        page, box = self.pointed_page()
        page.mouse.move(box["left"] + 0.8 * box["width"], box["top"] + 0.2 * box["height"])
        point = page.evaluate(
            """() => {const target = document.getElementById('p1'), area = popoverFreeArea();
              target.style.transform = 'scale(3)'; const point = pairPlaces().readingPoint(),
                box = target.getBoundingClientRect();
              target.style.transform = '';
              return {...point, expected: ((area.left + area.right) / 2 - box.left) / box.width};}"""
        )
        self.assertAlmostEqual(point["x"], point["expected"], places=6)
        self.assertNotIn("middle", point)

    def test_no_point_while_the_changes_view_covers_the_pages(self):
        """The changes view open: the pages are hidden (no box), so no point is read rather than one of NaN fractions."""
        page = self.desktop()
        page.click("#view-revisions")
        page.wait_for_function("document.body.classList.contains('revision-open')")
        self.assertEqual(page.evaluate("document.getElementById('p1').getBoundingClientRect().height"), 0)
        self.assertIsNone(page.evaluate("pairPlaces().readingPoint()"))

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

    def boxes_after(self, page, ms):
        """The flashing boxes there are `ms` after now on the page's own clock and in the frame after that, so a page that
        stands still for a while has the boxes and this wait stand still together."""
        return page.evaluate(
            "(ms) => new Promise(done => setTimeout(() => requestAnimationFrame(() => requestAnimationFrame("
            "() => done((%s)()))), ms))" % FLASH_BOXES,
            ms,
        )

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
        self.assertEqual(self.boxes_after(page, 1500), [])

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
        self.assertEqual(self.boxes_after(page, 1500), [])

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
# Where a fraction y down page n stands under the PDF pane's top (px), for [n, y].
STANDS_ON = """([n, y]) => {const box = document.getElementById('p' + n).getBoundingClientRect();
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
# Records, for the next click: the document on screen and whether its page 1 stands at the first frame after its handlers.
# Once that frame is drawn (a message posted in it is handled after its layout and paint) the page stops in the debugger.
CLICK_TO_FRAME = """() => {window.__paint = null;
  window.addEventListener('click', () => requestAnimationFrame(() => {
    const seen = {doc: DOC, page: !!document.getElementById('p1')}, drawn = new MessageChannel();
    drawn.port1.onmessage = () => { window.__paint = seen; debugger; }; drawn.port2.postMessage(0);
  }), {once: true});}"""

# A card's [짝 자리 보기] by its pin's id, and how far under the PDF pane's top the reading depth stands (px): a third of
# the free area's height down.
PAIR_BUTTON = '#list .pin[data-id="%d"] [data-act=pair-place]'
READING_DEPTH = """(() => {const area = popoverFreeArea();
  return area.top + (area.bottom - area.top) / 3 - document.querySelector('#left').getBoundingClientRect().top;})()"""


class PairCard(PairDocsBase):
    """A card's [짝 자리 보기] (spec §9 핀 카드): shown on a pin the server gave a pair place, a press asks where the pin's
    own lines stand in the partner (a line request, the button busy meanwhile) and shows the partner there - the pair
    place at the reading depth and flashed. An answer with no place still switches and says why, an answer after the
    person moved on moves nothing, and the button cannot be pressed while the connection is lost."""

    def pin(self, doc="ms"):
        """A line pin of doc on its side of the canned paragraph pair (SIDES), whose pair place - the partner's side -
        GET /api/pins carries (self.pin_pairs); its id."""
        partner = str(self.pair[doc]["doc"])
        side = SIDES[doc]["ranges"][0]
        pin = add_pin(
            {
                "doc": doc,
                "file": str(ps.APP.C.src / side["file"]),
                "lo": side["lo"],
                "hi": side["hi"],
                "page": 1,
                "note": "n",
            },
            actor(ALICE),
        )
        pin_id = pin.record["id"]
        self.pin_pairs[pin_id] = {
            "doc": partner,
            "ranges": SIDES[partner]["ranges"],
            "level": "block",
            "how": "tokens",
        }
        return pin_id

    def place_requests(self):
        """The GET /api/pair-place requests answered so far, each as its parsed query."""
        return [parse_qs(urlparse(path).query) for path in self.pair_requests if path.startswith("/api/pair-place")]

    def asked_lines(self, page, pin_id):
        """The line request a press on pin pin_id's card makes: its document, the pin's file as the pin list gives it and
        its lines."""
        pin = page.evaluate("id => findAnyPin(id)", pin_id)
        return {"doc": [pin["doc"]], "file": [pin["file"]], "lo": [str(pin["lo"])], "hi": [str(pin["hi"])]}

    def lands(self, page, y):
        """Wait until y down page 1 of the document on screen stands at the reading depth, within 2px."""
        until(page, lambda: abs(page.evaluate(STANDS, y) - page.evaluate(READING_DEPTH)) <= 2)

    def test_press_switches_and_flashes_the_range(self):
        """A press on ms's card: the button is busy while the line request of the pin's own lines is out (no point is
        sent) and ms stays; then en shows with its paragraph's first line at the reading depth and its box flashing."""
        pin_id = self.pin()
        page = self.view()
        button = PAIR_BUTTON % pin_id
        self.assertEqual(page.locator(button).get_attribute("aria-label"), "짝 자리 보기")
        release = self.hold(page, PLACE_GLOB)
        page.click(button)
        busy = "document.querySelector(%s).getAttribute('aria-busy')" % json.dumps(button)
        self.assertEqual(page.evaluate(busy), "true")
        self.assertEqual(page.evaluate("DOC"), "ms")
        release()
        page.wait_for_function("DOC==='en'")
        self.assertEqual(
            page.evaluate(FLASH_BOXES), [{"page": "p1", "flash": True, "place": ["10%", "62%", "80%", "3%"]}]
        )
        self.lands(page, SIDES["en"]["y"])
        self.assertEqual(self.place_requests(), [self.asked_lines(page, pin_id)])

    def test_walking_all_documents_keeps_the_list_and_lands_on_the_selected_pin(self):
        """The all-documents list is a stable route across manuscripts, even when the second switch is cached."""
        first, second = self.pin("ms"), self.pin("en")
        page = self.view(dev={"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True})
        page.locator("#btn-side").tap()
        page.locator("#all-docs").tap()
        page.locator(f'.pin[data-id="{second}"] .go-all').tap()
        for doc, current, other in (("en", second, first), ("ms", first, second), ("en", second, None)):
            page.wait_for_function("doc=>DOC===doc", arg=doc)
            settle(page)
            self.assertTrue(page.evaluate("SIDE_OPEN && SHOW_ALL"))
            self.assertEqual(page.locator('.pin.card[aria-current="true"]').get_attribute("data-id"), str(current))
            self.assertEqual(
                page.locator(".pin-walk [role=status]").inner_text(), "1 / 2" if current == second else "2 / 2"
            )
            if other is not None:
                page.locator(f'.pin-walk button[data-id="{other}"]').tap()

    def test_a_card_of_the_partner_on_screen_places_without_a_switch(self):
        """The list of every document shows en's pin on ms: its press stays on ms - no switch - and brings ms's
        paragraph to the reading depth, flashing it."""
        pin_id = self.pin("en")
        page = self.view()
        page.click("#all-docs")
        button = PAIR_BUTTON % pin_id
        page.wait_for_selector(button)
        switches = page.evaluate("SWITCHSEQ")
        page.click(button)
        until(page, "%s > 0" % FLASHING)
        self.assertEqual(page.evaluate(FLASH_BOXES)[0]["place"], ["10%", "29%", "80%", "3%"])
        self.lands(page, SIDES["ms"]["y"])
        self.assertEqual((page.evaluate("DOC"), page.evaluate("SWITCHSEQ")), ("ms", switches))
        self.assertEqual(self.place_requests(), [self.asked_lines(page, pin_id)])

    def test_a_late_answer_after_moving_on_is_dropped(self):
        """ms -> en -> ms while the answer is held: it neither switches nor moves ms, and says nothing."""
        pin_id = self.pin()
        page = self.view()
        release = self.hold(page, PLACE_GLOB)
        page.click(PAIR_BUTTON % pin_id)
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'")
        scroll = page.evaluate(SCROLL)
        release()
        page.wait_for_timeout(400)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate(SCROLL)), ("ms", scroll))
        self.assertEqual((page.evaluate(FLASHING), page.evaluate(ARRIVAL_SAYS)), (0, None))

    def test_a_later_lag_row_press_drops_the_answer(self):
        """A press on ms's card with its answer held, then a lag row's press that places on ms at once: the later press is
        the one that counts, so the card's late answer neither switches to en nor moves ms."""
        pin_id = self.pin()
        page = self.view()
        release = self.hold(page, PLACE_GLOB)
        page.click(PAIR_BUTTON % pin_id)
        page.click(FIRST_GO)
        until(page, "%s > 0" % FLASHING)
        self.lands(page, SIDES["ms"]["y"])
        release()
        page.wait_for_timeout(400)
        settle(page)
        self.assertEqual(page.evaluate("DOC"), "ms")
        self.lands(page, SIDES["ms"]["y"])
        self.assertEqual(len(self.place_requests()), 2)

    def test_a_redrawn_button_asks_once(self):
        """A press with its answer held, then the pin list drawn again (the button made anew, not busy): a press on the
        new button asks nothing more, and the one answer switches to en."""
        pin_id = self.pin()
        page = self.view()
        button = PAIR_BUTTON % pin_id
        release = self.hold(page, PLACE_GLOB)
        page.click(button)
        page.evaluate("s => {document.querySelector(s).__old = true; drawPins();}", button)
        self.assertEqual(
            page.evaluate("s => (b => [!!b.__old, b.getAttribute('aria-busy')])(document.querySelector(s))", button),
            [False, None],
        )
        page.click(button)
        page.wait_for_timeout(200)
        release()
        page.wait_for_function("DOC==='en'")
        self.lands(page, SIDES["en"]["y"])
        settle(page)
        self.assertEqual(self.place_requests(), [self.asked_lines(page, pin_id)])

    def test_a_press_back_on_a_pin_still_out_asks_once_and_lands(self):
        """Pin A pressed, pin B pressed, then A again while both answers are held: A is asked once, and A's answer, the
        latest press's, switches to en; B's answer after it moves nothing."""
        first = self.pin()
        side = SIDES["ms"]["ranges"][0]
        second = add_pin(
            {"doc": "ms", "file": str(ps.APP.C.src / side["file"]), "lo": 6, "hi": 6, "page": 1, "note": "m"},
            actor(ALICE),
        ).record["id"]
        self.pin_pairs[second] = dict(self.pin_pairs[first])
        page = self.view()
        release_first = self.hold(page, lambda url: "/api/pair-place" in url and "lo=5" in url)
        release_second = self.hold(page, lambda url: "/api/pair-place" in url and "lo=6" in url)
        page.click(PAIR_BUTTON % first)
        page.click(PAIR_BUTTON % second)
        page.click(PAIR_BUTTON % first)
        page.wait_for_timeout(200)
        release_first()
        page.wait_for_function("DOC==='en'")
        self.lands(page, SIDES["en"]["y"])
        switches = page.evaluate("SWITCHSEQ")
        release_second()
        page.wait_for_timeout(400)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate("SWITCHSEQ")), ("en", switches))
        asked = [query["lo"] for query in self.place_requests()]
        self.assertEqual(sorted(asked), [["5"], ["6"]])

    def test_none_and_place_error_switch_and_say_why(self):
        """An answer with no place (level none) and one whose place is not in en's build (to.place_error) each still
        switch to en, at its remembered spot with no flash, and the status line says why."""
        pin_id = self.pin()
        self.place = {"pair": "en", "linked": True, "level": "none", "reason": "no_text_here"}
        page = self.view()
        page.click(PAIR_BUTTON % pin_id)
        page.wait_for_function("DOC==='en'")
        until(page, "LINE.some(n => n.source === 'pair-arrival')")
        self.assertEqual(page.evaluate(ARRIVAL_SAYS), ["이 자리에서 본문 줄을 찾지 못했습니다", "info"])
        self.assertEqual(page.evaluate(FLASHING), 0)
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'")
        settle(page)
        self.place = place_answer("ms", self.pair["ms"])
        self.place["to"] = {"ranges": SIDES["en"]["ranges"], "place_error": "not_in_build"}
        page.click(PAIR_BUTTON % pin_id)
        page.wait_for_function("DOC==='en'")
        until(page, lambda: page.evaluate(ARRIVAL_SAYS)[0] == "짝 자리가 빌드에 없어 기억한 자리로 왔습니다")
        self.assertEqual(page.evaluate(FLASHING), 0)

    def test_offline_cannot_press(self):
        """Two light polls without an answer: the button reads aria-disabled and a press asks nothing and stays; the next
        answered poll lets it be pressed again."""
        pin_id = self.pin()
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        button = PAIR_BUTTON % pin_id
        disabled = "document.querySelector(%s).getAttribute('aria-disabled')" % json.dumps(button)
        self.assertIsNone(page.evaluate(disabled))
        self.meta_down = True
        page.evaluate("pollLight()")
        page.evaluate("pollLight()")
        until(page, "offlineNow()")
        self.assertEqual(page.evaluate(disabled), "true")
        page.click(button, force=True)
        settle(page)
        self.assertEqual((self.place_requests(), page.evaluate("DOC")), ([], "ms"))
        self.meta_down = False
        page.evaluate("pollLight()")
        until(page, "!offlineNow()")
        self.assertIsNone(page.evaluate(disabled))

    def test_link_off_shows_no_button(self):
        """The server sends no pair place (the link off): the pin's card has no [짝 자리 보기]."""
        pin_id = self.pin()
        self.pin_pairs.clear()
        page = self.view()
        self.assertEqual(page.locator('#list .pin[data-id="%d"]' % pin_id).count(), 1)
        self.assertEqual(page.locator("[data-act=pair-place]").count(), 0)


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
            page.click("#btn-settings")
            page.click("#more-groups [data-group=view]")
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
                head_off: c(b) - c(document.querySelector('#split-close'))};}"""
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

    def test_a_float_that_fits_the_side_pane_is_seen_whole(self):
        """A figure that would run past the side pane's foot from a third down it stands 8px over that foot instead, all
        of it in the pane."""
        page = self.opened()
        page.evaluate("zoomSidePages(4)")
        settle(page)
        room, height = page.evaluate(
            "[document.querySelector('#split-body').clientHeight, document.querySelector('.sp-pg').offsetHeight]"
        )
        tall = room * 0.8 / height
        self.assertLess(0.2 + tall, 0.8, "the page must go on under the figure")
        self.place = place_answer("ms", self.pair["ms"])
        self.place["to"].update(y=0.2, boxes=[{"page": 1, "frac": [0.1, 0.2, 0.8, tall]}])
        page.click(SIDE_PAIR)
        until(page, "%s > 0" % SIDE_FLASHING)
        self.assertLessEqual(abs(page.evaluate(SIDE_STANDS, 0.2 + tall) - (room - 8)), 2)
        self.assertGreater(page.evaluate(SIDE_STANDS, 0.2), 0)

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

    def test_a_press_after_the_side_document_changed_asks_for_itself(self):
        """The first press's answer is still out when another document is chosen in the head and the partner again: that
        answer will be dropped, so a new press asks its own and moves the side pane. The late answer changes nothing."""
        page = self.opened()
        release = self.hold(page, PLACE_GLOB)
        page.click(SIDE_PAIR)
        until(page, "document.querySelector('#split-pair').getAttribute('aria-busy') === 'true'")
        for doc in ("nt", "en"):
            page.select_option("#split-doc", doc)
            page.wait_for_function(
                "doc => SPLIT.doc === doc && SPLIT.meta && !!document.querySelector('#split-body .sp-pg img')", arg=doc
            )
        page.click(SIDE_PAIR)
        until(page, "%s > 0" % SIDE_FLASHING)
        side_scroll = page.evaluate(SIDE_SCROLL)
        release()
        settle(page)
        self.assertEqual(page.evaluate(SIDE_SCROLL), side_scroll)
        self.assertEqual(len(self.place_requests()), 2)
        self.assertIsNone(self.side(page)["busy"])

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
                        "['#split-pair', '#split-close'].map(s => document.querySelector(s).getBoundingClientRect().width)"
                    )
                    self.assertEqual(widths[0], widths[1], widths)

    def test_a_name_longer_than_the_widest_chooser_keeps_the_zoom(self):
        """A side document's name longer than the chooser at its widest (its max-width), with the outline opened again
        beside the two panes: [짝 자리로] gives up its words, which widens the chooser to that width, and [−][+] stay,
        since their going would not widen it more."""
        page = self.opened()
        page.click("#nav-toc-toggle")
        settle(page)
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

    def turn_clock(self, page, ms):
        """Put the page's clock (performance.now) ms on and stop it there: what the page takes for the time an answer took
        is this, however busy the machine is."""
        page.evaluate("ms => {const at = performance.now() + ms; performance.now = () => at;}", ms)

    def cached(self, page):
        """en read (its meta cached) and ms back on screen, by switches that ask nothing, settled; self.spot is the scroll
        en's remembered spot draws at (the top of its page 1), the requests logged so far are forgotten, and every answer
        from here on comes in no time (turn_clock)."""
        spots = []
        for doc in ("en", "ms", "en", "ms"):
            page.evaluate("k => switchDoc(k)", doc)
            page.wait_for_function("DOC===%s" % json.dumps(doc))
            settle(page)
            spots.append(page.evaluate(SCROLL))
        self.spot = spots[2]
        self.assertGreater(self.spot, 0)
        self.pair_requests.clear()
        self.turn_clock(page, 0)

    def rest(self, page):
        """Wait until the answers sent for are in, by the stopped clock, then settle the page while its clock runs: what waits
        for a pause of the reader (reading the printed references) would never see one. The clock stands again after it."""
        page.wait_for_function("window.__limnIdle.fetches === 0")
        page.evaluate("delete performance.now")
        settle(page)
        self.turn_clock(page, 0)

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
        self.rest(page)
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

    def test_a_float_carried_to_a_later_page_lands_on_its_box(self):
        """A float the build carried to en's page 2: the answer's page and y stay at page 1's top (where its first
        line's record is, spec §4) and its one box is on page 2. The arrival stands that box's top - not page 1's top -
        at the leaving block's height, and flashes it."""
        (Path(ps.APP.docs[1].dir) / BUILD / "page-2.png").write_bytes(blank_png(1275, 1650))
        self.place = place_answer("ms", self.pair["ms"])
        self.place["to"].update(page=1, y=0.0, boxes=[{"page": 2, "frac": [0.1, 0.3, 0.8, 0.2]}])
        page = self.view()
        self.cached(page)
        depth = self.pair_depth(page)
        page.click(EN_LINK)
        until(page, "%s > 0" % FLASHING)
        until(page, lambda: abs(page.evaluate(STANDS_ON, [2, 0.3]) - depth) <= 2)

    def test_a_float_that_fits_is_seen_whole(self):
        """A figure 0.35 of the page tall whose top would stand 100px over the pane when put at the leaving block's
        height, and one that would run past its foot: each lands whole inside the free PDF area, 8px from the edge it
        would have crossed. One taller than the area keeps the leaving block's height."""
        page = self.view()
        self.cached(page)
        spans = """([number, top, tall]) => {const box = document.getElementById('p' + number).getBoundingClientRect(),
          area = popoverFreeArea(); return [box.top + top * box.height - area.top,
            area.bottom - box.top - (top + tall) * box.height];}"""
        point = page.evaluate("pairPlaces().readingPoint()")
        height, room = page.evaluate("[document.getElementById('p1').offsetHeight, popoverFreeArea()]")
        fits = (room["bottom"] - room["top"]) * 0.8 / height
        over = point["y"] - (point["depth"] + 100) / height
        for name, leaving_y, tall, edge in (("above", over, fits, 0), ("below", point["y"], fits, 1)):
            with self.subTest(name):
                self.place = place_answer("ms", self.pair["ms"])
                self.place["from"].update(y=leaving_y, boxes=[])
                self.place["to"].update(y=0.3, boxes=[{"page": 1, "frac": [0.1, 0.3, 0.8, tall]}])
                page.evaluate("forgetPlace()")
                page.click(EN_LINK)
                until(page, "%s > 0" % FLASHING)
                until(page, lambda tall=tall, edge=edge: abs(page.evaluate(spans, [1, 0.3, tall])[edge] - 8) <= 2)
                self.assertGreaterEqual(min(page.evaluate(spans, [1, 0.3, tall])), 6)
                page.evaluate("switchDoc('ms')")
                page.wait_for_function("DOC==='ms'")
                self.rest(page)
        self.place["to"].update(boxes=[{"page": 1, "frac": [0.1, 0.3, 0.8, fits * 1.3]}])
        self.place["from"].update(y=point["y"])
        page.evaluate("forgetPlace()")
        page.click(EN_LINK)
        until(page, "%s > 0" % FLASHING)
        until(page, lambda: abs(page.evaluate(STANDS, 0.3) - point["depth"]) <= 2)

    def test_an_answer_after_250ms_is_dropped(self):
        """The answer comes 251ms after it was asked for: en stays at its remembered spot, with no flash."""
        page = self.view()
        self.cached(page)
        release = self.hold(page, PLACE_GLOB)
        page.click(EN_LINK)
        until(page, lambda: page.evaluate("PLACE_ASKING !== null"))
        self.turn_clock(page, 251)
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

    def test_a_scroll_while_an_uncached_document_loads_drops_the_answer(self):
        """en never read (its meta not cached) and its meta held while a wheel turns: the answer, come at once, waits for
        en's draw and then no longer moves the view - the wheel came after the switch started."""
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        depth = self.pair_depth(page)
        release = self.hold(page, lambda url: "/api/meta?" in url and "doc=en" in url and "light=1" not in url)
        page.click(EN_LINK)
        until(page, lambda: len(self.place_requests()) == 1)
        page.evaluate(
            "window.__wheeled = false; addEventListener('wheel', () => { window.__wheeled = true; }, {once: true})"
        )
        page.mouse.wheel(0, 40)
        until(page, "window.__wheeled")
        self.assertEqual(page.evaluate("DOC"), "ms")
        release()
        page.wait_for_function("DOC==='en'")
        page.wait_for_function(PDF_READY)
        scroll = page.evaluate(SCROLL)
        self.stays(page, scroll)
        self.assertGreater(abs(page.evaluate(STANDS, SIDES["en"]["y"]) - depth), 2)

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
        self.rest(page)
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
        page.evaluate("delete performance.now")  # it goes on: the page waits until the reader has rested for a while
        self.rest(page)
        page.keyboard.press("Alt+Digit3")
        page.wait_for_function("DOC==='nt'")
        self.rest(page)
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
        self.rest(page)
        self.assertEqual(self.place_requests(), [])

    def test_the_address_does_not_ask_for_a_pair_place(self):
        """An address naming en (#doc=en) switches to en and asks no pair place."""
        page = self.view()
        self.cached(page)
        page.evaluate("location.hash = '#doc=en'")
        page.wait_for_function("DOC==='en'")
        self.rest(page)
        self.assertEqual(self.place_requests(), [])

    def test_link_off_switches_as_today(self):
        """The link off: a click on en draws it at its remembered spot and asks no pair place."""
        self.switch_link(False, None)
        page = self.view()
        self.cached(page)
        page.click(EN_LINK)
        self.rest(page)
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
        self.rest(page)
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
        self.rest(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate(SCROLL)), ("en", self.spot))
        self.assertEqual(self.place_requests(), [])

    def test_first_draw_timing_is_unchanged(self):
        """A cached switch by a click on en shows it in the first frame after the click, and takes no more work to that
        frame paired than unpaired. A paired switch whose answer is still out and one whose answer a pointer on the link
        asked ahead are each held against an unpaired switch (no pair facts on the entries) from the same scroll of ms,
        with the pointer where the paired one's was. The work is the CPU time of the page's main thread from before the
        click until the frame is drawn, where the page stops until it is read, and the medians of the paired ones stay
        within one frame (17ms) of theirs. A clock would also count the wait for a busy machine's cores, which alone was
        more than a frame."""
        page = self.view()
        self.cached(page)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("window.__pairs = {ms: docInfo('ms').pair, en: docInfo('en').pair}")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Performance.enable", {"timeDomain": "threadTicks"})

        def cpu_ms():
            """The CPU time the page's main thread has used so far (ms)."""
            metrics = cdp.send("Performance.getMetrics")["metrics"]
            return next(m["value"] for m in metrics if m["name"] == "TaskDuration") * 1000

        frames = []  # the CPU time used at each first frame drawn

        def frame_drawn(_):
            """Read the CPU time while the page stands in the debugger, then let it go on."""
            frames.append(cpu_ms())
            cdp.send("Debugger.resume")

        cdp.on("Debugger.paused", frame_drawn)
        cdp.send("Debugger.enable")
        # Each paired switch after the unpaired one it is held against: whether it is paired and hovered first.
        modes = {
            "unpaired": (False, False),
            "asking": (True, False),
            "unpaired, hovered": (False, True),
            "remembered": (True, True),
        }
        work = {mode: [] for mode in modes}
        for round_index in range(6):
            for mode, (paired, hovered) in modes.items():
                page.evaluate(
                    "(paired) => {for (const key of ['ms', 'en']) docInfo(key).pair = paired ? window.__pairs[key] "
                    ": undefined; drawDocTabs();}",
                    paired,
                )
                page.mouse.move(0, 0)
                page.evaluate("k => switchDoc(k)", "ms")
                page.wait_for_function("DOC==='ms'")
                page.evaluate("(top) => {document.querySelector('#left').scrollTop = top;}", 20 + 9 * round_index)
                self.rest(page)
                if hovered:
                    page.hover(EN_LINK)
                    if paired:
                        until(page, MEMO_FITS)
                    self.rest(page)
                # The one switch that asks at the click gets its answer only after the frame was read.
                release = self.hold(page, PLACE_GLOB) if paired and not hovered else None
                page.evaluate(CLICK_TO_FRAME)
                frames.clear()
                before = cpu_ms()
                page.click(EN_LINK)
                until(page, lambda: frames)
                self.assertEqual(page.evaluate("window.__paint"), {"doc": "en", "page": True}, mode)
                if round_index:  # the first round warms up
                    work[mode].append(frames[0] - before)
                if release:
                    release()
                self.rest(page)
        median = {mode: round(statistics.median(got), 1) for mode, got in work.items()}
        print("first frame median CPU ms", median)
        self.assertLessEqual(median["asking"] - median["unpaired"], 17, median)
        self.assertLessEqual(median["remembered"] - median["unpaired, hovered"], 17, median)


# What the lag section shows: whether it is shown, its head's name, count, words beside it (#lag-say), whether it is open
# and holds a '새 N' badge, whether [더 읽기] is shown, and each row's title, reason, date, level word and pair button.
LAG_SAYS = """() => {const section = document.querySelector('#sec-lag'), toggle = document.querySelector('#lag-toggle'),
  say = document.querySelector('#lag-say'), more = document.querySelector('#lag-more'), count = toggle.querySelector('.sec-n');
  const text = (row, selector) => (e => e ? e.textContent.trim() : null)(row.querySelector(selector));
  return {shown: !section.hidden && section.getClientRects().length > 0,
    name: toggle.querySelector('.sec-name').firstChild.textContent.trim(), count: count ? count.textContent : null,
    say: say.hidden ? null : say.textContent, open: toggle.getAttribute('aria-expanded'),
    body: !document.querySelector('#lag-body').hidden, fresh: !!section.querySelector('.sec-new'), more: !more.hidden,
    rows: [...document.querySelectorAll('#lag-rows>.lag-row')].map(row => ({title: text(row, '.lag-title'),
      why: text(row, '.lag-why'), date: text(row, '.lag-date'), level: text(row, '.lag-level'),
      pair: text(row, '[data-act=lag-pair]')}))};}"""
# Every shown button of the lag section's rows and [더 읽기], with whether it can be pressed (its aria-disabled).
LAG_BUTTONS = """() => [...document.querySelectorAll('#lag-rows button, #lag-more')].filter(b => !b.hidden)
  .map(b => [b.dataset.act, b.getAttribute('aria-disabled')])"""
# The spec's example row (spec §8).
SPEC_ROW = {
    "why": "changed",
    "level": "block",
    "source": {"ranges": [{"file": "manuscript/1st/paper_kr.tex", "lo": 48, "hi": 48}], "head": "응답계수를 이용한 …"},
    "translation": {"ranges": [{"file": "manuscript/1st/paper_en.tex", "lo": 47, "hi": 47}]},
    "since": {"commit": "a1b2c3d", "at": "2026-12-11T09:30:12+09:00"},
}
# The first row's press and its [짝 자리 보기].
FIRST_GO = "#lag-rows [data-act=lag-go]"
FIRST_PAIR = "#lag-rows [data-act=lag-pair]"


def lag_rows(count, head="Row"):
    """count rows like LAG_ROW, row i on source line i + 1 with the head '<head> i'."""
    rows = []
    for index in range(count):
        row = json.loads(json.dumps(LAG_ROW))
        row["source"]["ranges"][0].update(lo=index + 1, hi=index + 1)
        row["source"]["head"] = "%s %d" % (head, index)
        rows.append(row)
    return rows


class PairLag(PairDocsBase):
    """The section of the paragraphs whose source is ahead of the translation (docs/handbook/viewer.md §목록 구획): shown on
    both documents of a linked pair while its list is being computed, cannot be, or has rows; its head the count or why
    there is none; its rows read a page at a time, again from the start when pair_rev moves; a row goes to the source
    paragraph and its [짝 자리 보기] to the translation's; nothing can be pressed while the connection is lost."""

    def lag_reads(self):
        """The GET /api/pair requests answered so far, by their query."""
        return [parse_qs(urlparse(path).query) for path in self.pair_requests if path.startswith("/api/pair?")]

    def place_requests(self):
        """The GET /api/pair-place requests answered so far, by their query."""
        return [parse_qs(urlparse(path).query) for path in self.pair_requests if path.startswith("/api/pair-place")]

    def move_list(self, rows):
        """The lag list changed elsewhere: rows are its rows now, and both entries carry its count and a new pair_rev."""
        self.lag_rows = rows
        revision = "%012x" % (int(str(self.pair["ms"]["pair_rev"]), 16) + 1)
        for facts in self.pair.values():
            facts.update(pair_rev=revision, lag_state="ready", lag_n=len(rows))

    def set_state(self, state):
        """Both entries' list state is state, with no count."""
        for facts in self.pair.values():
            facts.update(lag_state=state, lag_n=None)

    def count_rows(self, count):
        """Both entries count count rows."""
        for facts in self.pair.values():
            facts.update(lag_n=count)

    def poll(self, page):
        """One light poll (the timer's own stopped), settled."""
        page.evaluate("clearInterval(LIGHT_TIMER)")
        page.evaluate("pollLight()")
        settle(page)

    def lands(self, page, y):
        """Wait until y down page 1 stands at the reading depth (pairPlaces().readingDepth()), within 2px."""
        until(page, lambda: abs(page.evaluate(STANDS, y) - page.evaluate("pairPlaces().readingDepth()")) <= 2)

    def test_no_section_when_off_or_empty(self):
        """The link off, then on with a ready list of no rows: no section, and the list is never read."""
        self.switch_link(False, None)
        page = self.view()
        self.assertFalse(page.evaluate(LAG_SAYS)["shown"])
        self.switch_link(True, None)
        self.count_rows(0)
        page = self.view()
        self.assertFalse(page.evaluate(LAG_SAYS)["shown"])
        self.assertEqual(self.lag_reads(), [])

    def test_a_failed_first_read_is_read_again_by_the_next_poll(self):
        """The first GET /api/pair gets no answer: the section shows no row, and the next light poll - the pair_rev not
        moved - reads the list again and shows its row; the poll after reads nothing more."""
        answer_pair, failed = self.answer_pair, []

        def first_fails(route):
            if urlparse(route.request.url).path == "/api/pair" and not failed:
                failed.append(route.request.url)
                return route.abort("connectionreset")
            return answer_pair(route)

        self.answer_pair = first_fails
        page = self.view()
        until(page, lambda: len(failed) == 1)
        settle(page)
        self.assertEqual(page.evaluate(LAG_SAYS)["rows"], [])
        self.poll(page)
        until(page, lambda: len(page.evaluate(LAG_SAYS)["rows"]) == 1)
        reads = len(self.lag_reads())
        self.poll(page)
        self.assertEqual(len(self.lag_reads()), reads)

    def test_pending_head_says_computing(self):
        """A list being computed: the head says so beside the name, with no count and no row."""
        self.set_state("pending")
        state = self.view().evaluate(LAG_SAYS)
        self.assertEqual(
            (state["shown"], state["name"], state["count"], state["say"], state["rows"]),
            (True, "원문이 앞선 문단", None, "계산 중", []),
        )

    def test_unavailable_head_says_why(self):
        """A list that cannot be computed: the head says why (the answer's lag_error), with no count."""
        self.set_state("unavailable")
        self.lag_error = "git_failed"
        state = self.view().evaluate(LAG_SAYS)
        self.assertEqual(
            (state["shown"], state["count"], state["say"], state["rows"]),
            (True, None, "확인 불가(git 이력을 읽지 못함)", []),
        )

    def test_rows_show_head_reason_and_date(self):
        """The spec's example row: its source head, its reason, its translation side's day and [짝 자리 보기]; the head
        counts the list; the first page was asked of the document on screen from offset 0, 200 rows long."""
        self.lag_rows = [SPEC_ROW]
        state = self.view().evaluate(LAG_SAYS)
        self.assertEqual((state["shown"], state["count"], state["say"], state["more"]), (True, "1", None, False))
        self.assertEqual(
            state["rows"],
            [
                {
                    "title": "응답계수를 이용한 …",
                    "why": "원문 바뀜",
                    "date": "2026-12-11",
                    "level": None,
                    "pair": "짝 자리 보기",
                }
            ],
        )
        self.assertEqual(self.lag_reads(), [{"doc": ["ms"], "offset": ["0"], "limit": ["200"]}])

    def test_level_words_and_a_row_without_a_head(self):
        """A group row says 구간 and a section row 절; a row not committed yet says so; a row whose source side is empty
        (no head) is titled by where the source stands, the line it follows; the rows keep the server's order."""
        group = {**SPEC_ROW, "why": "untranslated", "level": "group", "since": None}
        section = {**SPEC_ROW, "why": "unsure", "level": "section"}
        removed = {
            **SPEC_ROW,
            "why": "source_removed",
            "level": "group",
            "source": {"ranges": [], "after": {"file": "manuscript/1st/paper_kr.tex", "line": 130}},
        }
        self.lag_rows = [group, section, removed]
        self.count_rows(3)
        rows = self.view().evaluate(LAG_SAYS)["rows"]
        self.assertEqual(
            [(r["title"], r["why"], r["date"], r["level"]) for r in rows],
            [
                ("응답계수를 이용한 …", "번역 없음", "커밋 전", "구간"),
                ("응답계수를 이용한 …", "가리지 못함", "2026-12-11", "절"),
                ("paper_kr.tex 130줄 뒤", "원문에서 지워짐", "2026-12-11", "구간"),
            ],
        )

    def test_no_new_badge_when_collapsed(self):
        """Folded, the section keeps its head with the count and no '새 N' when the list grows; it is folded in memory
        only - the page read again opens it."""
        page = self.view()
        page.click("#lag-toggle")
        state = page.evaluate(LAG_SAYS)
        self.assertEqual((state["open"], state["body"]), ("false", False))
        self.assertEqual(page.locator("#lag-toggle .ic-chevron-right").count(), 1)
        self.move_list(lag_rows(2))
        self.poll(page)
        until(page, lambda: page.evaluate(LAG_SAYS)["count"] == "2")
        state = page.evaluate(LAG_SAYS)
        self.assertEqual((state["open"], state["fresh"]), ("false", False))
        self.assertNotIn("lag", page.evaluate("localStorage.getItem('pinPrefs')") or "")
        page.reload()
        page.wait_for_function("typeof LAG!=='undefined' && LAG.rows.length===2", timeout=20000)
        settle(page)
        self.assertEqual(page.evaluate(LAG_SAYS)["open"], "true")

    def test_row_press_goes_to_the_source_paragraph(self):
        """On the translation, a row's press asks the source's own place of its range, switches to the source and puts
        that paragraph at the reading depth, flashing it."""
        page = self.view(doc="en")
        page.click(FIRST_GO)
        page.wait_for_function("DOC==='ms'")
        until(page, "%s > 0" % FLASHING)
        self.lands(page, SIDES["ms"]["y"])
        self.assertEqual(self.place_requests(), [{"doc": ["ms"], "file": [SOURCE_FILE], "lo": ["5"], "hi": ["5"]}])

    def test_row_pair_button_goes_to_the_translation(self):
        """On the source, [짝 자리 보기] asks the translation's own place of its range, switches to the translation and
        puts that paragraph at the reading depth, flashing it."""
        page = self.view()
        page.click(FIRST_PAIR)
        page.wait_for_function("DOC==='en'")
        until(page, "%s > 0" % FLASHING)
        self.lands(page, SIDES["en"]["y"])
        self.assertEqual(self.place_requests(), [{"doc": ["en"], "file": [TRANSLATION_FILE], "lo": ["4"], "hi": ["4"]}])

    def test_a_row_pressed_on_a_touch_screen_shows_its_place_beside_the_list(self):
        """The list covers the whole page, a sheet at its highest or a panel over it: the press makes room as a pin's does,
        and the paragraph's first line rests clear of the list, on this document and on the other."""
        for name in ("phone 390x844", "fold inner 673x841", "fold inner 841x673"):
            for button, doc in ((FIRST_GO, "ms"), (FIRST_PAIR, "en")):
                with self.subTest(screen=name, goes_to=doc):
                    page = self.view(VIEWPORTS[name])
                    page.evaluate("setSide(true), setSheetFraction(1)")
                    settle(page)
                    page.tap(button)
                    page.wait_for_function("doc => DOC === doc", arg=doc)
                    until(page, "%s > 0" % FLASHING)
                    settle(page)
                    clear = page.evaluate(
                        """y => {const box = id => document.getElementById(id).getBoundingClientRect();
                          const pane = box('left'), sheet = box('p1'), list = box('right'), line = sheet.top + y * sheet.height;
                          return line >= pane.top && (line + 20 <= list.top || sheet.right <= list.left);}""",
                        SIDES[doc]["y"],
                    )
                    self.assertTrue(clear)

    def test_a_press_on_the_document_on_screen_places_without_a_switch(self):
        """On the source, a row's press stays on the source and glides the paragraph to the reading depth, flashing it;
        the viewer role, who cannot change the link, can press it."""
        self.role = "viewer"
        page = self.view()
        self.assertEqual({disabled for _, disabled in page.evaluate(LAG_BUTTONS)}, {None})
        page.click(FIRST_GO)
        until(page, "%s > 0" % FLASHING)
        self.lands(page, SIDES["ms"]["y"])
        self.assertEqual(page.evaluate("DOC"), "ms")

    def test_a_row_without_a_source_range_goes_to_its_after_line_and_flashes_nothing(self):
        """A source_removed row has no source range: its press asks the line the source side stands after and goes
        there, flashing nothing - that answer's boxes are the neighbouring block's."""
        removed = {
            **LAG_ROW,
            "why": "source_removed",
            "source": {"ranges": [], "after": {"file": SOURCE_FILE, "line": 7}},
        }
        self.lag_rows = [removed]
        page = self.view(doc="en")
        page.click(FIRST_GO)
        page.wait_for_function("DOC==='ms'")
        self.lands(page, SIDES["ms"]["y"])
        settle(page)
        self.assertEqual(page.evaluate(FLASH_BOXES), [])
        self.assertEqual(self.place_requests(), [{"doc": ["ms"], "file": [SOURCE_FILE], "lo": ["7"], "hi": ["7"]}])

    def test_a_row_without_a_translation_range_goes_to_its_after_line_and_flashes_nothing(self):
        """An untranslated row has no translation range: [짝 자리 보기] asks the line the translation side stands after
        and goes there, flashing nothing."""
        untranslated = {
            **LAG_ROW,
            "why": "untranslated",
            "translation": {"ranges": [], "after": {"file": TRANSLATION_FILE, "line": 9}},
        }
        self.lag_rows = [untranslated]
        page = self.view()
        page.click(FIRST_PAIR)
        page.wait_for_function("DOC==='en'")
        self.lands(page, SIDES["en"]["y"])
        settle(page)
        self.assertEqual(page.evaluate(FLASH_BOXES), [])
        self.assertEqual(self.place_requests(), [{"doc": ["en"], "file": [TRANSLATION_FILE], "lo": ["9"], "hi": ["9"]}])

    def test_a_side_that_is_not_printed_switches_and_says_why(self):
        """The source side does not print on its build (from.place_error not_in_build): the press still switches to the
        source, flashes nothing and says why on the status line."""
        unprinted = {"ranges": SIDES["ms"]["ranges"], "place_error": "not_in_build"}
        self.place = {**place_answer("ms", PAIR["ms"]), "from": unprinted}
        page = self.view(doc="en")
        page.click(FIRST_GO)
        page.wait_for_function("DOC==='ms'")
        until(page, "LINE.some(n => n.source === 'pair-arrival')")
        settle(page)
        self.assertEqual(page.evaluate(ARRIVAL_SAYS), ["그 자리가 빌드에 없어 기억한 자리로 왔습니다", "info"])
        self.assertEqual(page.evaluate(FLASH_BOXES), [])

    def test_a_late_answer_after_a_switch_is_dropped(self):
        """[짝 자리 보기] pressed and its answer held while the person goes to the translation and back: the late answer
        neither switches nor places nor says anything."""
        page = self.view()
        release = self.hold(page, PLACE_GLOB)
        page.click(FIRST_PAIR)
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'")
        scroll = page.evaluate(SCROLL)
        release()
        page.wait_for_timeout(400)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), page.evaluate(SCROLL), page.evaluate(FLASHING)), ("ms", scroll, 0))
        self.assertIsNone(page.evaluate(ARRIVAL_SAYS))

    def test_more_reads_the_next_page(self):
        """201 rows: the first page holds 200 and [더 읽기]; pressed, it reads from offset 200 and the section holds all
        201, with no [더 읽기] left."""
        self.lag_rows = lag_rows(201)
        self.count_rows(201)
        page = self.view()
        state = page.evaluate(LAG_SAYS)
        self.assertEqual((len(state["rows"]), state["more"], state["count"]), (200, True, "201"))
        page.click("#lag-more")
        until(page, lambda: len(page.evaluate(LAG_SAYS)["rows"]) == 201)
        state = page.evaluate(LAG_SAYS)
        self.assertEqual((state["more"], state["rows"][-1]["title"]), (False, "Row 200"))
        self.assertEqual([read["offset"] for read in self.lag_reads()], [["0"], ["200"]])

    def test_the_last_page_hands_the_focus_to_its_first_row(self):
        """[더 읽기] pressed from the keyboard reads the last page and goes: the focus moves to the first row it added
        rather than falling to the page."""
        self.lag_rows = lag_rows(201)
        self.count_rows(201)
        page = self.view()
        page.focus("#lag-more")
        page.keyboard.press("Enter")
        until(page, lambda: len(page.evaluate(LAG_SAYS)["rows"]) == 201)
        focused = """() => [...document.querySelectorAll('#lag-rows>.lag-row>[data-act=lag-go]')]
          .indexOf(document.activeElement)"""
        self.assertEqual(page.evaluate(focused), 200)
        self.assertFalse(page.evaluate(LAG_SAYS)["more"])

    def test_a_press_while_the_changes_view_is_open_shows_the_manuscript(self):
        """The changes view open on the source: a row's press, which places on the document on screen, shows the
        manuscript again, as a switch does, and puts the paragraph at the reading depth, flashing it."""
        page = self.view()
        page.click("#view-revisions")
        page.wait_for_function("document.body.classList.contains('revision-open')")
        settle(page)
        page.click(FIRST_GO)
        page.wait_for_function("!document.body.classList.contains('revision-open')")
        until(page, "%s > 0" % FLASHING)
        self.lands(page, SIDES["ms"]["y"])
        self.assertEqual(page.evaluate("DOC"), "ms")

    def test_a_new_pair_rev_reads_from_the_start(self):
        """After [더 읽기], the list changes elsewhere: the next light poll's new pair_rev reads it from offset 0 and the
        section holds its new rows only."""
        self.lag_rows = lag_rows(201)
        self.count_rows(201)
        page = self.view()
        page.click("#lag-more")
        until(page, lambda: len(page.evaluate(LAG_SAYS)["rows"]) == 201)
        self.move_list(lag_rows(2, head="New"))
        self.poll(page)
        until(page, lambda: len(page.evaluate(LAG_SAYS)["rows"]) == 2)
        state = page.evaluate(LAG_SAYS)
        self.assertEqual(([r["title"] for r in state["rows"]], state["count"]), (["New 0", "New 1"], "2"))
        self.assertEqual([read["offset"] for read in self.lag_reads()], [["0"], ["200"], ["0"]])

    def test_offline_rows_pair_buttons_cannot_be_pressed(self):
        """The connection lost: the rows read before stay, and every row, [짝 자리 보기] and [더 읽기] is aria-disabled;
        a press asks nothing and stays. Back online they can be pressed again."""
        self.lag_rows = lag_rows(201)
        self.count_rows(201)
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.meta_down = True
        page.evaluate("pollLight()")
        page.evaluate("pollLight()")
        until(page, "offlineNow()")
        settle(page)
        buttons = page.evaluate(LAG_BUTTONS)
        self.assertEqual(len(buttons), 401)
        self.assertEqual({disabled for _, disabled in buttons}, {"true"})
        page.click(FIRST_PAIR, force=True)  # aria-disabled is still pressable: the press itself must ask nothing
        page.click("#lag-more", force=True)
        settle(page)
        self.assertEqual((page.evaluate("DOC"), self.place_requests(), len(self.lag_reads())), ("ms", [], 1))
        self.meta_down = False
        page.evaluate("pollLight()")
        until(page, "!offlineNow()")
        settle(page)
        self.assertEqual({disabled for _, disabled in page.evaluate(LAG_BUTTONS)}, {None})

    def test_section_shown_on_both_documents_of_the_pair(self):
        """A switch to the translation shows the same section and rows at once: the section is never hidden or emptied on
        the way and the list is not read again; the head reads the same."""
        page = self.view()
        before = page.evaluate(LAG_SAYS)
        self.assertTrue(before["shown"])
        page.evaluate(
            """() => {window.__lagChanges = [];
              const observer = new MutationObserver(list => list.forEach(m => window.__lagChanges.push(m.type)));
              observer.observe(document.querySelector('#sec-lag'), {attributes: true, attributeFilter: ['hidden']});
              observer.observe(document.querySelector('#lag-rows'), {childList: true});}"""
        )
        page.evaluate("switchDoc('en')")
        page.wait_for_function("DOC==='en'")
        settle(page)
        self.assertEqual(page.evaluate(LAG_SAYS), before)
        self.assertEqual(page.evaluate("window.__lagChanges"), [])
        self.assertEqual(len(self.lag_reads()), 1)


class PairLagTwoPairs(PairDocsBase):
    """Two pairs on one instance: ms with en, and nt with a partner this run does not serve. One lag list is held at a
    time, so a read out for one pair must not land on the other's section."""

    THIRD = "nt=Notes:notes.pdf"

    def test_a_late_read_for_another_pair_is_dropped(self):
        """On ms with its list held, a switch to nt reads nt's list; back on ms before it comes, its late answer is
        dropped: ms's section still shows ms's own row, and no read is started again."""
        self.pair["nt"] = {
            "doc": "zz",
            "role": "source",
            "linked": True,
            "lag_state": "ready",
            "lag_n": 3,
            "pair_rev": "7c0de0000001",
        }
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")
        before = page.evaluate(LAG_SAYS)
        self.assertEqual(len(before["rows"]), 1)
        release = self.hold(page, lambda url: "/api/pair?" in url and "doc=nt" in url)
        with page.expect_request(lambda request: "/api/pair?" in request.url and "doc=nt" in request.url):
            page.evaluate("switchDoc('nt')")
        page.wait_for_function("DOC==='nt'")
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'")
        self.lag_rows = lag_rows(3, head="Notes")
        release()
        page.wait_for_timeout(300)
        settle(page)
        self.assertEqual(page.evaluate(LAG_SAYS), before)
        self.assertEqual(page.evaluate("LAG.doc"), "ms")
        reads = [parse_qs(urlparse(path).query)["doc"] for path in self.pair_requests if path.startswith("/api/pair?")]
        self.assertEqual(reads, [["ms"], ["nt"]])
