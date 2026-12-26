"""The page verdict panel beside the pages (docs/handbook/viewer.md §판정 패널, issue #329).

On a wide desktop whose PDF area leaves room right of the pages, the page verdict line is one panel in that margin - the
reading page's line, the page under the 160px reading line the section strip and the keys name - and under each page a
one-row summary. A figure document of seven portrait pages (612 x 792 pt, 816px at print size; the last two list pages that
take no verdict) on a 1920 x 1080 desktop: with the pin panel open the room beside the pages is 444px, so the panel is on;
1680 with the pin panel open leaves 204px, so the lines are under the pages as in 0.4.36. CI's 1400 x 850 desktop never
takes the panel, so every test here sets its own viewport.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_verdict_panel.py
"""

import itertools
import json
from unittest import mock
from urllib.parse import urlparse

from limn.pins.location import source as pick_source

import helpers_figure
from helpers import blank_png, ps, split_resp
from helpers_access import ALICE, BOB, member_add, talk_to
from helpers_browser import (
    MAC_PLATFORM,
    MISSES_44,
    VIEWPORTS,
    BrowserBase,
    clock_now,
    clock_still,
    ime_commit,
    ime_compose,
    ime_end_held,
    ime_key_up,
    mac_press,
    nothing_follows,
    settle,
    wait_out_double_press,
)

WORDS = {"format": "limn-verdicts/1", "verdicts": [{"key": "채택"}, {"key": "보류"}, {"key": "삭제", "confirm": True}]}
N_PAGES = 7  # the last two are list pages: no verdict, no summary
TAKING = 5  # the pages that take a verdict
BOARD_TITLE = (
    "비교판 · 다섯 쌍"  # the last page's title: a comparison board's, with the ' · ' a figure's code is cut at
)
CAROL_VIEWER = {"Tailscale-User-Login": "carol@example.com", "Tailscale-User-Name": "Carol Lee"}
WIDE = {"viewport": {"width": 1920, "height": 1080}}
LONG_AGENT = {"Tailscale-User-Login": "agent@example.com", "Tailscale-User-Name": "Figure Agent on the lab server"}
# The dots of the panel's state that stand at a row's start or end, each with what the row says.
LOOSE_DOTS = """() => {const state = document.querySelector('#pv-panel>.pv-t'), texts = document.createTreeWalker(state, NodeFilter.SHOW_TEXT), said = [];
  while (texts.nextNode()) {const at = document.createRange(); at.selectNodeContents(texts.currentNode); const own = texts.currentNode.parentElement;
    if (texts.currentNode.data.trim() && getComputedStyle(own).visibility === 'visible')
      for (const box of at.getClientRects()) if (box.width > 0) said.push({dot: own.matches('.pv-sep'), left: box.left, middle: (box.top + box.bottom) / 2, text: texts.currentNode.data.trim()});}
  return said.filter(x => x.dot).flatMap(dot => {const row = said.filter(x => !x.dot && Math.abs(x.middle - dot.middle) < 9);
    return row.some(x => x.left < dot.left) && row.some(x => x.left > dot.left) ? [] : [row.map(x => x.text).join(' | ')];});}"""
# The panel as it stands: its page and pin, its rows' text, its words, where its first word stands, and what it holds.
PANEL = """() => {const p = document.getElementById('pv-panel'); if (!p) return null; const b = p.querySelector('button.vd-b'), r = p.getBoundingClientRect();
  return {page: +p.dataset.page, pin: p.dataset.pin ? +p.dataset.pin : null, text: p.innerText.replace(/\\s+/g, ' ').trim(),
    words: [...p.querySelectorAll('button.vd-b')].map(x => x.textContent), wordTop: b ? Math.round(b.getBoundingClientRect().top) : null,
    left: Math.round(r.left), top: Math.round(r.top), chip: !!p.querySelector(':scope>.nt-chip'), pop: !!p.querySelector(':scope>.pv-pop'),
    err: (p.querySelector('.pv-err:not([hidden])') || {}).textContent || ''};}"""
# What the pages' column holds besides the pages: lines under pages, summaries, the panel - and the body's class.
SHAPE = """() => ({beside: document.body.classList.contains('pv-beside'), panel: !!document.getElementById('pv-panel'),
  lines: document.querySelectorAll('#doc .pgw>.pv').length, sums: document.querySelectorAll('#doc .pv-sum').length, side: IS_BESIDE_PAGES})"""
# Where every page's block stands in the document (px from the column's top) and how tall it is.
BLOCKS = """() => {const d = document.querySelector('#doc').getBoundingClientRect().top;
  return [...document.querySelectorAll('#doc .pgw')].map(w => {const r = w.getBoundingClientRect(); return [Math.round((r.top - d) * 10) / 10, Math.round(r.height * 10) / 10];});}"""
# Brings page n's top to off px under the PDF area's top, as a hand on the wheel (not a jump's glide).
TO = """([n, off]) => {HAND_ON_PAGES(); const L = document.querySelector('#left'); L.scrollTop += document.getElementById('p' + n).getBoundingClientRect().top - L.getBoundingClientRect().top - off;}"""
# Whether the pages have rested for ten frames (a jump's smooth scroll is over).
RESTING = """() => {const L = document.querySelector('#left'), w = window.__rest || (window.__rest = {top: -1, n: 0});
  if (L.scrollTop === w.top) w.n++; else {w.top = L.scrollTop; w.n = 0;} if (w.n < 10) return false; window.__rest = null; return true;}"""
# How far the PDF area is scrolled.
TOP = "()=>Math.round(document.querySelector('#left').scrollTop)"
# The room the PDF area leaves beside the common page now.
ROOM = "() => measureBesideRoom()"
# The focused element: its action, its line's page, whether it is in the panel, the pin panel or the PDF area itself.
FOCUS = """() => {const a = document.activeElement; if (!a || a === document.body) return null; const l = a.closest('#doc .pv');
  return {act: a.dataset.act || '', id: a.id || '', page: l ? +l.dataset.page : 0, panel: !!a.closest('#pv-panel'), right: !!a.closest('#right'),
    card: (a.closest('.pin.card') || {dataset: {}}).dataset.id || null};}"""
# The contrast of an element's text with what lies under it (the first opaque background up its ancestors), per WCAG.
CONTRAST = """sel => {const rgb = s => (s.match(/[\\d.]+/g) || []).map(Number), lum = c => {const f = v => {v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;};
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);};
  return [...document.querySelectorAll(sel)].filter(e => e.getClientRects().length).map(e => {let b = e, bg = null;
    while (b && !bg) {const c = rgb(getComputedStyle(b).backgroundColor); if (c.length >= 3 && (c.length < 4 || c[3] > 0.99)) bg = c; b = b.parentElement;}
    const fg = rgb(getComputedStyle(e).color), a = lum(fg), z = lum(bg || [255, 255, 255]);
    return [e.className || e.tagName, Math.round((Math.max(a, z) + 0.05) / (Math.min(a, z) + 0.05) * 100) / 100];});}"""


class PanelBase(BrowserBase):
    """The three documents of helpers_figure.viewer_docs with their word files (page: true on the figure and the PDF), the
    figure rebuilt as seven portrait one-figure pages; picks on the figure and the PDF reach the real handler. A new pin's
    POST may be lost (fail_pin) or answered 500 (pin_500)."""

    def setUp(self):
        super().setUp()
        self.ms, self.fig, self.rv = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        src = ps.APP.C.src
        for key, path in (
            ("ms", src / "main.limnverdicts.json"),
            ("fig", self.fig.main.parent / "figures.limnverdicts.json"),
            ("rv", src / "reviewer.limnverdicts.json"),
        ):
            path.write_text(json.dumps({**WORDS, "page": key != "ms"}, ensure_ascii=False), encoding="utf-8")
        pages = [
            {
                "page": i,
                "figure": "F%02d" % i,
                "title": "[후보] PL%d · 다섯 비교 쌍의 월별 효과 %d" % (10 + i, i),
                "elements": [
                    {
                        "id": "F%02d" % i,
                        "frac": [0, 0, 1, 1],
                        "src": {"file": "src/B2_calendar.py", "lo": 12, "hi": 140},
                    }
                ],
            }
            for i in range(1, TAKING + 1)
        ]
        for i, (fig, title) in enumerate((("LIST", "목록"), ("BOARD", BOARD_TITLE)), TAKING + 1):
            root = {"id": fig, "frac": [0, 0, 1, 1]}
            pages.append({"page": i, "figure": fig, "title": title, "verdict": False, "elements": [root]})
        fmap = {"format": "limn-figure-map/1", "pdf": "figures.pdf", "pdf_sha256": "0" * 64, "pages": pages}
        d = self.pages_dir = helpers_figure.write_build(self.fig, helpers_figure.BUILD2, fmap, pages=N_PAGES)
        for i in range(1, N_PAGES + 1):
            (d / ("page-%d.png" % i)).write_bytes(blank_png(1275, 1650))
        self.fail_pin = 0
        self.pin_500 = 0
        self.held_pin: list | None = None  # POST /api/pin routes held unanswered while not None
        self.held_edit: list | None = None  # POST /api/pins/N/edit routes held unanswered while not None
        self.held_list: list | None = None  # GET /api/pins (the pin list) held unanswered while not None
        self.held_drop: list | None = None  # POST /api/pins/N/drop routes held unanswered while not None
        self.held_restore: list | None = None  # POST /api/pins/N/restore routes held unanswered while not None
        patch = mock.patch.object(pick_source, "region_text", return_value="")  # pdftotext answers no text
        patch.start()
        self.addCleanup(patch.stop)

    def route(self, route):
        rq = route.request
        path = urlparse(rq.url).path
        if path == "/api/pins" and rq.method == "GET" and self.held_list is not None:
            self.held_list.append(route)
            return None
        if rq.method == "POST" and path.endswith("/drop") and self.held_drop is not None:
            self.held_drop.append(route)
            return None
        if rq.method == "POST" and path.endswith("/restore") and self.held_restore is not None:
            self.held_restore.append(route)
            return None
        if rq.method == "POST" and path.endswith("/edit") and self.held_edit is not None:
            self.held_edit.append(route)
            return None
        if path == "/api/pin" and rq.method == "POST":
            if self.held_pin is not None:
                self.held_pin.append(route)
                return None
            if self.fail_pin:
                self.fail_pin -= 1
                return route.abort()
            if self.pin_500:
                self.pin_500 -= 1
                return route.fulfill(
                    status=500, headers={"content-type": "application/json"}, body='{"error": "서버 오류"}'
                )
        if path == "/api/pick" and json.loads(rq.post_data or "{}").get("doc") in ("fig", "rv"):
            return self.forward(route)
        return super().route(route)

    def call(self, method, path, body=None, who=ALICE):
        """One request to the handler as who -> (status, JSON)."""
        data = json.dumps(body).encode() if body is not None else b""
        h = {"Host": "127.0.0.1:18999", **who}
        if data:
            h.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
        if method == "POST":
            h["Origin"] = "http://127.0.0.1:18999"
        raw = ("%s %s HTTP/1.1\r\n" % (method, path) + "".join("%s: %s\r\n" % kv for kv in h.items()) + "\r\n").encode()
        code, _, out = split_resp(talk_to(ps, raw + data))
        return code, json.loads(out or b"null")

    def pins(self):
        return {p["id"]: p for p in self.call("GET", "/api/pins?all=1")[1]}

    def release(self, held, status=None, page=None):
        """Answers every route of held: as the handler does, or with status and an error. Given the page, waits for the
        request the viewer sends after its pick."""
        for _ in range(200):
            if held or not page:
                break
            page.wait_for_timeout(10)
        for r in held:
            if status:
                r.fulfill(status=status, headers={"content-type": "application/json"}, body='{"error": "서버 오류"}')
            else:
                self.forward(r)

    def verdict(self, n, key, doc="fig", who=ALICE):
        """A verdict of who's on page n's whole target, made through the API as the page line makes it; its id. A key of None
        makes an ordinary pin there."""
        meta = self.call("GET", "/api/meta?doc=" + doc)[1]
        pg = meta["pages"][n - 1]
        pick = {"doc": doc, "page": n, "x0": 0, "y0": 0, "x1": pg["pt_w"], "y1": pg["pt_h"], "frac": [0, 0, 1, 1]}
        code, d = self.call("POST", "/api/pick", {**pick, "pdf_build": meta["pages_build"]}, who)
        self.assertEqual(code, 200, d)
        body = {k: d[k] for k in helpers_figure.SAVE_LINE if d.get(k) is not None}
        body.update(scope=d.get("default_level"), doc=doc, note="", kind_req="fix", assignee="agent")
        if key:
            body["verdict"] = key
        code, made = self.call("POST", "/api/pin", body, who)
        self.assertEqual(code, 200, made)
        return made["id"]

    def on(self, doc="fig", n_open=0, lang="ko", **device):
        """The viewer showing document doc on device (WIDE unless given), settled at its top."""
        page = self.open(n_open, lang=lang, **(device or WIDE))
        page.evaluate("k=>switchDoc(k)", doc)
        page.wait_for_function("k=>DOC===k&&META&&META.doc===k&&document.querySelector('#p1')", arg=doc)
        settle(page)
        return page

    def to(self, page, n, off=16):
        page.evaluate(TO, [n, off])
        settle(page)

    def resize(self, page, room):
        """The window made as wide as leaves `room` px beside the pages (the outline and the pin panel keep their widths;
        measured again once, as the panel's width may follow the window)."""
        for _ in range(3):
            got = page.evaluate(ROOM)
            if abs(got - room) < 1:
                break
            size = page.viewport_size
            page.set_viewport_size({"width": int(size["width"] + room - got), "height": size["height"]})
            settle(page)
        self.assertLess(abs(page.evaluate(ROOM) - room), 1)

    def narrowed(self, page):
        """The window made too narrow for the panel while a request is held, which settle() would wait out."""
        size = page.viewport_size
        page.set_viewport_size({"width": int(size["width"] + 320 - page.evaluate(ROOM)), "height": size["height"]})
        page.wait_for_function("()=>!IS_BESIDE_PAGES")


class Panel(PanelBase):
    """The panel on a 1920 x 1080 desktop: when it is on, where it stands, what follows the reading page, and the line's
    keys, focus, chip, reason and failures inside it."""

    def test_room_bar_and_hysteresis_with_a_resize_the_pin_panel_and_a_zoom(self):
        """At 1920 with the pin panel open (444px of room) the lines stand beside the pages: one panel, a summary under
        each of the five pages that take a verdict, no line under a page. Made narrower, 340px (between the bars) keeps
        them beside, 320px puts them under the pages as 0.4.36 draws them, 340px keeps them there and 370px brings the
        panel back. At 1680 the pin panel decides: closed, beside; open, under. At 1920 with it closed a zoom of the pages
        past the bar puts them under, and 100% brings the panel back."""
        page = self.on()
        self.assertGreaterEqual(page.evaluate(ROOM), 360)
        self.assertEqual(
            page.evaluate(SHAPE), {"beside": True, "panel": True, "lines": 0, "sums": TAKING, "side": True}
        )
        for room, beside in ((340, True), (320, False), (340, False), (370, True)):
            with self.subTest(room=room):
                self.resize(page, room)
                got = page.evaluate(SHAPE)
                self.assertEqual(got["beside"], beside, got)
                self.assertEqual(got["lines"], 0 if beside else TAKING, got)
                self.assertEqual((got["panel"], got["sums"]), (beside, TAKING if beside else 0), got)
        page.set_viewport_size({"width": 1680, "height": 1050})
        settle(page)
        self.assertFalse(page.evaluate(SHAPE)["beside"], "1680 with the pin panel open has 204px of room")
        page.evaluate("setSide(false)")
        settle(page)
        self.assertTrue(page.evaluate(SHAPE)["beside"], "1680 with the pin panel closed")
        page.evaluate("setSide(true)")
        settle(page)
        self.assertFalse(page.evaluate(SHAPE)["beside"])
        page.set_viewport_size({"width": 1920, "height": 1080})
        page.evaluate("setSide(false)")
        settle(page)
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        for _ in range(3):
            page.evaluate("zoom(1)")
            settle(page)
        self.assertLess(page.evaluate(ROOM), 328)
        self.assertFalse(page.evaluate(SHAPE)["beside"], "a page zoomed past the bar keeps the panel")
        page.evaluate("actualSize()")
        settle(page)
        self.assertTrue(page.evaluate(SHAPE)["beside"], "back at 100% the panel did not come back")

    def test_a_page_wider_than_the_area_takes_the_panel_away_and_an_area_not_drawn_keeps_it(self):
        """One zoom past the area's width, 160%: the room is below nothing, and the panel goes (it stayed on, read as an area
        not drawn yet, over the page's right side). 100% brings it back. An area that really is not drawn (the changes
        view) has no room to read: the lines stay as they are."""
        page = self.on()
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        page.evaluate("zoomTo(PAGE_SCALE*1.6)")
        settle(page)
        self.assertLess(page.evaluate(ROOM), 0)
        got = page.evaluate(SHAPE)
        self.assertEqual((got["beside"], got["panel"], got["lines"]), (False, False, TAKING), got)
        page.evaluate("actualSize()")
        settle(page)
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        hidden = """()=>{const b=document.body; b.classList.add('revision-open'); const r=[measureBesideRoom(),shouldStandBeside()]; b.classList.remove('revision-open'); return r;}"""
        self.assertEqual(page.evaluate(hidden), [None, True])

    def test_the_page_stays_centred_while_the_margin_holds_the_panel_and_moves_left_by_what_it_lacks(self):
        """1920 with the pin panel closed: the page is centred and the panel stands 24px right of it. With the pin panel
        open the right margin is exactly the panel and its gap (304px), and the page moved left by what it lacked."""
        page = self.on()
        page.evaluate("setSide(false)")
        settle(page)
        geo = """() => {const L = document.querySelector('#left'), r = L.getBoundingClientRect(), cs = getComputedStyle(L), g = document.getElementById('p1').getBoundingClientRect(), p = document.getElementById('pv-panel').getBoundingClientRect();
          const left = r.left + L.clientLeft + parseFloat(cs.paddingLeft), right = r.left + L.clientLeft + L.clientWidth - parseFloat(cs.paddingRight);
          return {l: g.left - left, r: right - g.right, gap: p.left - g.right, w: p.width};}"""
        got = page.evaluate(geo)
        self.assertLess(abs(got["l"] - got["r"]), 1.5, got)
        self.assertEqual((round(got["gap"]), round(got["w"])), (24, 280), got)
        page.evaluate("setSide(true)")
        settle(page)
        got = page.evaluate(geo)
        self.assertLess(abs(got["r"] - 304), 1.5, got)
        self.assertGreater(got["l"], 24, got)
        self.assertEqual(round(got["gap"]), 24, got)

    def test_the_panel_follows_the_reading_page_and_is_not_redrawn_within_a_page(self):
        """Scrolled from page 1 to page 5 in 60px steps, a frame apart: at every step the panel shows the page under the
        reading line (the one the section strip names), and while that page stays the panel is not rewritten. No block
        changes its place or height as the reading page changes."""
        page = self.on()
        blocks = page.evaluate(BLOCKS)
        page.evaluate(
            """() => {window.__muts = 0; window.__pv = new MutationObserver(r => {window.__muts += r.length;});
              window.__pv.observe(document.getElementById('pv-panel'), {childList: true, subtree: true, characterData: true});}"""
        )
        steps = """async () => {const L = document.querySelector('#left'), out = []; const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
          let was = READING_LINE_PAGE, quiet = 0;
          for (let i = 0; i < 200 && READING_LINE_PAGE < 5; i++) {HAND_ON_PAGES(); L.scrollTop += 60; await frame(); const p = document.getElementById('pv-panel');
            out.push([readingPageWithLine(), +p.dataset.page, (document.getElementById('section-page-t') || {}).textContent || '']);
            if (READING_LINE_PAGE === was) quiet += window.__muts; window.__muts = 0; was = READING_LINE_PAGE;}
          return {out, quiet};}"""
        got = page.evaluate(steps)
        wrong = [s for s in got["out"] if s[0] != s[1] or not s[2].startswith("%d " % s[0])]
        self.assertEqual(wrong, [], "steps where the panel or the strip did not show the reading page")
        self.assertEqual(got["quiet"], 0, "the panel was rewritten while its page stayed")
        self.assertEqual({s[0] for s in got["out"]}, {1, 2, 3, 4, 5})
        self.assertEqual([b[1] for b in page.evaluate(BLOCKS)], [b[1] for b in blocks], "a block changed its height")

    def test_a_key_before_the_next_frame_saves_on_the_page_under_the_reading_line(self):
        """Page 3 brought under the reading line and key 2 pressed in the same task, before the frame that would show it:
        보류 is saved on page 3 (the panel shows page 3 at once), and nothing on page 2."""
        page = self.on()
        self.to(page, 2)
        self.assertEqual(page.evaluate(PANEL)["page"], 2)
        page.evaluate(
            """() => {HAND_ON_PAGES(); const L = document.querySelector('#left'); L.scrollTop += document.getElementById('p3').getBoundingClientRect().top - L.getBoundingClientRect().top - 16;
              document.body.dispatchEvent(new KeyboardEvent('keydown', {key: '2', bubbles: true}));}"""
        )
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual((pin["verdict"], pin["page"]), ("보류", 3))
        got = page.evaluate(PANEL)
        self.assertEqual(got["page"], 3)
        self.assertIn("판정 #%d 보류" % pin["id"], got["text"])

    def test_enter_writes_the_reason_in_the_panel_esc_drops_it_and_moving_on_writes_it(self):
        """Key 1 saves 채택 and hands the focus to 'Enter 이유 쓰기'; Enter opens the popover in the panel's flow under the
        state (the words stay); Enter writes the reason. [접기] keeps a draft the panel marks '초안 있음' across a move to
        the next page and back; Esc twice drops it; a reason typed and left by moving on is written (0.4.34-0.4.36)."""
        page = self.on()
        self.to(page, 2)
        top = page.evaluate(PANEL)["wordTop"]
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS)["act"], "pv-reason-open")
        page.keyboard.press("Enter")
        page.wait_for_selector("#pv-panel>.pv-pop .pv-reason")
        place = page.evaluate(
            """() => {const p = document.getElementById('pv-panel'), pop = p.querySelector('.pv-pop').getBoundingClientRect(), t = p.querySelector('.pv-t').getBoundingClientRect(), b = p.getBoundingClientRect();
              return {under: pop.top >= t.bottom - 0.5, inside: pop.bottom <= b.bottom + 0.5 && pop.left >= b.left, pos: getComputedStyle(p.querySelector('.pv-pop')).position};}"""
        )
        self.assertEqual(place, {"under": True, "inside": True, "pos": "static"})
        self.assertEqual(page.evaluate(PANEL)["wordTop"], top, "the words moved as the popover opened")
        page.keyboard.type("패널에서 쓴 이유")
        page.keyboard.press("Enter")
        (pid,) = self.pins()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='패널에서 쓴 이유')", arg=pid)
        settle(page)
        self.assertIn("패널에서 쓴 이유", page.evaluate(PANEL)["text"])
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("접어 둔 초안")
        page.locator('#pv-panel [data-act="pv-reason-fold"]').click()
        settle(page)
        self.assertIn("초안 있음", page.evaluate(PANEL)["text"])
        self.to(page, 3)
        self.to(page, 2)
        self.assertIn("초안 있음", page.evaluate(PANEL)["text"], "the folded draft was lost moving on and back")
        page.locator("#pv-panel button.pv-draft").click()
        self.assertEqual(page.locator("#pv-panel .pv-reason").input_value(), "접어 둔 초안")
        page.keyboard.press("Escape")
        settle(page)
        self.assertTrue(page.evaluate(PANEL)["pop"], "the first Esc with text closed the popover")
        page.keyboard.press("Escape")
        settle(page)
        got = page.evaluate(PANEL)
        self.assertFalse(got["pop"])
        self.assertNotIn("초안 있음", got["text"])
        self.assertEqual(self.pins()[pid]["note"], "패널에서 쓴 이유")
        page.locator("#pv-panel button.pv-note").click()
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("옮기며 쓴 이유")
        self.to(page, 3)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='옮기며 쓴 이유')", arg=pid)
        self.assertEqual(self.pins()[pid]["note"], "옮기며 쓴 이유")

    def test_the_save_chip_stands_in_the_panel_and_its_undo_moves_to_the_status_line_with_its_page(self):
        """A press on the panel's 보류: the chip is in the panel's flow, over no control, and the words did not move.
        Page 3 then read: the chip leaves the panel (it shows page 3's verdict), and its undo is on the status line."""
        page = self.on()
        self.to(page, 2)
        top = page.evaluate(PANEL)["wordTop"]
        page.locator('#pv-panel button[data-key="보류"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        (pid,) = self.pins()
        self.assertEqual(page.evaluate(PANEL)["wordTop"], top)
        over = page.evaluate(
            """() => {const p = document.getElementById('pv-panel'), c = p.querySelector(':scope>.nt-chip').getBoundingClientRect();
              return [...p.querySelectorAll('button,[role=link],.pv-s,.pv-st')].filter(e => !e.closest('.nt-chip')).filter(e => {const r = e.getBoundingClientRect();
                return r.width && r.left < c.right && c.left < r.right && r.top < c.bottom && c.top < r.bottom;}).map(e => e.textContent);}"""
        )
        self.assertEqual(over, [], "controls under the chip")
        self.assertEqual(
            page.evaluate("()=>getComputedStyle(document.querySelector('#pv-panel>.nt-chip')).position"), "static"
        )
        self.to(page, 3)
        got = page.evaluate(PANEL)
        self.assertEqual(got["page"], 3)
        self.assertFalse(got["chip"], "page 2's chip stayed on the panel showing page 3")
        self.assertTrue(
            page.evaluate("id=>LINE.some(n=>n.title.includes('#'+id)&&!!n.act)", pid),
            "the undo did not move to the status line",
        )

    def test_cancel_offers_undo_in_the_panel_and_the_keyboard_follows(self):
        """Alice's 채택 on page 2: [판정 취소] by the keyboard takes it back - the panel says '판정 없음' and its
        [되돌리기] has the focus; Enter there brings the verdict back."""
        page = self.on()
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.evaluate(
            "()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})"
        )  # its chip's window, which would hold the line's descriptions
        settle(page)
        page.locator("#pv-panel button.pv-cancel").focus()
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertIn("판정 없음", page.evaluate(PANEL)["text"])
        self.assertEqual(page.evaluate(FOCUS)["act"], "pv-undo")
        self.assertTrue(page.evaluate(FOCUS)["panel"])
        wait_out_double_press(page)
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertIn("채택", page.evaluate(PANEL)["text"])

    def test_the_earlier_link_hands_the_focus_to_its_card(self):
        """Two verdicts on page 2 (보류, then 채택): the panel shows the newer and '이전 1건'; Enter on that link takes the
        focus to the earlier verdict's card in the pin panel."""
        first = self.verdict(2, "보류")
        self.verdict(2, "채택")
        page = self.on(n_open=2)
        self.to(page, 2)
        self.assertIn("이전 1건", page.evaluate(PANEL)["text"])
        page.locator("#pv-panel button.pv-early").focus()
        page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS)["card"], str(first))

    def test_shift_tab_leaves_to_where_tab_came_from_and_tab_from_the_last_control_goes_to_the_pin_panel(self):
        """From the section strip's View button Tab goes to the panel's first word; Shift+Tab from it goes back there. Tab
        through the panel ends in the pin panel; the pages never scroll."""
        self.verdict(2, "채택")
        page = self.on(n_open=1)
        self.to(page, 2)
        top = page.evaluate("()=>document.querySelector('#left').scrollTop")
        page.locator("#btn-more").focus()
        page.keyboard.press("Tab")
        got = page.evaluate(FOCUS)
        self.assertEqual((got["panel"], got["act"]), (True, "pv-save"), got)
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(FOCUS)["id"], "btn-more")
        page.keyboard.press("Tab")
        seen = []
        for _ in range(12):
            got = page.evaluate(FOCUS)
            if not got or not got["panel"]:
                break
            seen.append(got["act"])
            page.keyboard.press("Tab")
        self.assertEqual(seen[:3], ["pv-save"] * 3, seen)
        self.assertIn("pv-cancel", seen)
        got = page.evaluate(FOCUS)
        self.assertTrue(
            got and (got["right"] or got["id"] == "grip"), "Tab from the panel's last control went to %s" % got
        )
        self.assertEqual(page.evaluate("()=>document.querySelector('#left').scrollTop"), top)

    def test_summaries_under_the_pages_bold_the_reading_page_never_change_height_and_bring_their_page(self):
        """A summary under every page that takes a verdict - none under the list page - all one height; the reading
        page's is bold. Reading another page changes no block. A press on page 4's summary brings page 4 to the reading
        place: the panel shows it and has the focus, and the pages stay there."""
        pid = self.verdict(4, "채택")
        page = self.on(n_open=1)
        sums = """() => [...document.querySelectorAll('#doc .pv-sum')].map(s => [+s.dataset.page, s.getBoundingClientRect().height, getComputedStyle(s).fontWeight, s.textContent.replace(/\\s+/g, ' ')])"""
        got = page.evaluate(sums)
        self.assertEqual([s[0] for s in got], [1, 2, 3, 4, 5])
        at = "()=>{const s=document.querySelector('#doc .pv-sum[data-page=\"1\"] .pv-sum-id').getBoundingClientRect(),p=document.getElementById('p1').getBoundingClientRect();return s.left-p.left;}"
        self.assertLess(abs(page.evaluate(at) - 4), 1.5, "the summary does not start at its page's left edge")
        self.assertEqual(len({s[1] for s in got}), 1, got)
        self.assertEqual([s[2] for s in got], ["600", "400", "400", "400", "400"])
        self.assertIn("판정 #%d 채택" % pid, got[3][3])
        blocks = page.evaluate(BLOCKS)
        self.to(page, 3)
        self.assertEqual([s[2] for s in page.evaluate(sums)], ["400", "400", "600", "400", "400"])
        self.assertEqual([b[1] for b in page.evaluate(BLOCKS)], [b[1] for b in blocks])
        page.locator('#doc .pv-sum[data-page="4"]').click()
        settle(page)
        self.assertEqual(page.evaluate(PANEL)["page"], 4)
        got = page.evaluate(FOCUS)
        self.assertTrue(got["panel"] and got["page"] == 4, got)
        at = page.evaluate(
            "()=>[document.querySelector('#left').scrollTop, document.getElementById('p4').getBoundingClientRect().top - document.querySelector('#left').getBoundingClientRect().top]"
        )
        self.assertLess(abs(at[1] - 16), 1.5, at)
        nothing_follows(page)
        self.assertEqual(
            page.evaluate("()=>document.querySelector('#left').scrollTop"), at[0], "the pages moved after the press"
        )

    def test_page_list_outline_and_card_view_land_on_the_page_the_panel_shows(self):
        """The page list's page 5, an outline entry of page 3 and the [보기] of page 4's verdict card each leave that page
        under the reading line: the section strip names it and the panel shows it."""
        pid = self.verdict(4, "채택")
        page = self.on(n_open=1)

        def landed(n):
            page.wait_for_function(RESTING, polling="raf", timeout=10000)
            settle(page)
            got = (
                page.evaluate("readingPageWithLine()"),
                page.evaluate(PANEL)["page"],
                page.evaluate("()=>document.getElementById('section-page-t').textContent"),
            )
            self.assertEqual(got[:2], (n, n), got)
            self.assertTrue(got[2].startswith("%d " % n), got)

        page.locator("#section-page").click()
        page.locator('#page-pop [data-act="page-go"][data-page="5"]').click()
        landed(5)
        # The fixture's stub PDF has no outline: one entry as PDF.js would give it, and the outline's own pick.
        page.evaluate("()=>{OUTLINE_ENTRIES=[{page:3,frac:0,title:'F03',level:0}]; pickOutline(0);}")
        landed(3)
        page.locator('#list .pin.card[data-id="%d"] button.b-view' % pid).click()
        landed(4)

    def test_a_document_switch_takes_the_panel_away_and_back(self):
        """The figure document with its panel; the manuscript (no page lines) has none and no summary; the view-only PDF
        (page lines, two portrait pages) has its own; back on the figure document the panel shows its reading page."""
        page = self.on()
        self.assertTrue(page.evaluate(SHAPE)["panel"])
        for doc, panel in (("ms", False), ("rv", True), ("fig", True)):
            with self.subTest(doc=doc):
                page.evaluate("k=>switchDoc(k)", doc)
                page.wait_for_function("k=>DOC===k&&META&&META.doc===k&&document.querySelector('#p1')", arg=doc)
                settle(page)
                got = page.evaluate(SHAPE)
                self.assertEqual((got["panel"], got["beside"], got["lines"]), (panel, panel, 0), got)
                self.assertEqual(got["sums"], (TAKING if doc == "fig" else 2) if panel else 0, got)
        self.assertEqual(page.evaluate(PANEL)["page"], page.evaluate("readingPageWithLine()"))

    def test_text_in_the_panel_and_the_summaries_reads_four_and_a_half_to_one_in_both_themes(self):
        """Every piece of text in the panel (the name, the title, the state, the words) and in the summaries reads at least
        4.5:1 against what lies under it, light and dark."""
        self.verdict(1, "보류")
        page = self.on(n_open=1)
        sel = "#pv-panel :is(.pv-fig-id,.pv-fig-t,.pv-s,.pv-st,.vd-b .lbl,.pv-note), #doc .pv-sum :is(.pv-sum-id,.pv-sum-s)"
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                settle(page)
                got = page.evaluate(CONTRAST, sel)
                self.assertGreater(len(got), 6, got)
                self.assertEqual([g for g in got if g[1] < 4.5], [], got)

    def test_a_failed_save_is_said_in_the_panel_lost_or_answered_500_and_a_conflict_in_its_popover(self):
        """A press whose save is lost on the network, then one answered 500: each time the panel says '판정 저장 실패'
        under its words, which stay where they were pressed. A reason whose note Bob changed meanwhile (409): the popover in
        the panel shows his note."""
        page = self.on()
        self.to(page, 2)
        rest = page.evaluate(PANEL)["wordTop"]
        for name in ("fail_pin", "pin_500"):
            with self.subTest(how=name):
                setattr(self, name, 1)
                page.locator('#pv-panel button[data-key="채택"]').click()
                page.wait_for_function("()=>!SAVING_LINES.size")
                settle(page)
                got = page.evaluate(PANEL)
                self.assertIn("판정 저장 실패", got["err"])
                self.assertEqual(got["wordTop"], rest)
                self.assertTrue(
                    page.evaluate(
                        "()=>{const R=s=>document.querySelector('#pv-panel>'+s).getBoundingClientRect(); return R('.pv-err').top>=R('.vd-btns').bottom;}"
                    )
                )
                self.assertEqual(self.pins(), {})
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pid,) = self.pins()
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("처음 이유")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='처음 이유')", arg=pid)
        settle(page)
        page.locator("#pv-panel button.pv-note").click()  # the saved reason, changed: written against the rev it read
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("내 이유")
        rev = self.pins()[pid]["rev"]
        self.assertEqual(
            self.call("POST", "/api/pins/%d/edit" % pid, {"note": "밥의 메모", "base_rev": rev}, BOB)[0], 200
        )
        page.locator('#pv-panel [data-act="pv-reason-save"]').click()
        page.wait_for_selector("#pv-panel .pv-pop-cf")
        self.assertIn("밥의 메모", page.locator("#pv-panel .pv-pop-cf-note").inner_text())


class PanelEdges(PanelBase):
    """What the one panel changes for the line's rules: the same place on the screen is another page's button after a scroll,
    only the reading page is shown, and every line goes and comes when the room crosses its bar."""

    def test_a_page_that_takes_no_verdict_says_so_and_a_key_saves_nothing(self):
        """A list page read: the panel names it and says it takes no verdict, without words, its block has no summary, and
        a key saves nothing. The next list page read: the panel names that one, as the section strip does (both read no
        verdict page, and the panel kept the first one's name). A page with a verdict read: the words are back."""
        page = self.on()
        for n in (TAKING + 1, N_PAGES):
            with self.subTest(page=n):
                self.to(page, n)
                got = page.evaluate(PANEL)
                self.assertEqual((got["page"], got["words"]), (n, []), got)
                self.assertTrue(got["text"].startswith("%d쪽" % n), got)
                self.assertIn("이 쪽은 판정을 받지 않습니다", got["text"])
                self.assertTrue(page.locator("#section-page-t").inner_text().startswith("%d " % n))
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        settle(page)
        self.assertEqual(self.pins(), {})
        self.to(page, TAKING)
        got = page.evaluate(PANEL)
        self.assertEqual((got["page"], len(got["words"])), (TAKING, 3), got)

    def test_a_focus_on_the_panel_stays_with_its_page_when_the_reading_page_changes(self):
        """The focus on a word of page 1, page 3 (Alice's 채택) read: the focus is on the PDF area, and Space does not take
        page 3's verdict back. On page 3's word, page 4 read: Enter saves nothing. On page 3's [판정 취소], which page 4 does
        not have: the focus is on the PDF area, not on nothing. The same when a redraw shows the new page before the frame."""
        mine = self.verdict(3, "채택")
        page = self.on(n_open=1)
        cases = (
            (1, 3, '#pv-panel button[data-key="채택"]', "Space"),
            (3, 4, '#pv-panel button[data-key="보류"]', "Enter"),
            (3, 4, "#pv-panel button.pv-cancel", None),
        )
        for was, now, control, key in cases:
            with self.subTest(control=control):
                self.to(page, was)
                page.locator(control).focus()
                self.to(page, now)
                got = page.evaluate(FOCUS)
                self.assertEqual((got or {}).get("id"), "left", got)
                if key:
                    page.keyboard.press(key)
                    settle(page)
                self.assertEqual(page.evaluate("OPEN_ALL.map(p=>p.id)"), [mine])
        self.to(page, 3)
        page.locator("#pv-panel button.pv-cancel").focus()
        page.evaluate(
            """() => {HAND_ON_PAGES(); const L = document.querySelector('#left'); L.scrollTop += document.getElementById('p4').getBoundingClientRect().top - L.getBoundingClientRect().top - 16;
              drawPageVerdicts();}"""
        )
        self.assertEqual((page.evaluate(FOCUS) or {}).get("id"), "left")

    def scroll_keys(self, page, n, keys):
        """Page n read, a key save on it: what each of keys moves the PDF area by, in order, with the focus after it. The
        pages are put back at page n's top before each key, and the saved verdict stays."""
        self.to(page, n)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_function("n=>!SAVING_LINES.has(pageLineSlot(n))", arg=n)
        settle(page)
        out = []
        for key in keys:
            self.to(page, n)
            page.locator('#doc .pv[data-page="%d"] [data-act="pv-reason-open"]' % n).focus()
            top = page.evaluate(TOP)
            page.keyboard.press(key)
            page.wait_for_function(RESTING, polling="raf", timeout=10000)
            settle(page)
            out.append(page.evaluate(TOP) - top)
            self.assertIsNotNone(page.evaluate(FOCUS), "%s left the focus on nothing" % key)
        return out

    def test_scroll_keys_on_the_panel_move_the_pages_as_they_do_on_a_line(self):
        """1680 x 1050 has the same PDF area with the pin panel open (lines under the pages) and closed (the panel): with the
        focus on 'Enter 이유 쓰기' after a key save, PageDown, PageUp, the arrows and End move the pages by the same distance
        in either. Home goes back to the top. The panel stood out of the area's scroll chain and they moved nothing."""
        page = self.on(viewport={"width": 1680, "height": 1050})
        self.assertFalse(page.evaluate(SHAPE)["beside"])
        keys = ("PageDown", "ArrowDown", "PageUp", "ArrowUp", "End")
        under = self.scroll_keys(page, 2, keys)
        page.evaluate("setSide(false)")
        settle(page)
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        beside = self.scroll_keys(page, 3, keys)
        self.assertEqual(beside[:2], under[:2])
        self.assertEqual(beside[2:4], under[2:4])
        self.assertGreater(beside[0], 400, beside)
        self.assertGreater(beside[1], 0, beside)
        self.assertLess(beside[2], -400, beside)
        self.assertGreater(beside[4], 0, beside)
        self.to(page, 3)
        page.locator('#pv-panel [data-act="pv-reason-open"]').focus()
        page.keyboard.press("Home")
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        self.assertEqual(page.evaluate(TOP), 0)

    def test_after_a_key_save_page_down_reaches_the_next_page_and_the_next_digit_lands_there(self):
        """A keyboard pass: digit, PageDown until the next page is read, digit - each verdict on its own page, the focus never
        on nothing, handed to the PDF area when the reading page changes. It piled every verdict on one page."""
        page = self.on(viewport={"width": 1680, "height": 1050})
        page.evaluate("setSide(false)")
        settle(page)
        self.to(page, 2)
        page.evaluate("searchToPage()")
        for n, digit in ((2, "1"), (3, "2"), (4, "1")):
            with self.subTest(page=n):
                self.assertEqual(page.evaluate("readingPageWithLine()"), n)
                page.keyboard.press(digit)
                page.wait_for_function("n=>!SAVING_LINES.has(pageLineSlot(n))", arg=n)
                settle(page)
                for _ in range(4):
                    if page.evaluate("readingPageWithLine()") != n:
                        break
                    page.keyboard.press("PageDown")
                    page.wait_for_function(RESTING, polling="raf", timeout=10000)
                    settle(page)
                    self.assertIsNotNone(page.evaluate(FOCUS), "PageDown left the focus on nothing")
                self.assertEqual(page.evaluate("readingPageWithLine()"), n + 1)
        got = sorted((p["page"], p["verdict"]) for p in self.pins().values())
        self.assertEqual(got, [(2, "채택"), (3, "보류"), (4, "채택")])

    def test_a_wheel_over_the_panel_and_a_key_after_pressing_its_text_move_the_pages(self):
        """The wheel with the pointer on the panel moves the pages; so does PageDown after a press on its plain text, which
        leaves the focus on nothing."""
        page = self.on()
        self.to(page, 2)
        box = page.locator("#pv-panel .pv-fig-id").bounding_box()
        page.mouse.move(box["x"] + 4, box["y"] + 4)
        top = page.evaluate(TOP)
        page.mouse.wheel(0, 300)
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        self.assertEqual(page.evaluate(TOP) - top, 300)
        page.mouse.click(box["x"] + 4, box["y"] + 4)
        top = page.evaluate(TOP)
        page.keyboard.press("PageDown")
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        self.assertGreater(page.evaluate(TOP) - top, 400)

    def test_the_reason_fields_scroll_keys_stay_in_the_field(self):
        """Home, End, PageUp and PageDown pressed in the reason field move no scroller and leave the field standing.

        They are a field's keys, not the pages' (docs/handbook/viewer.md §키와 초점). On macOS they are not a field's
        keys at all, so the browser gave them to the scroller outside it: the pane scrolled (measured at 1920x1080,
        inside the first 100ms after the press that opened the popover: Home -1104, End +6242, PageUp -958,
        PageDown +958), the reading page changed, the panel redrew for it and the open field went with the focus
        falling to a div. Chromium and WebKit; Firefox moved nothing. Pressing no key at all moved the pane 0, so that
        scroll was the key's. The caret does not move for them there, as in every other application on that host, so
        this reads the pane and the field and not the caret."""
        page = self.on()
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        top = page.evaluate(TOP)
        page.keyboard.type("가나")
        moved = {}
        for key in ("Home", "End", "PageUp", "PageDown"):
            page.keyboard.press(key)
            page.wait_for_function(RESTING, polling="raf", timeout=10000)
            moved[key] = page.evaluate(TOP) - top
        self.assertEqual(moved, {"Home": 0, "End": 0, "PageUp": 0, "PageDown": 0})
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), page.evaluate(TOP))
        self.assertEqual(page.locator("#pv-panel .pv-reason").input_value(), "가나")

    def test_the_reason_field_keeps_its_own_keys(self):
        """In the reason field Home, End and the arrows move the caret and Space is a space: the pages stay."""
        page = self.on()
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        top = page.evaluate(TOP)
        page.keyboard.type("가나")
        for key in ("Home", "End", "ArrowLeft", "Space"):
            page.keyboard.press(key)
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        self.assertEqual(page.locator("#pv-panel .pv-reason").input_value(), "가 나")
        self.assertEqual(page.evaluate(TOP), top)
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"))

    def test_space_on_a_word_of_the_panel_presses_it(self):
        """Space on a word of the panel presses it (the word's rule, not the browser's scroll), and the pages stay - with
        a verdict already taken and its reason field opened and closed, as a hand that just wrote one leaves the panel."""
        page = self.on()
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        top = page.evaluate(TOP)
        page.locator('#pv-panel [data-act="pv-reason-close"]').click()
        settle(page)
        page.locator('#pv-panel button[data-key="보류"]').focus()
        page.keyboard.press("Space")
        page.wait_for_function("OPEN_ALL.some(p=>p.verdict==='보류')")
        settle(page)
        self.assertEqual(page.evaluate(TOP), top)

    def test_a_summary_wider_than_a_small_page_never_moves_it_or_the_panel(self):
        """Page 3 a small figure (144pt, 192px at print size), narrower than what its summary says: the summary is as wide
        as the page and cut, the page stands where a page of that width stands, and neither a verdict nor a kept draft
        moves it or the panel."""
        (self.pages_dir / "page-3.png").write_bytes(blank_png(300, 1650))
        page = self.on()
        self.to(page, 3)
        read = """() => {const p = document.getElementById('p3').getBoundingClientRect(), s = document.querySelector('#doc .pv-sum[data-page="3"]'), t = s.querySelector('.pv-sum-s');
          return {left: Math.round(p.left), panel: Math.round(document.getElementById('pv-panel').getBoundingClientRect().left), w: Math.round(s.getBoundingClientRect().width), page: Math.round(p.width), cut: t.scrollWidth > t.clientWidth};}"""
        before = page.evaluate(read)
        self.assertEqual(before["w"], before["page"], before)
        self.assertEqual(before["page"], 192, before)
        page.locator('#pv-panel button[data-key="보류"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("작은 쪽의 초안")
        page.locator('#pv-panel [data-act="pv-reason-fold"]').click()
        settle(page)
        after = page.evaluate(read)
        self.assertTrue(after.pop("cut"), "the summary fits: it proves nothing")
        before.pop("cut")
        self.assertEqual(after, before)

    def test_a_confirm_word_armed_on_one_page_is_not_confirmed_on_the_next_at_the_same_place(self):
        """삭제 pressed once on page 2, page 3 read, the same place on the screen pressed: the button there is page 3's, so
        the press only arms it there - nothing is saved on either page until its own second press."""
        page = self.on()
        self.to(page, 2)
        word = page.locator('#pv-panel button[data-key="삭제"]')
        word.click()
        settle(page)
        self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), 2)
        box = word.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.to(page, 3)
        now = word.bounding_box()  # no longer armed: narrower, the same row
        self.assertEqual(now["y"], box["y"], "the word moved between pages")
        self.assertTrue(now["x"] < x < now["x"] + now["width"], "the place pressed is not on page 3's word")
        page.mouse.click(x, y)
        settle(page)
        self.assertEqual(self.pins(), {}, "a second press on another page saved the verdict")
        self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), 3)
        page.mouse.click(x, y)
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual((pin["verdict"], pin["page"]), ("삭제", 3))

    def test_the_second_press_of_a_confirm_word_lands_on_it(self):
        """Four words in the panel, 삭제 the last: waiting for its second press it is wider ('삭제 확정', 'Confirm 삭제'). The words keep
        their one row, so two presses of the mouse at one spot save 삭제, on a page with no verdict and over one - the row
        broke, 삭제 went under it, and the second press took the word that had stretched into its place. Its label stays on one
        line however often the panel is fitted again while it waits. The page's clock stands still between the two
        (clock_still), so the wait does not run out on a slow machine."""
        waiting = """()=>{const label=document.createRange(),rows=rects=>new Set([...rects].map(r=>Math.round(r.top))).size;
          label.selectNodeContents(document.querySelector('#pv-panel .vd-arm'));
          return [rows([...document.querySelectorAll('#pv-panel .vd-b')].map(b=>b.getBoundingClientRect())),rows(label.getClientRects())];}"""
        words = [{"key": "채택"}, {"key": "후보"}, {"key": "보류"}, {"key": "삭제", "confirm": True}]
        (self.fig.main.parent / "figures.limnverdicts.json").write_text(
            json.dumps({**WORDS, "verdicts": words, "page": True}, ensure_ascii=False), encoding="utf-8"
        )
        under = "([x,y])=>{const b=document.elementFromPoint(x,y).closest('button'); return b&&b.dataset.key;}"
        cases = [(lang, before) for lang in ("ko", "en") for before in ("", "채택")]
        for n, (lang, before) in enumerate(cases, 1):
            with self.subTest(lang=lang, before=before or "none"):
                if before:
                    self.verdict(n, before)
                have = len(self.pins())
                page = self.on(n_open=have, lang=lang, clock=clock_now(), **WIDE)
                self.to(page, n)
                box = page.locator('#pv-panel button[data-key="삭제"]').bounding_box()
                spot = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
                clock_still(page)
                page.mouse.click(*spot)
                self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), n)
                self.assertEqual(page.evaluate(under, spot), "삭제")
                for _ in range(3):  # the words' rows, and the lines of '삭제 확정'
                    self.assertEqual(page.evaluate(waiting), [1, 1])
                    page.evaluate("sizePageLines()")
                page.mouse.click(*spot)
                page.clock.resume()
                page.wait_for_function("n=>SAVING_LINES.size===0&&OPEN_ALL.length===n", arg=have + 1)
                self.assertEqual(self.pins()[max(self.pins())]["verdict"], "삭제")
                page.context.close()

    def test_the_lines_moving_keep_the_reason_field_with_its_caret_both_ways(self):
        """A reason being typed in the panel when the room falls past its bar: the field on the line under the page has the
        focus, the text and the caret, and digits typed on stay text - and the same on the way back. No verdict is saved."""
        page = self.on()
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("가나다")
        page.keyboard.press("ArrowLeft")
        for room, beside, more in ((320, False, "1"), (370, True, "2")):
            with self.subTest(beside=beside):
                self.resize(page, room)
                self.assertEqual(page.evaluate(SHAPE)["beside"], beside)
                self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
                page.keyboard.type(more)
        self.assertEqual(page.locator("#doc .pv-pop .pv-reason").input_value(), "가나12다")
        self.assertEqual(len(self.pins()), 1, "a digit typed on became a verdict")

    def test_a_rebuild_that_moves_the_lines_keeps_the_reason_field_with_its_caret_both_ways(self):
        """A reason typed in the panel on page 1, the caret one back from its end, when a new build with a page more and
        pages too wide for the panel arrives (the pages are built again): the field on the line under the page has the
        focus, the text and the caret, and digits typed on stay text - and the same when the next build brings the panel
        back. No verdict is saved. A popover's button focused before a rebuild has the focus after it; a focus put
        elsewhere (the PDF area) stays there. The rebuild took the field with the focus, which fell to nothing (#352)."""
        page = self.on()
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("가나다")
        page.keyboard.press("ArrowLeft")
        page.evaluate("()=>{window.M0=META;}")
        wide = (
            "()=>refreshDoc({...M0,pages:[...M0.pages,M0.pages[M0.pages.length-1]].map(p=>({...p,pt_w:p.pt_w*1.6}))})"
        )
        back = "()=>refreshDoc(M0)"
        for build, beside, more in ((wide, False, "1"), (back, True, "2")):
            with self.subTest(beside=beside):
                page.evaluate(build)
                settle(page)
                self.assertEqual(page.evaluate(SHAPE)["beside"], beside)
                self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
                page.keyboard.type(more)
        self.assertEqual(page.locator("#doc .pv-pop .pv-reason").input_value(), "가나12다")
        self.assertEqual(len(self.pins()), 1, "a digit typed on became a verdict")
        page.focus('#doc .pv-pop [data-act="pv-reason-close"]')
        page.evaluate(wide)
        settle(page)
        self.assertEqual(page.evaluate(FOCUS)["act"], "pv-reason-close")
        page.locator("#left").focus()
        page.evaluate(back)
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        self.assertEqual(page.locator("#doc .pv-pop .pv-reason").input_value(), "가나12다")

    def test_crossing_the_bar_mid_syllable_waits_for_the_syllable_both_ways(self):
        """A reason typed in the panel, '유' left composing, when the room falls past the bar: the lines stay beside the
        pages and the field is the same; committed, they move, and the field under the page has the focus and the text
        with the syllable once - the 1 typed on is text. The same on the way back. Moved at once, the composition ended
        with the old field and the input method's commit came on top of the text carried over: '묶이는 이유유' (#352)."""
        page = self.on()
        cdp = page.context.new_cdp_session(page)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("묶이는 이")
        same = "()=>document.querySelector('#doc .pv-pop .pv-reason')===window.FIELD"
        want = "묶이는 이"
        for room, beside, more in ((320, False, "1"), (370, True, "2")):
            with self.subTest(beside=beside):
                page.evaluate("()=>{window.FIELD=document.querySelector('#doc .pv-pop .pv-reason');}")
                ime_compose(cdp, "ㅇ", "유")
                self.resize(page, room)
                self.assertEqual((page.evaluate(SHAPE)["beside"], page.evaluate(same)), (not beside, True))
                ime_commit(cdp, "유")
                page.wait_for_function("b=>IS_BESIDE_PAGES===b", arg=beside)
                settle(page)
                self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
                page.keyboard.type(more)
                want += "유" + more
                self.assertEqual(page.locator(FIELD).input_value(), want)
        self.assertEqual(len(self.pins()), 1, "a digit typed on became a verdict")

    def reason_composing(self, page):
        """'묶이는 이' typed in a reason in the panel and '유' left composing when the room falls past the bar: the lines
        stay beside the pages (above). The page's clock then stands still (clock_still - the page opened with one): what
        waits and the key's hold come only as the test runs it. The CDP session and the pin."""
        cdp = page.context.new_cdp_session(page)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("묶이는 이")
        (pid,) = self.pins()
        ime_compose(cdp, "ㅇ", "유")
        self.resize(page, 320)
        clock_still(page)
        return cdp, pid

    def moved_with_the_reason(self, page, pid):
        """The lines have moved: the field under the page has the focus and '묶이는 이유', and nothing is written."""
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
        self.assertEqual(page.locator(FIELD).input_value(), "묶이는 이유")
        self.assertEqual(self.pins()[pid]["note"], "", "the reason was written")

    def test_crossing_the_bar_waits_for_the_key_that_ended_the_syllable(self):
        """The reason composing when the room falls past the bar (reason_composing). The Enter goes down, the input
        method commits '유' and hands the Enter on: the lines still stay while that key is down, 400 ms on the page's
        clock, and the Enter adds nothing. Up, they move at once - not at the pins' next poll, which draws the lines
        again: the field under the page has the focus and '묶이는 이유', nothing written. Moved at the commit, the Enter
        handed on came to the new field as the viewer's: it wrote the reason and closed the popover."""
        page = self.on(clock=clock_now(), **WIDE)
        cdp, pid = self.reason_composing(page)
        ime_end_held(page, cdp, "Enter", "유")
        page.clock.run_for(400)
        self.assertTrue(page.evaluate(SHAPE)["beside"], "the lines moved while the key was down")
        ime_key_up(cdp, "Enter")
        page.clock.run_for(1)  # the look the release starts, and nothing else
        self.assertFalse(page.evaluate("IS_BESIDE_PAGES"), "the lines stayed beside the pages")
        page.clock.resume()
        settle(page)
        self.moved_with_the_reason(page, pid)

    def release_never_comes(self, name, code):
        """As above, but the Enter's keyup never comes while the field keeps the focus (an input method may keep the
        release); name and code: what the browser says of the key the input method takes (ime_key_down), code '' also
        for the one handed on. On the page's clock the lines stay beside the pages until app/state.ts IME_HOLD_MS has passed
        with no event of that key - 1 ms short of it they are there - and move at it, at once: the field under the page
        has the focus and '묶이는 이유', nothing written. Held until that key's release, the lines stayed beside the pages
        for good; let go at the bound with nothing looking again then, they waited for the next drawing."""
        page = self.on(clock=clock_now(), **WIDE)
        cdp, pid = self.reason_composing(page)
        ime_end_held(page, cdp, "Enter", "유", name=name, code=code)
        hold = page.evaluate("IME_HOLD_MS")
        page.clock.run_for(hold - 1)
        self.assertTrue(page.evaluate(SHAPE)["beside"], "the lines moved while the key was down")
        page.clock.run_for(2)  # the bound, and the look it starts (a 0 ms timer set in a timer: 1 ms on)
        self.assertFalse(page.evaluate("IS_BESIDE_PAGES"), "the lines stayed beside the pages")
        page.clock.resume()
        settle(page)
        self.moved_with_the_reason(page, pid)

    def test_the_lines_move_when_the_release_never_comes(self):
        self.release_never_comes("Process", None)

    def test_the_lines_move_when_the_release_of_a_key_with_no_name_never_comes(self):
        """The same where the browser names no key (Android's 'Unidentified', no code)."""
        self.release_never_comes("Unidentified", "")

    def test_a_rebuild_keeps_the_reading_page_and_the_reason_in_the_panel(self):
        """A reason typed in the panel on page 5, the reading line 30px above the page's end, when a new build with a page
        more builds the pages again: page 5 is still read, its popover open with the text and the focus, nothing written.
        Read from the new column before the summaries under the pages above were back, the reading page was page 6: the
        reason was moved on from, written and closed, and the focus fell to nothing (#352)."""
        page = self.on()
        h = page.evaluate("()=>document.getElementById('p5').getBoundingClientRect().height")
        self.to(page, 5, 160 - h + 30)
        self.assertEqual(page.evaluate("readingPageWithLine()"), 5)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("다섯째 쪽")
        (pid,) = self.pins()
        page.evaluate("()=>refreshDoc({...META,pages:META.pages.concat(META.pages.slice(-1))})")
        settle(page)
        got = page.evaluate(
            "()=>[readingPageWithLine(),!!REASON_SESSION&&REASON_SESSION.page,isReasonField(document.activeElement)]"
        )
        self.assertEqual(got, [5, 5, True])
        self.assertEqual(page.locator(FIELD).input_value(), "다섯째 쪽")
        self.assertEqual(self.pins()[pid]["note"], "", "the half text was written")

    def test_a_confirm_word_keeps_its_place_where_the_words_stand_in_two_rows(self):
        """Five words, two of them pressed twice - 교체안 at the end of the first row, or with a word after it in it -, in the panel
        and on a 320px phone's line, in Korean and English: their two rows stay as they are while one waits for its second
        press, so two presses at one spot save the word pressed. Every other word is where it was and as wide; the waiting one
        starts where it did, no narrower, and its label stays inside it. '교체안 확정', wider than '교체안', went down a row, 보류
        stretched into its place, and the second press saved 보류."""
        phone = {"viewport": {"width": 320, "height": 720}, "is_mobile": True, "has_touch": True}
        self.verdict(1, "채택")  # its check makes the words take two rows on the phone too
        at = """()=>[...document.querySelectorAll('#doc .pv[data-page="1"] .vd-b')].map(word=>{const box=word.getBoundingClientRect();
          return [word.dataset.key,Math.round(box.left),Math.round(box.top),Math.round(box.width)];})"""
        label = """()=>{const word=document.querySelector('#doc .pv[data-page="1"] .vd-b.armed'),box=word.getBoundingClientRect(),range=document.createRange();
          range.selectNodeContents(word.querySelector('.vd-arm')); return [...range.getClientRects()].map(row=>[row.left-box.left,box.right-row.right,row.top-box.top,box.bottom-row.bottom].map(Math.round));}"""
        orders = ("채택", "조건부", "보류", "교체안", "삭제"), ("채택", "교체안", "조건부", "보류", "삭제")
        for order, device in itertools.product(orders, (WIDE, phone)):
            words = [{"key": key, "confirm": key in ("교체안", "삭제")} for key in order]
            (self.fig.main.parent / "figures.limnverdicts.json").write_text(
                json.dumps({**WORDS, "verdicts": words, "page": True}, ensure_ascii=False), encoding="utf-8"
            )
            for lang in ("ko", "en"):
                for key in ("교체안", "삭제"):
                    with self.subTest(second=order[1], width=device["viewport"]["width"], lang=lang, key=key):
                        have = len(self.pins())
                        page = self.on(n_open=have, lang=lang, clock=clock_now(), **device)
                        press = page.touchscreen.tap if device is phone else page.mouse.click
                        rest = page.evaluate(at)
                        self.assertEqual(len({top for _, _, top, _ in rest}), 2, rest)
                        box = page.locator('#doc .pv[data-page="1"] button[data-key="%s"]' % key).bounding_box()
                        spot = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
                        clock_still(page)
                        press(*spot)
                        self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.key"), key)
                        armed = page.evaluate(at)
                        self.assertEqual([w[:3] for w in armed], [w[:3] for w in rest])
                        self.assertEqual([w for w in armed if w[0] != key], [w for w in rest if w[0] != key])
                        self.assertGreaterEqual(
                            dict((w[0], w[3]) for w in armed)[key], dict((w[0], w[3]) for w in rest)[key]
                        )
                        rows = page.evaluate(label)
                        self.assertTrue(rows and all(min(row) >= 1 for row in rows), rows)
                        press(*spot)
                        page.clock.resume()
                        page.wait_for_function("n=>SAVING_LINES.size===0&&OPEN_ALL.length===n", arg=have + 1)
                        made = max(self.pins())
                        self.assertEqual(self.pins()[made]["verdict"], key)
                        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                        page.context.close()

    def test_no_row_of_the_panels_state_begins_or_ends_with_a_dot(self):
        """Page 1 with no verdict, 2 with Bob's, 3 with Bob's and Alice's over it, 4 with Alice's in the hands of an agent of a
        long name, in Korean and English: at rest and while 삭제 waits for its second press, every dot of the panel's state
        stands between two things said on its row. The sentence of the wait went to a row of its own with its dot before it, and
        so did the agent's name with the dot after it."""
        self.verdict(2, "채택", who=BOB)
        self.verdict(3, "채택", who=BOB)
        self.verdict(3, "보류")
        self.call("POST", "/api/pins/%d/claim" % self.verdict(4, "보류"), {}, LONG_AGENT)
        for lang in ("ko", "en"):
            page = self.on(n_open=4, lang=lang)
            for n in range(1, 5):
                with self.subTest(lang=lang, page=n):
                    self.to(page, n)
                    rest = page.evaluate(LOOSE_DOTS)
                    page.locator('#pv-panel button[data-key="삭제"]').click()
                    settle(page)
                    self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), n)
                    armed = page.evaluate(LOOSE_DOTS)
                    page.keyboard.press("Escape")
                    self.assertEqual((rest, armed), ([], []))
            page.context.close()

    def test_the_lines_moving_keep_the_save_chip_and_the_reading_spot(self):
        """A chip in the panel when the room falls past its bar stands on the page's line, its undo still there; page 3,
        read from a third of the way down, stays where it is in both directions."""
        page = self.on()
        self.to(page, 3, off=-300)
        page.locator('#pv-panel button[data-key="보류"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        at = "()=>Math.round(document.getElementById('p3').getBoundingClientRect().top-document.querySelector('#left').getBoundingClientRect().top)"
        was = page.evaluate(at)
        self.resize(page, 320)
        self.assertFalse(page.evaluate(SHAPE)["beside"])
        self.assertTrue(
            page.evaluate("()=>!!document.querySelector('#doc .pgw>.pv[data-page=\"3\"]>.nt-chip')"),
            "the chip was lost",
        )
        self.assertLess(abs(page.evaluate(at) - was), 3)
        self.resize(page, 370)
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        self.assertTrue(page.evaluate(PANEL)["chip"], "the chip did not come back to the panel")
        self.assertLess(abs(page.evaluate(at) - was), 3)

    def test_a_draft_on_another_page_shows_on_its_summary_and_its_view_brings_it_to_the_panel(self):
        """A folded draft on page 3, page 1 read: the panel does not show page 3, so its summary says '초안 있음'; [보기] on
        the status line's way (showDraftLine) brings page 3 to the panel with the focus on the mark."""
        page = self.on()
        self.to(page, 3)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("쓰다 둔 이유")
        page.locator('#pv-panel [data-act="pv-reason-fold"]').click()
        settle(page)
        self.to(page, 1)
        # Its text, not its rendering: a row more than a view away is skipped (.pv-far), and a skipped row's innerText is ''.
        self.assertIn("초안 있음", page.locator('#doc .pv-sum[data-page="3"]').text_content())
        self.assertNotIn("초안 있음", page.locator('#doc .pv-sum[data-page="2"]').text_content())
        page.evaluate("showDraftLine(3)")
        settle(page)
        self.assertEqual(page.evaluate(PANEL)["page"], 3)
        self.assertEqual(page.evaluate("()=>document.activeElement.classList.contains('pv-draft')"), True)

    def test_the_pressed_words_context_stands_under_the_panel_and_brings_no_scroll_bar(self):
        """The pressed word with the keyboard's focus: its context shows under the panel, whole, and the panel keeps its size
        and does not scroll: a scroller clipped it there and a scroll bar narrowed the rows."""
        self.verdict(1, "채택")
        page = self.on(n_open=1)
        page.evaluate("()=>{const p=document.getElementById('pv-panel'); window.__w=p.clientWidth;}")
        page.locator('#pv-panel button[data-key="보류"]').focus()
        page.keyboard.press("Shift+Tab")
        settle(page)
        got = page.evaluate(
            """()=>{const p=document.getElementById('pv-panel'),h=p.querySelector('.pv-onhint'),r=p.getBoundingClientRect(),b=h.getBoundingClientRect(),m=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
              return {shown:b.height>0&&b.top>=r.bottom,top:!!m,overflow:getComputedStyle(p).overflowY,same:p.clientWidth===window.__w};}"""
        )
        self.assertEqual(got, {"shown": True, "top": True, "overflow": "visible", "same": True})

    def test_a_panel_taller_than_the_area_scrolls_inside_and_keeps_its_last_control_reachable(self):
        """A 400px window with the reason popover open: the panel is no taller than the PDF area shows and scrolls, so [저장]
        can be reached; closed again, its chip gone, it no longer scrolls."""
        page = self.on(viewport={"width": 1920, "height": 400})
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        settle(page)
        got = page.evaluate(
            """()=>{const p=document.getElementById('pv-panel'),L=document.querySelector('#left').getBoundingClientRect(),r=p.getBoundingClientRect();
              return {tall:p.classList.contains('pv-tall'),inside:r.bottom<=L.bottom,scrolls:p.scrollHeight>p.clientHeight};}"""
        )
        self.assertEqual(got, {"tall": True, "inside": True, "scrolls": True})
        page.locator('#pv-panel [data-act="pv-reason-save"]').scroll_into_view_if_needed()
        self.assertTrue(page.locator('#pv-panel [data-act="pv-reason-save"]').is_visible())
        page.evaluate(
            "()=>{document.activeElement.blur(); closeReasonPopover(false); NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);});}"
        )
        settle(page)
        self.assertFalse(page.evaluate("()=>document.getElementById('pv-panel').classList.contains('pv-tall')"))

    def test_the_summary_and_the_panel_speak_english(self):
        """In English the summary reads 'p. 1 · No verdict', its name says what a press does, and the panel's own words are
        the state's."""
        page = self.on(lang="en")
        s = page.locator('#doc .pv-sum[data-page="1"]')
        self.assertIn("No verdict", s.inner_text())
        self.assertEqual(s.get_attribute("aria-label"), "p. 1 · PL11 · No verdict · show in the verdict panel")
        self.assertIn("No verdict", page.evaluate(PANEL)["text"])


# Where the PDF area stands, the page read, and the reason field if it has the focus: its text, whether it is read-only, its
# selection.
STILL = """()=>{const L=document.querySelector('#left'),f=document.activeElement,r=isReasonField(f);
  return {top:Math.round(L.scrollTop),left:Math.round(L.scrollLeft),page:readingPageWithLine(),field:r,
    text:r?f.value:null,readOnly:r?f.readOnly:null,sel:r?[f.selectionStart,f.selectionEnd]:null};}"""
# Records, from here on, each keydown's isComposing and, once every handler has had it, whether its default was dropped.
KEYDOWNS = """()=>{window.__kd=[]; addEventListener('keydown',e=>{window.__kd.push({key:e.key,composing:e.isComposing,
  dropped:e.defaultPrevented});});}"""


class ReasonFieldKeys(PanelBase):
    """The reason field and the keys pressed in it (docs/handbook/viewer.md §키와 초점 **글 칸의 스크롤 키**). The keys are
    this host's (Playwright's press); MAC makes the viewer and Chromium take them as macOS does from any host
    (MAC_PLATFORM, mac_press)."""

    MAC = False

    def setUp(self):
        super().setUp()
        self.sessions: dict = {}  # a page's CDP session for mac_press

    def on(self, doc="fig", n_open=0, lang="ko", **device):
        if self.MAC:
            device = {**(device or WIDE), "init": MAC_PLATFORM}
        return super().on(doc, n_open, lang, **device)

    def press(self, page, combo):
        """Press combo on the focused element as this class's host gives it."""
        if not self.MAC:
            page.keyboard.press(combo)
            return
        if page not in self.sessions:
            self.sessions[page] = page.context.new_cdp_session(page)
        mac_press(self.sessions[page], combo)

    def reason(self, page, n):
        """Page n read, its verdict taken (채택) and its reason field opened with the focus - in the panel or under the page,
        wherever the line is."""
        self.to(page, n)
        line = "#pv-panel" if page.evaluate("!!IS_BESIDE_PAGES") else '#doc .pv[data-page="%d"]' % n
        page.locator(line + ' button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator(line + ' [data-act="pv-reason-open"]').click()
        page.wait_for_function("()=>isReasonField(document.activeElement)")

    def hold_edit(self, page):
        """The next edits held unanswered for as long as the test presses keys. The viewer gives a write to a pin up after
        API_WAIT.SAVE, ten seconds, and makes the field writable again: sixteen keys took 6.6s on a fast machine and more
        than the ten on a macOS runner, so the limit is lifted here (test_viewer_pin_write_wait.py is what tests it)."""
        page.evaluate("()=>{API_WAIT.SAVE=600000;}")
        self.held_edit = []


class ReasonFieldStill(ReasonFieldKeys):
    """A key that would move the pages, pressed in the reason field while a syllable is composing or while its save is out,
    moves nothing and leaves the field as it was (#452)."""

    def test_a_scroll_key_mid_syllable_moves_nothing_and_the_syllable_lands(self):
        """'가' typed in the reason field on page 3, then for each scroll key the host does not give a field (PageUp and
        PageDown; Home and End as well on macOS) a syllable left composing and the key pressed: the key comes marked
        composing, the PDF area moves 0px, page 3 is still read and the field keeps the focus - and the composition: the
        syllable committed after the key lands in place, and so does the next one.

        Unhandled, the browser scrolled with a key marked composing - the viewer left it to the input method, which
        does not scroll: Home took the area to its top (-2208px at 1920x1080, page 3 to page 1, the field gone) and End
        to its end, and PageUp and PageDown moved it on both hosts (+194 and +873)."""
        page = self.on()
        cdp = page.context.new_cdp_session(page)
        self.reason(page, 3)
        page.keyboard.type("가")
        keys = ("Home", "End", "PageUp", "PageDown") if page.evaluate("IS_MAC") else ("PageUp", "PageDown")
        page.evaluate(KEYDOWNS)
        moved, text = {}, "가"
        syllables = (("ㄴ", "나"), ("ㄷ", "다"), ("ㄹ", "라"), ("ㅁ", "마"))[: len(keys)]
        for key, (jamo, syllable) in zip(keys, syllables, strict=True):
            ime_compose(cdp, jamo, syllable)
            at = page.evaluate(STILL)
            self.press(page, key)
            page.wait_for_function(RESTING, polling="raf", timeout=10000)
            now = page.evaluate(STILL)
            moved[key] = (now["top"] - at["top"], now["page"], now["field"])
            ime_commit(cdp, syllable)
            text += syllable
        self.assertEqual(moved, dict.fromkeys(keys, (0, 3, True)))
        self.assertEqual([(k["key"], k["composing"]) for k in page.evaluate("window.__kd")], [(k, True) for k in keys])
        settle(page)
        self.assertEqual(page.evaluate(STILL)["text"], text)

    def test_a_moving_key_while_the_reason_is_saved_moves_nothing(self):
        """'가나' written in the reason field on page 2 and Enter pressed with the save held: the field is read-only and keeps
        the focus. With the pages zoomed wider than the area (1440x900, 1.6 times the fit) and scrolled halfway sideways,
        each of the arrows, Space, Shift+Space, Home, End, PageUp and PageDown moves the area 0px either way, and the field
        stays with its text and its caret where it stood. Shift+Home is left to the field: in a read-only field Shift with a moving key
        moves nothing outside (Firefox extends the selection, Chromium keeps it).

        A read-only field takes no caret key, so Chromium gave these to the area: the arrows 40px (the side ones
        sideways), Space +715, Shift+Space -715 with the field gone, and Home and End on Linux -1671 and +9684 with the
        field gone. Firefox moved only the caret."""
        page = self.on(viewport={"width": 1440, "height": 900})
        page.evaluate("zoomTo(PAGE_SCALE*1.6)")
        settle(page)
        self.reason(page, 2)
        page.keyboard.type("가나")
        self.hold_edit(page)
        page.keyboard.press("Enter")
        page.wait_for_function("()=>isReasonField(document.activeElement)&&document.activeElement.readOnly")
        page.evaluate("()=>{const L=document.querySelector('#left'); L.scrollLeft=(L.scrollWidth-L.clientWidth)/2;}")
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        first = at = page.evaluate(STILL)
        self.assertGreater(at["left"], 40, "the pages are not wider than the area")
        keys = (
            "ArrowUp",
            "ArrowDown",
            "ArrowLeft",
            "ArrowRight",
            "Space",
            "Shift+Space",
            "Home",
            "End",
            "PageUp",
            "PageDown",
        )
        moved = {}
        for key in keys:
            self.press(page, key)
            page.wait_for_function(RESTING, polling="raf", timeout=10000)
            now = page.evaluate(STILL)
            moved[key] = (now["top"] - at["top"], now["left"] - at["left"], now["field"], now["sel"])
            at = now
        self.assertEqual(moved, dict.fromkeys(keys, (0, 0, True, first["sel"])))
        self.assertEqual((at["text"], at["readOnly"], at["page"]), ("가나", True, 2))
        page.evaluate(KEYDOWNS)
        self.press(page, "Shift+Home")
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        now = page.evaluate(STILL)
        self.assertEqual(page.evaluate("window.__kd.map(k=>k.dropped)")[-1:], [False])
        self.assertEqual((now["top"] - at["top"], now["left"] - at["left"], now["field"]), (0, 0, True))
        self.release(self.held_edit)


class ReasonFieldStillMac(ReasonFieldStill):
    """The same on macOS, from any host: Home and End are no field's keys there either."""

    MAC = True


class ReasonFieldStillFirefox(ReasonFieldStill):
    """The same in Firefox, which moved nothing outside the field in either case; it moved the read-only field's caret."""

    BROWSER_ENGINE = "firefox"

    def test_a_scroll_key_mid_syllable_moves_nothing_and_the_syllable_lands(self):
        """Playwright drives no input method in Firefox, so this reads the viewer's answer to a keydown marked composing in
        the reason field: PageUp and PageDown (Home and End as well on macOS) have their default dropped."""
        page = self.on()
        self.reason(page, 3)
        page.keyboard.type("가")
        keys = ["Home", "End", "PageUp", "PageDown"] if page.evaluate("IS_MAC") else ["PageUp", "PageDown"]
        dropped = page.evaluate(
            """keys=>keys.map(k=>{const e=new KeyboardEvent('keydown',{key:k,code:k,isComposing:true,bubbles:true,
              cancelable:true}); document.activeElement.dispatchEvent(e); return e.defaultPrevented;})""",
            keys,
        )
        self.assertEqual(dropped, [True] * len(keys))


# Forty lines for the reason field, which shows 106px of their 728 and scrolls (verdict-reason.css, max-height 9em).
LONG = "\n".join("이유 %02d 줄: 칸보다 긴 글의 키" % i for i in range(1, 41))
# The focused reason field's scroll, caret and text, and where the PDF area stands and the page it reads.
FIELD_AT = """()=>{const L=document.querySelector('#left'),f=document.activeElement,r=isReasonField(f);
  return {top:Math.round(L.scrollTop),left:Math.round(L.scrollLeft),page:readingPageWithLine(),field:r,readOnly:r?f.readOnly:null,
    scroll:r?Math.round(f.scrollTop):null,caret:r?f.selectionStart:null,text:r?f.value:null,
    over:r?f.scrollHeight-f.clientHeight:null};}"""
# Scrolls the focused field to its top, its middle or its end, with the caret on the line there (inside it in the middle).
FIELD_TO = """w=>{const f=document.activeElement,max=f.scrollHeight-f.clientHeight,n=f.value.length,mid=f.value.indexOf('이유 20')+3;
  if(w==='top'){f.setSelectionRange(0,0); f.scrollTop=0;} else if(w==='mid'){f.setSelectionRange(mid,mid); f.scrollTop=Math.round(max/2);}
  else {f.setSelectionRange(n,n); f.scrollTop=max;}}"""
# Whether the PDF area and the focused field have rested for ten frames (a key's smooth scroll is over).
BOTH_RESTING = """() => {const L = document.querySelector('#left'), f = document.activeElement, v = [L.scrollTop, L.scrollLeft, f ? f.scrollTop : -1].join();
  const w = window.__rest2 || (window.__rest2 = {v: '', n: 0}); if (v === w.v) w.n++; else {w.v = v; w.n = 0;}
  if (w.n < 10) return false; window.__rest2 = null; return true;}"""
# The keys that scroll a field up: the rest of the moving keys scroll it down.
UP_KEYS = ("ArrowUp", "PageUp", "Home", "Shift+Space")


class ReasonFieldLong(ReasonFieldKeys):
    """The reason field holds more than it shows, and a key pressed in it moves no page at the field's ends either (#455,
    docs/handbook/viewer.md §키와 초점 **글 칸의 스크롤 키**). Such a field is left a key only while it can still scroll
    that way, and it scrolls itself; at its end Chromium gave the key to the scroller outside."""

    maxDiff = None  # a failure names every key that moved the pages

    def long_reason(self, page, n=4):
        """Page n read, its verdict taken and its reason field focused with LONG, which it scrolls."""
        self.reason(page, n)
        page.locator("#doc .pv-reason:focus").fill(LONG)
        self.assertGreater(page.evaluate(FIELD_AT)["over"], 300, "the reason field does not scroll")

    def pressed(self, page, where, key, n=4):
        """Page n brought to the reading line (no settle(): a held save would keep it waiting) and the field scrolled to
        where; key pressed. -> (the field and the area before, after, whether the key's default was dropped)."""
        if n:
            page.evaluate(TO, [n, 16])
        page.evaluate(FIELD_TO, where)
        page.wait_for_function(BOTH_RESTING, polling="raf", timeout=10000)
        at = page.evaluate(FIELD_AT)
        self.press(page, key)
        page.wait_for_function(BOTH_RESTING, polling="raf", timeout=10000)
        return at, page.evaluate(FIELD_AT), page.evaluate("window.__kd[window.__kd.length-1].dropped")

    def test_a_long_reasons_page_keys_and_its_ends_move_no_page(self):
        """1920x1080, page 4's reason field with forty lines, 106px of 728 shown. Scrolled to its end, PageDown; to its top,
        PageUp; in its middle, either; on macOS Home at its top and End at its end: the PDF area moves 0px, page 4 is still
        read, and the field keeps the focus, its scroll and its caret. The field's own keys stay its own: ArrowUp at its end
        and ArrowDown at its top move the caret, and in its middle Home and End move the caret (Linux) or scroll the field
        to its top and end (macOS), the area still.

        Left to the browser, Chromium gave PageDown at the end to the area (+873px, as the issue had it) and PageUp at the
        top (-873, page 4 to 3, the field gone), Home at the top -3312 and End at the end +4034 on macOS. In the middle a
        writable field's PageUp and PageDown moved the caret a page and lined it up with the area's top: +226 each, the
        page keys even then no field's keys. Firefox moved nothing outside."""
        page = self.on()
        self.long_reason(page)
        page.evaluate(KEYDOWNS)
        mac = page.evaluate("IS_MAC")
        cases = [("end", "PageDown"), ("top", "PageUp"), ("mid", "PageDown"), ("mid", "PageUp")]
        cases += [("top", "Home"), ("end", "End")] if mac else []
        moved = {}
        for where, key in cases:
            at, now, dropped = self.pressed(page, where, key)
            moved[where, key] = (
                now["top"] - at["top"],
                now["page"],
                now["field"],
                now["scroll"] - at["scroll"] if now["field"] else None,
                now["caret"] == at["caret"],
                dropped,
            )
            if not now["field"]:
                break  # the key took the field away: the cases left cannot be pressed in it
        self.assertEqual(moved, dict.fromkeys(cases, (0, 4, True, 0, True, True)))
        own = {}
        for where, key in [("end", "ArrowUp"), ("top", "ArrowDown"), ("mid", "Home"), ("mid", "End")]:
            at, now, dropped = self.pressed(page, where, key)
            changed = now["caret"] != at["caret"] or now["scroll"] != at["scroll"]
            own[where, key] = (now["top"] - at["top"], now["page"], now["field"], changed, dropped)
            if mac and key in ("Home", "End"):
                self.assertEqual(now["scroll"], 0 if key == "Home" else now["over"], (key, now))
        self.assertEqual(own, dict.fromkeys(own, (0, 4, True, True, False)))
        self.assertEqual(page.evaluate(FIELD_AT)["text"], LONG)

    def test_a_long_reason_being_saved_moves_no_page_at_its_ends(self):
        """The same field with Enter pressed and its save held, so it is read-only. At its end ArrowDown, PageDown, Space and
        End, at its top ArrowUp, PageUp, Shift+Space and Home: the area moves 0px, page 4 is still read and the field stays,
        read-only, its scroll where it was. In its middle PageUp and PageDown scroll the field a page that way themselves
        and every other key is left to the field (Chromium scrolls it that way, or from 157 moves the caret that way), and
        the area still moves 0px.

        Left to the browser at the field's end, Chromium gave them to the area: ArrowDown +40px, PageDown and Space +873
        (Space took the reading page from 4 to 5 and the field went, as the issue had it), End +4034; at its top ArrowUp
        -40, PageUp and Shift+Space -873 (page 3), Home -3312 (page 1). Firefox moved nothing outside. In its middle Chrome
        157 moved the caret five lines on PageUp or PageDown and the area +188px on either (#481); up to 156 it scrolled
        the field only."""
        page = self.on()
        self.long_reason(page)
        self.hold_edit(page)
        page.keyboard.press("Enter")
        page.wait_for_function("()=>isReasonField(document.activeElement)&&document.activeElement.readOnly")
        page.evaluate(KEYDOWNS)
        ends = [("end", k) for k in ("ArrowDown", "PageDown", "Space", "End")]
        ends += [("top", k) for k in ("ArrowUp", "PageUp", "Shift+Space", "Home")]
        middle = [("mid", k) for _, k in ends]
        moved, ways, scrolled = {}, {}, {}
        for where, key in ends + middle:
            at, now, dropped = self.pressed(page, where, key)
            moved[where, key] = (now["top"] - at["top"], now["page"], now["field"], now["readOnly"], dropped)
            if not now["field"]:
                break  # the key took the field away
            # How far the field scrolled, or failing that how far its caret moved: Chromium up to 156 scrolled a read-only
            # field with its keys, 157 moves its caret instead and scrolls it only when the caret leaves what it shows.
            ways[where, key] = (now["scroll"] - at["scroll"]) or (now["caret"] - at["caret"])
            scrolled[where, key] = (now["scroll"] - at["scroll"], now["caret"] == at["caret"])
        page_keys = [("mid", "PageDown"), ("mid", "PageUp")]  # the viewer's in the middle too (#481)
        want = {
            **dict.fromkeys(ends, (0, 4, True, True, True)),
            **dict.fromkeys(middle, (0, 4, True, True, False)),
            **dict.fromkeys(page_keys, (0, 4, True, True, True)),
        }
        self.assertEqual(moved, want)
        self.assertEqual({c: d for c, d in ways.items() if c in ends}, dict.fromkeys(ends, 0))
        # On every engine the page keys scroll the field itself 7/8 of its 106px (92, within the 1px the field's scroll is
        # read rounded to: one macOS run read PageUp's -91), the caret where it stands.
        self.assertEqual(
            {
                c: (abs(d - (-92 if c[1] in UP_KEYS else 92)) <= 1, same)
                for c, (d, same) in scrolled.items()
                if c in page_keys
            },
            dict.fromkeys(page_keys, (True, True)),
            scrolled,
        )
        if self.BROWSER_ENGINE == "chromium":
            self.assertEqual(
                {c: (d < 0 if c[1] in UP_KEYS else d > 0) for c, d in ways.items() if c in middle},
                dict.fromkeys(middle, True),
                ways,
            )
        self.assertEqual(page.evaluate(FIELD_AT)["text"], LONG)
        self.release(self.held_edit)

    def test_a_long_reason_being_saved_moves_no_zoomed_page_sideways(self):
        """1440x900, the pages zoomed to 1.6 times the fit and scrolled halfway sideways, the reason field under page 2 long
        and read-only while its save is held: ArrowLeft and ArrowRight, at the field's top, middle and end, move the area 0px
        either way. The field wraps its lines and has no width to scroll, so Chromium gave them to the area: 40px sideways
        at any height of the field."""
        page = self.on(viewport={"width": 1440, "height": 900})
        page.evaluate("zoomTo(PAGE_SCALE*1.6)")
        settle(page)
        self.long_reason(page, 2)
        self.hold_edit(page)
        page.keyboard.press("Enter")
        page.wait_for_function("()=>isReasonField(document.activeElement)&&document.activeElement.readOnly")
        page.evaluate("()=>{const L=document.querySelector('#left'); L.scrollLeft=(L.scrollWidth-L.clientWidth)/2;}")
        page.wait_for_function(BOTH_RESTING, polling="raf", timeout=10000)
        self.assertGreater(page.evaluate(FIELD_AT)["left"], 40, "the pages are not wider than the area")
        page.evaluate(KEYDOWNS)
        cases = [(w, k) for w in ("top", "mid", "end") for k in ("ArrowLeft", "ArrowRight")]
        moved = {}
        for where, key in cases:
            at, now, dropped = self.pressed(page, where, key, n=0)
            moved[where, key] = (now["left"] - at["left"], now["top"] - at["top"], now["field"], dropped)
            if not now["field"]:
                break  # the key took the field away
        self.assertEqual(moved, dict.fromkeys(cases, (0, 0, True, True)))
        self.release(self.held_edit)


class ReasonFieldLongMac(ReasonFieldLong):
    """The same on macOS, from any host: Home and End scroll the field there, and at its ends they are dropped too."""

    MAC = True


class ReasonFieldLongFirefox(ReasonFieldLong):
    """The same in Firefox, which moved nothing outside the field at its ends or in its middle; this reads which keys the
    viewer drops there, the same as in Chromium."""

    BROWSER_ENGINE = "firefox"


class PanelViewer(PanelBase):
    """A viewer reads the panel and makes no verdict."""

    WHO = CAROL_VIEWER

    def test_a_viewer_reads_the_panel_without_words(self):
        """The panel says the page's verdict and has no word; the summary still says it and still brings its page."""
        member_add(ps.APP.C.state, CAROL_VIEWER["Tailscale-User-Login"], "viewer")
        pid = self.verdict(2, "채택")
        page = self.on(n_open=1)
        page.locator('#doc .pv-sum[data-page="2"]').click()
        settle(page)
        got = page.evaluate(PANEL)
        self.assertEqual((got["page"], got["words"]), (2, []), got)
        self.assertIn("판정 #%d 채택" % pid, got["text"])


WORD = '#doc .pv[data-page="%d"] button[data-key="%s"]'
LINE_ACT = '#doc .pv[data-page="%d"] [data-act="%s"]'
FIELD = "#doc .pv-pop .pv-reason"
LAYOUTS = (("beside", WIDE), ("under", {"viewport": {"width": 1400, "height": 850}}))


class TheLinesMove(PanelBase):
    """The room crossing its bar with something in hand: every line goes and comes, and nothing the person has goes with them.
    Page 5's top stands 150px under the area's top, so the reading line is 10px into it, and the 4px each block changes by
    puts that line on page 4 unless the spot is kept first."""

    def typed(self, page, n=5, text="쓰다 만 이유"):
        """Alice's 채택 on page n by the panel, a reason typed with the caret one back from its end; the pin's id."""
        page.evaluate(TO, [n, 150])
        settle(page)
        self.assertEqual(page.evaluate("readingPageWithLine()"), n)
        page.locator(WORD % (n, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator(LINE_ACT % (n, "pv-reason-open")).click()
        page.keyboard.type(text)
        page.keyboard.press("ArrowLeft")
        (pid,) = self.pins()
        return pid

    def holds(self, page, pid, beside, text, n=5):
        """The popover crossed: where the lines are now, the field has the focus and the text, nothing was written, the page
        read is the same and no write is out. Digits typed on go into the text."""
        self.assertEqual(page.evaluate(SHAPE)["beside"], beside)
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
        self.assertEqual(page.locator(FIELD).input_value(), text)
        self.assertEqual(page.evaluate("readingPageWithLine()"), n)
        self.assertEqual(self.pins()[pid]["note"], "", "the half text was written")

    def test_a_quick_round_trip_after_a_saved_reason_keeps_the_reading_page_where_it_stands(self):
        """A digit's 채택 on page 5 and its reason saved by Enter (the focus on 'Enter 이유 쓰기'), then the window narrowed past
        the bar and widened again 100ms later: at every step page 5 is the reading page and stands where it stood (±2px), and
        the focus stays on page 5's reason control, in the panel again, as with a slow resize (#338). Releasing the blocks
        fitPageLines had held changed the reading page's own block, which stopped the area's scroll anchoring, so the lines above
        moved the view (75 read 70 in a real document)."""
        page = self.on()
        page.evaluate("setSide(false)")
        settle(page)
        page.evaluate(TO, [5, 150])
        settle(page)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_function("()=>document.activeElement.dataset.act==='pv-reason-open'")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_selector(FIELD)
        page.keyboard.type("빠른 왕복")
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.some(p=>p.note==='빠른 왕복')")
        settle(page)
        top = page.evaluate("()=>document.getElementById('p5').getBoundingClientRect().top")
        seen = []
        for width in (1400, 1920):
            page.set_viewport_size({"width": width, "height": 1080})
            page.wait_for_timeout(100)
            seen.append(
                (
                    page.evaluate("readingPageWithLine()"),
                    page.evaluate("()=>document.getElementById('p5').getBoundingClientRect().top"),
                )
            )
        settle(page)
        seen.append(
            (
                page.evaluate("readingPageWithLine()"),
                page.evaluate("()=>document.getElementById('p5').getBoundingClientRect().top"),
            )
        )
        for n, y in seen:
            self.assertEqual(n, 5, seen)
            self.assertLess(abs(y - top), 2.5, seen)
        self.assertEqual(page.evaluate(SHAPE)["beside"], True)
        focus = page.evaluate(FOCUS) or {}
        self.assertEqual((focus.get("act"), focus.get("page"), focus.get("panel")), ("pv-reason-open", 5, True), focus)

    def test_lines_above_that_change_height_across_a_fitting_pass_leave_the_reading_page_where_it_stands(self):
        """Under the pages (1400), page 5 read: the lines of pages 1-3 are skipped far above with a stale drawn height
        (--pv-h 300px), and every line is fitted again (fitPageLines). The pass lays them out at their real height; page 5 stands
        where it stood. The pass held every block, the reading page's included, and letting that block go stopped the area's
        scroll anchoring just as the lines above shrank: the view moved by what they lost."""
        page = self.on(viewport={"width": 1400, "height": 850})
        page.evaluate(TO, [5, 150])
        settle(page)
        far = "()=>[1,2,3].map(n=>document.querySelector('#doc .pv[data-page=\"'+n+'\"]').classList.contains('pv-far'))"
        page.wait_for_function(far + ".every(Boolean)")
        page.evaluate(
            "()=>[1,2,3].forEach(n=>document.querySelector('#doc .pv[data-page=\"'+n+'\"]').style.setProperty('--pv-h','300px'))"
        )
        settle(page)
        top = page.evaluate("()=>document.getElementById('p5').getBoundingClientRect().top")
        page.evaluate("()=>fitPageLines($$('#doc .pgw>.pv'))")
        got = page.evaluate("()=>[document.getElementById('p5').getBoundingClientRect().top, readingPageWithLine()]")
        self.assertLess(abs(got[0] - top), 2.5, (top, got))
        self.assertEqual(got[1], 5)

    def test_letting_held_blocks_go_at_a_touch_screens_top_keeps_the_top(self):
        """A touch screen at the very top (scrollTop 0), page 1 a short strip above the reading line, so page 2 is the page
        read: page 1's line grows while its block is held (keepLineBlocks), and letting it go (letLineBlocks) leaves the area at
        its top, as restoreAnchor keeps a touch screen's top. Kept by page 2's place, it scrolled 50px off the top."""
        (self.pages_dir / "page-1.png").write_bytes(blank_png(1275, 150))
        page = self.on(viewport={"width": 1400, "height": 850}, is_mobile=True, has_touch=True, device_scale_factor=1)
        page.evaluate("()=>{document.querySelector('#left').scrollTop=0;}")
        settle(page)
        self.assertEqual(
            page.evaluate(
                "()=>[COARSE_POINTER_QUERY.matches, topAnchor(readingDepth(document.querySelector('#left'))).page]"
            ),
            [True, 2],
        )
        got = page.evaluate(
            """()=>{const L=document.querySelector('#left'),l=document.querySelector('#doc .pv[data-page="1"]'),kept=keepLineBlocks([l]);
              l.style.minHeight=(l.getBoundingClientRect().height+50)+'px'; letLineBlocks(kept); return [L.scrollTop, kept.length];}"""
        )
        self.assertEqual(got, [0, 0])

    def test_a_focused_control_lands_on_the_same_control_of_the_moved_line_both_ways(self):
        """Page 5's 채택 saved by a press, the focus on [이유 추가], the word 보류, [판정 취소] or '#N' in the panel: the window
        narrowed past the bar and widened again, once resting between and once 100ms apart. At each resting step the focus
        is on the same control of page 5's line - under the page, then in the panel again - never on the PDF area, where
        it went before and Enter there no longer meant that control."""
        page = self.on()
        page.evaluate(TO, [5, 150])
        settle(page)
        page.locator(WORD % (5, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.evaluate("()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})")
        settle(page)
        where = """()=>{const a=document.activeElement,l=a&&a.closest?a.closest('#doc .pv'):null;
          return l?[a.dataset.act,a.dataset.key||'',+l.dataset.page,!!a.closest('#pv-panel')]:[a?a.id||a.tagName:null];}"""
        for act, key, sel in (
            ("pv-reason-open", "", LINE_ACT % (5, "pv-reason-open")),
            ("pv-save", "보류", WORD % (5, "보류")),
            ("pv-cancel", "", LINE_ACT % (5, "pv-cancel")),
            ("pin-ref", "", LINE_ACT % (5, "pin-ref")),
        ):
            for quick in (False, True):
                with self.subTest(control=act, quick=quick):
                    page.locator(sel).focus()
                    self.assertEqual(page.evaluate(where), [act, key, 5, True])
                    for width, beside in ((1400, False), (1920, True)):
                        page.set_viewport_size({"width": width, "height": 1080})
                        if quick:
                            page.wait_for_timeout(100)
                            continue
                        settle(page)
                        self.assertEqual(page.evaluate(SHAPE)["beside"], beside)
                        self.assertEqual(page.evaluate(where), [act, key, 5, beside])
                    settle(page)
                    self.assertEqual(page.evaluate(SHAPE)["beside"], True)
                    self.assertEqual(page.evaluate(where), [act, key, 5, True])
        self.assertEqual(len(self.pins()), 1)

    def test_a_resize_keeps_the_reason_and_the_page_where_it_stands_both_ways(self):
        """Across the bar and back: the field, its text and caret, nothing written, digits stay text, and page 5 does not move
        on the screen (it moved by 40px with the anchor at the area's top)."""
        page = self.on()
        pid = self.typed(page)
        at = "()=>Math.round(document.getElementById('p5').getBoundingClientRect().top-document.querySelector('#left').getBoundingClientRect().top)"
        was = page.evaluate(at)
        text = "쓰다 만 이유"
        for room, beside, digit in ((320, False, "7"), (370, True, "8")):
            with self.subTest(beside=beside):
                self.resize(page, room)
                self.holds(page, pid, beside, text, 5)
                self.assertLess(abs(page.evaluate(at) - was), 2)
                page.keyboard.type(digit)
                text = text[:-1] + digit + text[-1]
                page.keyboard.press("ArrowLeft")
                page.keyboard.press("ArrowRight")
                self.assertEqual(page.locator(FIELD).input_value(), text)
        self.assertEqual(len(self.pins()), 1, "a digit became a verdict")

    def test_a_zoom_keeps_the_reason_both_ways(self):
        """A zoom step across the bar, and 100% back: the same. The lines moved inside the zoom, before it put its place back,
        so the reading page was another one and the text was written."""
        page = self.on()
        pid = self.typed(page, 4)
        page.evaluate("zoom(1)")
        settle(page)
        self.assertLess(page.evaluate(ROOM), 328)
        self.holds(page, pid, False, "쓰다 만 이유", 4)
        page.evaluate("actualSize()")
        settle(page)
        self.holds(page, pid, True, "쓰다 만 이유", 4)

    def test_the_pin_panel_keeps_the_reason_both_ways(self):
        """1680 with the pin panel closed, the panel opened over a reason being typed, and closed again: the same."""
        page = self.on(viewport={"width": 1680, "height": 1050})
        page.evaluate("setSide(false)")
        settle(page)
        pid = self.typed(page)
        page.evaluate("setSide(true)")
        settle(page)
        self.holds(page, pid, False, "쓰다 만 이유")
        page.evaluate("setSide(false)")
        settle(page)
        self.holds(page, pid, True, "쓰다 만 이유")

    def test_a_popover_waiting_for_its_number_crosses_and_binds_to_its_verdict(self):
        """A digit's save held, Enter, text typed; the bar crossed; the save answers: one verdict, and the text goes on it."""
        page = self.on()
        page.evaluate(TO, [5, 150])
        settle(page)
        page.evaluate("searchToPage()")
        self.held_pin = []
        page.keyboard.press("2")
        page.wait_for_function("()=>SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.wait_for_selector(FIELD)
        page.keyboard.type("기다린 이유")
        self.narrowed(page)
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
        held, self.held_pin = self.held_pin, None
        self.release(held, page=page)
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.some(p=>p.note==='기다린 이유')")
        self.assertEqual([(p["page"], p["verdict"]) for p in self.pins().values()], [(5, "보류")])

    def test_a_write_out_crosses_and_its_answer_closes_the_field(self):
        """Enter sent the reason and the answer is held; the bar crossed: the field waits on, with the focus; the answer writes
        the note once and closes it."""
        page = self.on()
        pid = self.typed(page)
        self.held_edit = []
        page.keyboard.press("Enter")
        page.wait_for_function("()=>document.querySelector('#doc .pv-reason').readOnly")
        self.narrowed(page)
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)&&document.activeElement.readOnly"))
        held, self.held_edit = self.held_edit, None
        self.release(held, page=page)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        self.assertEqual(page.locator(FIELD).count(), 0)
        self.assertEqual(self.pins()[pid]["note"], "쓰다 만 이유")
        self.assertIsNotNone(page.evaluate(FOCUS))


class FastKeys(PanelBase):
    """A person who does not wait for the answer: in the panel and under the pages alike."""

    def test_enter_on_a_word_while_a_digits_save_is_out_is_the_reason(self):
        """The focus on the first word, 2 saves 보류 and its answer is held, Enter: the reason opens for that save instead of
        pressing the word under the focus. One verdict, with the text on it."""
        for name, device in LAYOUTS:
            with self.subTest(layout=name):
                page = self.on(**device)
                n = 2 if name == "beside" else 3
                self.to(page, n)
                page.locator(WORD % (n, "채택")).focus()
                self.held_pin = []
                page.keyboard.press("2")
                page.wait_for_function("()=>SAVING_LINES.size===1")
                page.keyboard.press("Enter")
                page.wait_for_selector(FIELD)
                text = "빠른 이유 " + name
                page.keyboard.type(text)
                page.keyboard.press("Enter")
                held, self.held_pin = self.held_pin, None
                self.release(held, page=page)
                page.wait_for_function("t=>OPEN_ALL.some(p=>p.note===t)", arg=text)
                settle(page)
                got = [(p["verdict"], p["note"]) for p in self.pins().values() if p["page"] == n]
                self.assertEqual(got, [("보류", text)])

    def test_enter_on_the_way_to_the_reason_right_after_a_new_save_writes_on_the_new_verdict(self):
        """보류 saved, then 삭제 (two presses): its POST answered, the list not read again yet, so the line still shows 보류. Enter on
        'Enter 이유 쓰기' waits for the new verdict, and the reason goes on 삭제, not on 보류."""
        for name, device in LAYOUTS:
            with self.subTest(layout=name):
                page = self.on(**device)
                n = 4 if name == "beside" else 5
                self.to(page, n)
                page.evaluate("searchToPage()")
                page.keyboard.press("2")
                page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=n)
                settle(page)
                self.assertEqual(page.evaluate(FOCUS)["act"], "pv-reason-open")
                pins = len(self.pins())
                page.keyboard.press("3")
                settle(page)
                self.held_list = []
                page.keyboard.press("3")
                for _ in range(300):
                    if len(self.pins()) > pins and self.held_list:
                        break
                    page.wait_for_timeout(10)
                self.assertEqual(len(self.pins()), pins + 1, "the save did not land")
                page.locator(LINE_ACT % (n, "pv-reason-open")).first.focus()
                page.keyboard.press("Enter")
                page.wait_for_selector(FIELD)
                text = "새 판정의 이유 " + name
                page.keyboard.type(text)
                held, self.held_list = self.held_list, None
                self.release(held)
                page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===2", arg=n)
                settle(page)
                page.keyboard.press("Enter")
                page.wait_for_function("t=>OPEN_ALL.some(p=>p.note===t)", arg=text)
                got = {p["verdict"]: p["note"] for p in self.pins().values() if p["page"] == n}
                self.assertEqual(got, {"보류": "", "삭제": text})

    def test_a_press_on_the_way_to_the_reason_right_after_a_click_save_waits_for_the_new_verdict(self):
        """The same with the mouse, where no digit's save stands for it: 보류 pressed, then 채택 with the list not read again yet.
        [이유 추가], still 보류's on screen, opens the reason for 채택."""
        page = self.on()
        self.to(page, 2)
        page.locator(WORD % (2, "보류")).click()
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=2)
        settle(page)
        self.held_list = []
        page.locator(WORD % (2, "채택")).click()
        for _ in range(300):
            if len(self.pins()) == 2 and self.held_list:
                break
            page.wait_for_timeout(10)
        self.assertEqual(len(self.pins()), 2, "the save did not land")
        page.locator(LINE_ACT % (2, "pv-reason-open")).first.click()
        page.wait_for_selector(FIELD)
        page.keyboard.type("마우스의 이유")
        held, self.held_list = self.held_list, None
        self.release(held)
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===2", arg=2)
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.some(p=>p.note==='마우스의 이유')")
        got = {p["verdict"]: p["note"] for p in self.pins().values()}
        self.assertEqual(got, {"보류": "", "채택": "마우스의 이유"})

    def test_the_field_keeps_the_focus_while_its_write_is_out_and_after_a_failure(self):
        """Enter with the write held: the focus stays in the field, which waits; a digit is no verdict. Answered 500: the text
        and the focus are there. Enter again held, and the page left: the focus is on the PDF area, never on nothing."""
        for name, device in LAYOUTS:
            with self.subTest(layout=name):
                page = self.on(**device)
                n = 2 if name == "beside" else 3
                self.to(page, n)
                page.locator(WORD % (n, "채택")).click()
                page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=n)
                settle(page)
                page.locator(LINE_ACT % (n, "pv-reason-open")).click()
                text = "이유 " + name
                page.keyboard.type(text)
                self.held_edit = []
                page.keyboard.press("Enter")
                page.wait_for_function("()=>document.querySelector('#doc .pv-reason').readOnly")
                self.assertTrue(
                    page.evaluate("()=>isReasonField(document.activeElement)"), "the write dropped the focus"
                )
                before = len(self.pins())
                page.keyboard.press("2")
                self.assertEqual(len(self.pins()), before)
                held = self.held_edit
                self.release(held, 500, page)
                self.held_edit = []
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason').readOnly")
                settle(page)
                self.assertTrue(
                    page.evaluate("()=>isReasonField(document.activeElement)"),
                    "the failure left the field without the focus",
                )
                self.assertEqual(page.locator(FIELD).input_value(), text)
                page.keyboard.press("Enter")
                page.wait_for_function("()=>document.querySelector('#doc .pv-reason').readOnly")
                page.evaluate(TO, [n + 1, 16])
                page.wait_for_function("()=>document.activeElement===document.querySelector('#left')")
                held, self.held_edit = self.held_edit, None
                self.release(held, page=page)
                page.wait_for_function("t=>OPEN_ALL.some(p=>p.note===t)", arg=text)
                self.assertIsNotNone(page.evaluate(FOCUS), "the focus is on nothing")

    def refused(self, page, jump):
        """Script jump run, then a digit in the same task, before the jump's first scroll event: the glide guard says so on
        the status line and nothing is saved on the page being left. The pages go on to where the jump goes; their page."""
        before = len(self.pins())
        page.evaluate(
            "j=>{(0,eval)(j); document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'1',bubbles:true}));}", jump
        )
        self.assertEqual(len(self.pins()), before, "the digit acted before the jump's first scroll")
        settle(page)
        self.assertEqual(len(self.pins()), before, "the digit saved a verdict on the page being left")
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.title.includes('쪽으로 가는 중'))"))
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        settle(page)
        return page.evaluate("readingPageWithLine()")

    def test_a_digit_before_the_first_scroll_of_an_outline_or_page_list_jump_acts_on_no_page(self):
        """An entry that names a page, and the page list's jump."""
        for jump, n in (
            ("OUTLINE_ENTRIES=[{page:5,frac:0,title:'F05',level:0}]; pickOutline(0)", 5),
            ("arrivePage(4)", 4),
        ):
            with self.subTest(jump=jump):
                page = self.on()
                self.to(page, 2)
                self.assertEqual(self.refused(page, jump), n)

    def test_a_digit_before_the_first_scroll_to_a_positioned_outline_entry_acts_on_no_page(self):
        """An entry with a place on its page, on a view-only PDF (a figure document's entries name whole pages): it scrolls by
        itself, not through a page's jump."""
        page = self.on("rv")
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        got = self.refused(page, "OUTLINE_ENTRIES=[{page:2,frac:0.3,title:'B',level:0}]; pickOutline(0)")
        self.assertEqual(got, 2)

    def test_a_digit_before_the_first_scroll_of_a_cards_view_acts_on_no_page(self):
        """A verdict card's [보기] with the panel and with the line under the page."""
        pid = self.verdict(4, "채택")
        for name, device in LAYOUTS:
            with self.subTest(layout=name):
                page = self.on(n_open=1, **device)
                self.to(page, 2)
                self.assertEqual(self.refused(page, "jumpPin(%d)" % pid), 4)

    def test_a_jump_right_after_a_manual_scroll_is_a_jump(self):
        """The wheel a moment ago, and that scroll's own end arriving after the jump began: the guard stands. The hand on the
        pages during the jump lets it go."""
        page = self.on()
        self.to(page, 2)
        got = self.refused(
            page,
            "HAND_ON_PAGES(); arrivePage(5); document.querySelector('#left').dispatchEvent(new Event('scrollend'))",
        )
        self.assertEqual(got, 5)
        self.to(page, 2)
        page.evaluate("()=>{arrivePage(5); HAND_ON_PAGES();}")
        self.assertFalse(page.evaluate("isAutoScrolling()"))
        self.assertIsNone(page.evaluate("JUMP_TARGET"))

    def test_a_jump_that_ends_leaves_no_guard(self):
        """Landed, the next digit saves on that page: the guard ended at the jump's place, and a jump to where the pages are
        arms nothing."""
        page = self.on()
        self.to(page, 2)
        page.evaluate("arrivePage(4)")
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        settle(page)
        self.assertEqual((page.evaluate("JUMP_TARGET"), page.evaluate("isAutoScrolling()")), (None, False))
        page.evaluate("searchToPage()")
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual([(p["page"], p["verdict"]) for p in self.pins().values()], [(4, "보류")])
        page.evaluate("()=>{const L=document.querySelector('#left'); armGlide(L.scrollTop);}")
        self.assertEqual((page.evaluate("JUMP_TARGET"), page.evaluate("isAutoScrolling()")), (None, False))


class TakeBackOut(PanelBase):
    """A digit that takes a verdict back, its answer held: in the panel and under the pages alike."""

    def test_the_focus_stays_on_the_line_and_enter_does_nothing_until_it_answers(self):
        """The reason saved, the focus on its control, the verdict's own digit with the drop held: the line shows no verdict,
        the focus is on a control of that line. Enter and Space then do nothing - no popover, no other verdict taken back or
        saved. The answer puts the focus on [되돌리기], and the next page's digit saves there. Enter opened a popover for the
        verdict before it, whose loss left digits refused and Enter on the next pages taking their verdicts back."""
        for name, device in LAYOUTS:
            with self.subTest(layout=name):
                page = self.on(**device)
                n = 2 if name == "beside" else 4
                earlier = self.verdict(n, "보류")
                page.evaluate("loadPins()")
                settle(page)
                self.to(page, n)
                page.evaluate("searchToPage()")
                page.keyboard.press("1")
                page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===2", arg=n)
                settle(page)
                page.keyboard.press("Enter")
                page.wait_for_selector(FIELD)
                page.keyboard.type("거둘 이유")
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                self.assertEqual(page.evaluate(FOCUS)["act"], "pv-reason-open")
                pins = len(self.pins())
                self.held_drop = []
                wait_out_double_press(page)
                page.keyboard.press("1")
                page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=n)
                got = page.evaluate(FOCUS)
                self.assertTrue(got and got["page"] == n, "the take-back left the focus on %s" % got)
                for key in ("Enter", "Space"):
                    page.keyboard.press(key)
                    self.assertEqual(page.locator(FIELD).count(), 0, key + " opened a reason during the take-back")
                self.assertEqual(
                    page.evaluate("n=>(pageVerdictPins().get(n)||[])[0].id", n), earlier, "Enter took another back"
                )
                held, self.held_drop = self.held_drop, None
                self.release(held, page=page)
                page.wait_for_selector(LINE_ACT % (n, "pv-undo"))
                settle(page)
                self.assertEqual(page.evaluate(FOCUS)["act"], "pv-undo")
                self.assertEqual(len(self.pins()), pins - 1)
                self.to(page, n + 1)
                page.evaluate("searchToPage()")
                page.keyboard.press("2")
                page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=n + 1)

    def test_a_take_back_that_does_not_answer_lets_the_line_go_and_its_late_answer_acts_once(self):
        """The drop held past its bound: the status line says so and Enter works on the line again, on the verdict it shows.
        The answer then comes: that one drop, its [되돌리기] offered, the earlier verdict current, the popover and its
        focus left alone."""
        earlier = self.verdict(2, "보류")
        mine = self.verdict(2, "채택")
        page = self.on(n_open=2)
        self.to(page, 2)
        page.evaluate("CANCEL_ANSWER_WAIT=150")
        page.evaluate("searchToPage()")
        self.held_drop = []
        page.keyboard.press("1")
        # Its bound is 150 ms, less than a frame of a busy machine: that the take-back was out is read from what it says after.
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('판정 취소의 답이 늦습니다'))")
        self.assertEqual(page.evaluate("()=>CANCEL_OUT.size"), 0)
        self.assertIsNotNone(page.evaluate(FOCUS))
        page.locator(LINE_ACT % (2, "pv-reason-open")).first.focus()
        page.keyboard.press("Enter")
        page.wait_for_selector(FIELD)
        page.keyboard.type("앞 판정의 이유")
        held, self.held_drop = self.held_drop, None
        self.assertEqual(len(held), 1)
        self.release(held)
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)&&DROPPED.some(p=>p.id===id)", arg=mine)
        settle(page)
        self.assertEqual(sorted(self.pins()), [earlier])
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the late answer took the focus")
        self.assertEqual(page.locator(FIELD).input_value(), "앞 판정의 이유")
        self.assertEqual(page.evaluate("()=>LINE.filter(n=>!!n.act&&n.title.includes('취소')).length"), 1)

    def test_a_guard_on_the_digits_ends_when_the_reading_page_changes(self):
        """The guard after a field went from under the typing: on another page the person is not typing on. A digit there saves."""
        page = self.on()
        self.to(page, 2)
        page.evaluate("KEY_GUARD=true")
        self.to(page, 3)
        page.evaluate("searchToPage()")
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual([(p["page"], p["verdict"]) for p in self.pins().values()], [(3, "보류")])


class StatusLineAction(PanelBase):
    """A status line's [되돌리기] goes with its message: the focus does not."""

    def test_its_key_press_leaves_the_focus_on_the_reading_pages_line(self):
        """A chip's undo on the status line (its page left), pressed by key: the verdict goes, the focus is on the panel."""
        page = self.on()
        self.to(page, 2)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        self.to(page, 3)
        button = page.locator('#status [data-act="notice-act"]').first
        button.focus()
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        got = page.evaluate(FOCUS)
        self.assertTrue(got and got["panel"], "the undo left the focus on %s" % got)

    def test_a_press_with_a_reason_being_typed_keeps_the_field(self):
        """A take-back on page 2, a reason typed on page 3, the status line's [되돌리기] pressed with the mouse: the focus stays in
        the field and the text goes on."""
        page = self.on()
        self.to(page, 2)
        page.locator(WORD % (2, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.evaluate("()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})")
        settle(page)
        page.locator(LINE_ACT % (2, "pv-cancel")).click()
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.to(page, 3)
        page.locator(WORD % (3, "보류")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.evaluate("()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})")
        settle(page)
        page.locator(LINE_ACT % (3, "pv-reason-open")).click()
        page.keyboard.type("쓰던 글")
        page.locator('#status [data-act="notice-act"]').first.click()
        page.wait_for_function("OPEN_ALL.length===2")
        settle(page)
        self.assertTrue(
            page.evaluate("()=>isReasonField(document.activeElement)"), "the press took the focus from the field"
        )
        page.keyboard.type("7")
        self.assertEqual(page.locator(FIELD).input_value(), "쓰던 글7")


LINE_TEXT = "()=>{const s=document.querySelector('#status'),t=s&&s.querySelector('.st-tx'); return s&&!s.hidden&&t?t.textContent:'';}"
# The messages that say an answer is late (one of an action's, platform/notices.ts noticeLate), and the failures said, anywhere.
LATE = "()=>[...NOTICES.values()].filter(n=>/의 답이 늦습니다|: no answer yet/.test(n.title)).map(n=>n.title+(n.desc?' · '+n.desc:''))"
ERRORS = "()=>[...NOTICES.values()].filter(n=>n.kind===NOTICE_KIND.ERR).length"
# The status line's width, and how far left of the text box's visible end (less an ellipsis) the text's first p characters
# end - null unless the text starts with p.
WIDTH = "()=>{const s=document.querySelector('#status'); return s&&!s.hidden?s.getBoundingClientRect().width:0;}"
CUT = "()=>{const t=document.querySelector('#status .st-tx'); return !!t&&t.scrollWidth>t.clientWidth;}"  # the text is cut
SHOWN = """p=>{const t=document.querySelector('#status .st-tx'),x=t&&t.firstChild; if(!x||!t.textContent.startsWith(p))return null;
  const r=document.createRange(); r.setStart(x,0); r.setEnd(x,p.length); const cut=t.scrollWidth>t.clientWidth?16:0;
  return Math.round(t.getBoundingClientRect().right-cut-r.getBoundingClientRect().right);}"""


class LateAnswer(PanelBase):
    """A message's [되돌리기] whose request does not answer (#334): past the bound (NOTICE_ACT_WAIT, the take-back's too) the
    status line says the answer is late, also while the focus on its busy button holds the line - one message, never two.
    The late answer, a success or a failure, is taken once: the message and the lateness go, nothing is sent again, the focus
    stays where the person put it, and a verdict saved meanwhile with its reason is kept."""

    def saved_to_line(self, page):
        """A verdict saved by key on page 2, its chip taken to the status line by reading page 3; the pin's id."""
        self.to(page, 2)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        mine = page.evaluate("()=>(pageVerdictPins().get(2)||[])[0].id")
        self.to(page, 3)
        page.wait_for_selector('#status [data-act="notice-act"]')
        return mine

    def late(self, page, words, shown, width):
        """Waits for the one message saying an answer is late and checks it says words first; the status line shows its
        start, shown - the late words and what is undone - uncut, and is no narrower than width (before the press)."""
        page.wait_for_function(LATE + ".length>0")
        said = page.evaluate(LATE)
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].startswith(words), said)
        room = page.evaluate(SHOWN, shown)
        self.assertTrue(room is not None and room >= 0, "%r cut (%s) in %r" % (shown, room, page.evaluate(LINE_TEXT)))
        self.assertGreaterEqual(page.evaluate(WIDTH), width - 0.5, "the late line is narrower")
        return said[0]

    def meanwhile(self, page):
        """While the request is held: a verdict saved by key on page 3 and a reason typed for it. Its pin's id once listed."""
        page.evaluate(TO, [3, 16])  # not settle(): it would wait for the held request
        page.wait_for_function("()=>READING_LINE_PAGE===3")
        page.evaluate("searchToPage()")
        page.keyboard.press("2")
        page.wait_for_function("()=>(pageVerdictPins().get(3)||[]).length===1")
        page.keyboard.press("Enter")
        page.wait_for_selector(FIELD)
        page.keyboard.type("새 판정의 이유")
        return page.evaluate("()=>(pageVerdictPins().get(3)||[])[0].id")

    def answered(self, page, held, status, done):
        """The answer to the held request - the handler's (status None) or a failure - after the bound: done (JS) holds, the
        lateness is gone, one failure is said for a failure and none for a success, one request was sent, and the reason
        field typed in meanwhile keeps the focus and its text."""
        self.assertEqual(len(page.evaluate(LATE)), 1)
        self.assertEqual(len(held), 1)
        before = page.evaluate(FOCUS)
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), before)
        self.release(held, status)
        page.wait_for_function(done)
        page.wait_for_function(LATE + ".length===0")
        settle(page)
        self.assertEqual(len(held), 1)
        self.assertEqual(page.evaluate(ERRORS), 1 if status else 0)
        self.assertEqual(page.evaluate(FOCUS), before, "the late answer moved the focus")
        self.assertEqual(page.locator(FIELD).input_value(), "새 판정의 이유")
        self.assertNotIn("답이 늦습니다", page.evaluate(LINE_TEXT))

    def late_drop(self, status):
        """The save's undo on the status line, pressed by key: its line, held by the focus on its busy button, says the
        undo is late and what it undoes. The new verdict on page 3 stays whatever the answer."""
        page = self.on()
        mine = self.saved_to_line(page)
        page.evaluate("NOTICE_ACT_WAIT=150")
        self.held_drop = []
        page.locator('#status [data-act="notice-act"]').first.focus()
        width = page.evaluate(WIDTH)
        page.keyboard.press("Enter")
        self.late(
            page,
            "되돌리기의 답이 늦습니다 · #%d 채택 판정 저장됨" % mine,
            "되돌리기의 답이 늦습니다",
            width,
        )
        self.assertEqual(
            page.evaluate(
                "()=>document.activeElement.dataset.act+' '+document.activeElement.getAttribute('aria-busy')"
            ),
            "notice-act true",
        )
        new = self.meanwhile(page)
        held, self.held_drop = self.held_drop, None
        done = (
            "()=>OPEN_ALL.some(p=>p.id===%d)&&(%s)()===1" % (mine, ERRORS)
            if status
            else "()=>DROPPED.some(p=>p.id===%d)" % mine
        )
        self.answered(page, held, status, done)
        self.assertEqual(sorted(self.pins()), sorted([mine, new] if status else [new]))

    def test_a_save_undo_on_the_status_line_says_its_drop_is_late_and_takes_the_late_success_once(self):
        self.late_drop(None)

    def test_a_save_undo_on_the_status_line_says_its_drop_is_late_and_takes_the_late_failure_once(self):
        self.late_drop(500)

    def late_restore(self, status):
        """A take-back's [되돌리기] on the status line, pressed with the mouse: the same for its restore."""
        mine = self.verdict(2, "채택")
        page = self.on(n_open=1)
        self.to(page, 2)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_function("id=>DROPPED.some(p=>p.id===id)", arg=mine)
        settle(page)
        page.evaluate("NOTICE_ACT_WAIT=150")
        self.held_restore = []
        width = page.evaluate(WIDTH)
        page.locator('#status [data-act="notice-act"]').first.click()
        self.late(page, "되돌리기의 답이 늦습니다 · 판정 #%d 채택 취소" % mine, "되돌리기의 답이 늦습니다", width)
        new = self.meanwhile(page)
        held, self.held_restore = self.held_restore, None
        done = "()=>(%s)()===1" % ERRORS if status else "()=>OPEN_ALL.some(p=>p.id===%d)" % mine
        self.answered(page, held, status, done)
        self.assertEqual(sorted(self.pins()), sorted([new] if status else [mine, new]))

    def test_a_take_backs_undo_on_the_status_line_says_its_restore_is_late_and_takes_the_late_success_once(self):
        self.late_restore(None)

    def test_a_take_backs_undo_on_the_status_line_says_its_restore_is_late_and_takes_the_late_failure_once(self):
        self.late_restore(500)

    def test_a_late_answer_with_the_focus_left_alone_still_brings_it_to_the_card_that_is_back(self):
        """A deleted card's row [되돌리기] pressed by key, its restore held past the bound and the focus left on it: the late
        answer brings the card back, whose redraw takes the row - and its focused button - away before the message ends.
        The person moved nothing, so the focus goes to the number of that card as with an answer in time, not to nothing."""
        mine = self.verdict(2, "채택")
        page = self.on(n_open=1)
        self.to(page, 2)
        page.evaluate("id=>dropPin(id,false)", mine)
        row = '#pins .nt-row [data-act="notice-act"]'
        page.wait_for_selector(row)
        settle(page)
        page.evaluate("NOTICE_ACT_WAIT=150")
        self.held_restore = []
        page.locator(row).focus()
        page.keyboard.press("Enter")
        self.late(page, "되돌리기의 답이 늦습니다 · 핀 #%d 삭제됨" % mine, "되돌리기의 답이 늦습니다", 0)
        held, self.held_restore = self.held_restore, None
        self.assertEqual(len(held), 1)
        self.release(held)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=mine)
        page.wait_for_function(LATE + ".length===0")
        settle(page)
        got = page.evaluate(FOCUS)
        self.assertTrue(got, "the late answer left the focus on nothing")
        self.assertEqual((got["act"], got["card"]), ("view", str(mine)))

    def test_in_the_floating_line_a_late_undo_keeps_its_target_readable_and_the_line_as_wide(self):
        """The pin panel closed, so the status line is the floating card at most 420px wide, and a verdict's save undo on it
        too long for the line (cut at its end): late, it reads '되돌리기의 답이 늦습니다 · #N 채택…' ('Undo: no answer yet ·
        #N verdict 채택…') with the target uncut, and the card is no narrower. The late words alone, as the title the line
        falls back to, drew it from 394 to 244px and lost the target."""
        for lang, late in (
            ("ko", "되돌리기의 답이 늦습니다 · #%d 채택"),
            ("en", "Undo: no answer yet · #%d verdict 채택"),
        ):
            with self.subTest(lang=lang):
                self.tearDown()
                self.setUp()
                page = self.on(lang=lang)
                page.evaluate("setSide(false)")
                settle(page)
                mine = self.saved_to_line(page)
                self.assertTrue(page.evaluate(CUT))
                width = page.evaluate(WIDTH)
                page.evaluate("NOTICE_ACT_WAIT=150")
                self.held_drop = []
                page.locator('#status [data-act="notice-act"]').first.focus()
                page.keyboard.press("Enter")
                self.late(page, late % mine, late % mine, width)
                held, self.held_drop = self.held_drop, None
                self.release(held)
                page.wait_for_function("id=>DROPPED.some(p=>p.id===id)", arg=mine)
                page.wait_for_function(LATE + ".length===0")

    def test_a_late_restore_keeps_what_it_restores_readable_and_the_line_as_wide_in_both_languages(self):
        """A [되살리기] on the floating status line whose message is too long for it: late, the line says '되살리기의 답이
        늦습니다 · #5 …' ('Restore: no answer yet · #5 …') with the pin readable and is no narrower; the answer takes it away."""
        for lang, words in (
            ("ko", "되살리기의 답이 늦습니다 · #5 을 Bob"),
            ("en", "Restore: no answer yet · #5 을 Bob"),
        ):
            with self.subTest(lang=lang):
                page = self.on(lang=lang)
                page.evaluate("setSide(false)")
                page.evaluate("NOTICE_ACT_WAIT=150")
                n = page.evaluate(
                    "()=>lineNote('#5 을 Bob 이 삭제함 · [후보] PL44 · NoTL-Cum-More 다섯 비교 쌍의 월별 효과 그림 — 휴지통에서 봅니다',"
                    "NOTICE_KIND.WARN,{label:'되살리기',wait:true,fn:()=>new Promise(r=>{window.__restored=r;})},{literal:true}).n"
                )
                settle(page)
                self.assertTrue(page.evaluate(CUT))
                width = page.evaluate(WIDTH)
                page.locator('#status [data-act="notice-act"][data-n="%d"]' % n).click()
                self.late(page, words, words, width)
                page.evaluate("()=>window.__restored(true)")
                page.wait_for_function(LATE + ".length===0")
                self.assertFalse(page.evaluate("n=>NOTICES.has(n)", n))

    def test_an_undo_off_the_status_line_has_the_line_say_it_in_english_and_that_goes_with_the_answer(self):
        """The save chip's own [되돌리기] in the panel, in English: the status line says 'Undo: no answer yet' and
        what it undoes, in one message of its own, while the chip waits; the answer takes both away and the verdict is gone."""
        page = self.on(lang="en")
        self.to(page, 2)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        mine = page.evaluate("()=>(pageVerdictPins().get(2)||[])[0].id")
        page.evaluate("NOTICE_ACT_WAIT=150")
        self.held_drop = []
        page.locator('#pv-panel>.nt-chip [data-act="notice-act"]').click()
        said = self.late(page, "Undo: no answer yet · #%d verdict 채택" % mine, "Undo: no answer yet", 0)
        self.assertNotIn("늦습니다", said + page.evaluate(LINE_TEXT))  # the words and the target are the document's own
        self.assertEqual(page.locator('#pv-panel>.nt-chip [data-act="notice-act"][aria-busy="true"]').count(), 1)
        held, self.held_drop = self.held_drop, None
        self.release(held)
        page.wait_for_function("id=>DROPPED.some(p=>p.id===id)", arg=mine)
        page.wait_for_function(LATE + ".length===0")
        settle(page)
        self.assertEqual(len(held), 1)
        self.assertEqual(page.locator("#pv-panel>.nt-chip").count(), 0)
        self.assertEqual(sorted(self.pins()), [])
        self.assertEqual(page.evaluate(ERRORS), 0)


class Undo(PanelBase):
    """The [되돌리기] of a take-back on another page than the one being read."""

    def taken_back(self, page, n):
        """A reason being written on page n's 채택, taken back from its line; the pin's id."""
        self.to(page, n)
        page.locator(WORD % (n, "채택")).click()
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=n)
        settle(page)
        page.locator(LINE_ACT % (n, "pv-reason-open")).click()
        page.keyboard.type("앞 쪽의 초안")
        page.locator(LINE_ACT % (n, "pv-cancel")).click()
        page.wait_for_function("n=>!(pageVerdictPins().get(n)||[]).length", arg=n)
        settle(page)
        return page.evaluate("()=>LINE.find(n=>!!n.act&&n.title.includes('취소')).n")

    def test_restoring_a_verdict_of_another_page_leaves_the_field_on_this_one(self):
        """A's take-back undone while B's reason is typed: B's field keeps the focus and its text and nothing is written on B;
        A is back with its draft marked on its summary, and no session for it is open. Digits typed on stay text."""
        page = self.on()
        undo = self.taken_back(page, 2)
        self.to(page, 3)
        page.locator(WORD % (3, "보류")).click()
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=3)
        settle(page)
        page.locator(LINE_ACT % (3, "pv-reason-open")).click()
        page.keyboard.type("이 쪽의 글")
        page.evaluate("n=>noticeAct(n)", undo)
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=2)
        settle(page)
        self.assertTrue(page.evaluate("()=>isReasonField(document.activeElement)"), "the field lost the focus")
        self.assertEqual(page.evaluate("()=>REASON_SESSION&&REASON_SESSION.page"), 3)
        page.keyboard.type("7")
        self.assertEqual(page.locator(FIELD).input_value(), "이 쪽의 글7")
        self.assertEqual({p["page"]: p["note"] for p in self.pins().values()}, {2: "", 3: ""})
        self.assertIn("초안 있음", page.locator('#doc .pv-sum[data-page="2"]').text_content())

    def test_with_no_field_open_the_draft_stays_its_own_and_the_next_verdict_does_not_take_it(self):
        """A's take-back undone on B with no field open: no invisible session for A; a verdict on B then writes nothing on A,
        and A's draft waits on its summary and opens on A."""
        page = self.on()
        undo = self.taken_back(page, 2)
        self.to(page, 3)
        page.evaluate("n=>noticeAct(n)", undo)
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=2)
        settle(page)
        self.assertIsNone(page.evaluate("()=>REASON_SESSION&&REASON_SESSION.page"))
        page.locator(WORD % (3, "보류")).click()
        page.wait_for_function("n=>(pageVerdictPins().get(n)||[]).length===1", arg=3)
        settle(page)
        self.assertEqual({p["page"]: p["note"] for p in self.pins().values()}, {2: "", 3: ""})
        self.assertIn("초안 있음", page.locator('#doc .pv-sum[data-page="2"]').text_content())
        self.to(page, 2)
        page.locator("#pv-panel button.pv-draft").click()
        self.assertEqual(page.locator(FIELD).input_value(), "앞 쪽의 초안")


class Reach(PanelBase):
    """What the keyboard reaches from the panel, and where it comes back."""

    def test_shift_tab_from_a_summarys_press_goes_back_to_it_and_tab_comes_back(self):
        """A summary pressed: the focus is in the panel; Shift+Tab goes back to that summary, in view; Tab comes to the panel."""
        page = self.on()
        self.to(page, 2, off=-500)
        page.locator('#doc .pv-sum[data-page="2"]').click()
        settle(page)
        self.assertTrue(page.evaluate(FOCUS)["panel"])
        page.keyboard.press("Shift+Tab")
        settle(page)
        self.assertEqual(
            page.evaluate("()=>document.activeElement.dataset.page+document.activeElement.className.split(' ')[0]"),
            "2pv-sum",
        )
        self.assertTrue(page.locator('#doc .pv-sum[data-page="2"]').is_visible())
        self.assertTrue(
            page.evaluate(
                "()=>{const r=document.activeElement.getBoundingClientRect(),L=document.querySelector('#left').getBoundingClientRect();return r.top>=L.top&&r.bottom<=L.bottom;}"
            )
        )
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate(FOCUS)["panel"])

    def test_the_reading_pages_marks_are_reached_from_the_panel_and_left_as_from_a_line(self):
        """An ordinary pin on page 2: Shift+Tab from the panel's first control goes to its mark, Tab from the mark comes back,
        and Shift+Tab from the mark leaves the pages. They were reachable by nothing."""
        self.verdict(2, None)
        page = self.on(n_open=1)
        self.to(page, 2)
        page.locator("#btn-more").focus()
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate(FOCUS)["panel"])
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("()=>document.activeElement.dataset.act"), "mark-jump")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate(FOCUS)["panel"])
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(FOCUS)["id"], "btn-more")

    def test_esc_on_the_panel_hands_the_focus_to_the_pdf_area_and_lets_a_confirm_word_go_first(self):
        """Esc on a word: the PDF area has the focus, and Tab comes back. With a confirm word armed the first Esc lets it go."""
        page = self.on()
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="삭제"]').click()
        settle(page)
        page.keyboard.press("Escape")
        self.assertIsNone(page.evaluate("()=>ARMED_VERDICT"))
        self.assertTrue(page.evaluate(FOCUS)["panel"])
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate(FOCUS)["id"], "left")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate(FOCUS)["panel"])

    def test_a_chips_undo_by_key_leaves_the_focus_on_the_page_and_a_digit_on_a_lines_undo_too(self):
        """[되돌리기] of a save chip pressed by Enter: the verdict goes and the focus is on the panel, not on nothing. Then a
        take-back's [되돌리기] with the focus on it and a digit whose save is held: the focus is on the word being saved."""
        page = self.on()
        self.to(page, 2)
        page.evaluate("searchToPage()")
        page.keyboard.press("1")
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        page.locator('#pv-panel>.nt-chip [data-act="notice-act"]').focus()
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        got = page.evaluate(FOCUS)
        self.assertTrue(got and got["panel"], got)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.evaluate("()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})")
        settle(page)
        page.locator("#pv-panel button.pv-cancel").focus()
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===0")
        page.wait_for_selector('#pv-panel [data-act="pv-undo"]')
        settle(page)
        self.held_pin = []
        page.keyboard.press("2")
        page.wait_for_function("()=>SAVING_LINES.size===1")
        got = page.evaluate(FOCUS)
        self.assertEqual((got or {}).get("act"), "pv-save", got)
        held, self.held_pin = self.held_pin, None
        self.release(held, page=page)

    def test_a_chips_undo_by_mouse_never_leaves_the_focus_on_nothing(self):
        """[되돌리기] of a save chip pressed with the mouse while the drop's answer is held: at every frame and every focus
        change the focus is on a control, never on nothing, and it ends where the keyboard puts it - the panel's word."""
        page = self.on()
        self.to(page, 2)
        page.locator(WORD % (2, "채택")).click()
        page.wait_for_selector("#pv-panel>.nt-chip")
        settle(page)
        page.evaluate(
            """()=>{const w=window.__body={n:0,on:true},look=()=>{if(document.activeElement===document.body||!document.activeElement)w.n++;};
              document.addEventListener('focusout',e=>{if(!e.relatedTarget)queueMicrotask(look);},true); const tick=()=>{look(); if(w.on)requestAnimationFrame(tick);}; requestAnimationFrame(tick);}"""
        )
        self.held_drop = []
        page.locator('#pv-panel>.nt-chip [data-act="notice-act"]').click()
        page.wait_for_function("()=>OPEN_ALL.length===0")
        for _ in range(200):
            if self.held_drop:
                break
            page.wait_for_timeout(10)
        page.wait_for_function("()=>{const w=window.__f||(window.__f={n:0}); return ++w.n>=12;}", polling="raf")
        held, self.held_drop = self.held_drop, None
        self.assertEqual(len(held), 1)
        self.release(held)
        settle(page)
        self.assertEqual(page.evaluate("()=>{window.__body.on=false; return window.__body.n;}"), 0)
        got = page.evaluate(FOCUS)
        self.assertEqual((got or {}).get("act"), "pv-save", got)
        self.assertTrue(got["panel"], got)

    def test_the_reading_line_is_exact_at_a_pages_end(self):
        """Page 2's last pixels 0.64px under the reading line: the page read is page 2, for the strip, the panel and the keys."""
        (self.pages_dir / "page-2.png").write_bytes(blank_png(1275, 1651))
        page = self.on()
        page.evaluate(
            """()=>{HAND_ON_PAGES(); const L=document.querySelector('#left'),r=document.getElementById('p2').getBoundingClientRect(),y=L.getBoundingClientRect().top+readingDepth(L);
              L.scrollTop+=Math.floor(r.bottom-y);}"""
        )
        settle(page)
        off = page.evaluate(
            "()=>{const L=document.querySelector('#left');return document.getElementById('p2').getBoundingClientRect().bottom-L.getBoundingClientRect().top-readingDepth(L);}"
        )
        self.assertTrue(0 < off < 1, off)
        self.assertEqual(page.evaluate(PANEL)["page"], 2)
        self.assertTrue(page.locator("#section-page-t").inner_text().startswith("2 "))


class Look(PanelBase):
    """The panel's own rows."""

    def test_every_row_starts_at_one_edge_and_the_words_stand_still_between_pages(self):
        """The state, the reason and [판정 취소] start at one left edge; [이유 추가] too. A page with a pressed word and one
        without have their words in the same places. The popover has no frame of its own in the panel."""
        page = self.on()
        self.to(page, 3)
        words = "()=>[...document.querySelectorAll('#pv-panel button.vd-b')].map(b=>Math.round(b.getBoundingClientRect().left))"
        empty = page.evaluate(words)
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual(page.evaluate(words), empty, "the pressed word's check moved the words")
        edge = """()=>[...document.querySelectorAll('#pv-panel .pv-t>.pv-s,#pv-panel .pv-t button:is(.pv-add,.pv-note,.pv-cancel)')].filter(e=>e.getClientRects().length).map(e=>Math.round(e.getBoundingClientRect().left))"""
        got = page.evaluate(edge)
        self.assertGreaterEqual(len(got), 3, got)
        self.assertEqual(len(set(got)), 1, got)
        page.locator('#pv-panel [data-act="pv-reason-open"]').click()
        page.keyboard.type("이유")
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.some(p=>p.note==='이유')")
        settle(page)
        got = page.evaluate(edge)
        self.assertEqual(len(set(got)), 1, got)
        page.locator('#pv-panel [data-act="pv-reason-open"]').first.click()
        got = page.evaluate(
            "()=>{const c=getComputedStyle(document.querySelector('#pv-panel>.pv-pop'));return [c.borderTopWidth,c.boxShadow,c.paddingLeft];}"
        )
        self.assertEqual(got, ["0px", "none", "0px"])

    def test_a_waiting_confirm_word_leaves_the_panels_other_rows(self):
        """A verdict with a reason over an earlier one: while 삭제 waits for its second press the panel still shows the reason and
        the earlier verdict's link, in rows of their own; [판정 취소] steps out, and no word moves. On a line under its page they
        step out too, where they would share the sentence's row."""
        self.verdict(1, "보류")
        verdict = self.verdict(1, "채택")
        rev = self.pins()[verdict]["rev"]
        code, _ = self.call("POST", "/api/pins/%d/edit" % verdict, {"note": "두 계통의 색을 바꾼 판", "base_rev": rev})
        self.assertEqual(code, 200)
        page = self.on(n_open=2, clock=clock_now(), **WIDE)
        shown = """()=>['.pv-note','.pv-early','.pv-cancel','.pv-arm'].filter(s=>{const e=document.querySelector('#pv-panel '+s); return !!e&&e.getClientRects().length>0;})"""
        self.assertEqual(page.evaluate(shown), [".pv-note", ".pv-early", ".pv-cancel"])
        rest = page.evaluate(PANEL)["wordTop"]
        clock_still(page)
        page.locator('#pv-panel button[data-key="삭제"]').click()
        self.assertEqual(page.evaluate(shown), [".pv-note", ".pv-early", ".pv-arm"])
        self.assertEqual(page.evaluate(PANEL)["wordTop"], rest)

    def test_a_page_its_summary_names_wears_no_number_over_its_figure(self):
        """Beside the pages, each page that takes a verdict is named by the summary under it ('1쪽 · …') and shows no number badge:
        in the page's corner it lay over the figure's own title. The list pages, which have no summary, keep theirs."""
        page = self.on()
        shown = "()=>[...document.querySelectorAll('#doc .pg .no')].map(e=>e.getClientRects().length>0)"
        self.assertEqual(page.evaluate(shown), [False] * TAKING + [True] * (N_PAGES - TAKING))

    def test_an_armed_confirm_word_has_the_other_words_room_beside_its_label(self):
        """Four words in the panel, 삭제 armed ('삭제 확정', 'Confirm 삭제') on a page with no verdict and over one: every word has
        the same room between its label (with the pressed word's check) and the edge its fill or ring is drawn on, and none
        less than 4px. Equal shares of the row left the longer label 2px a side, its text all but on its ring."""
        words = [{"key": "채택"}, {"key": "후보"}, {"key": "보류"}, {"key": "삭제", "confirm": True}]
        (self.fig.main.parent / "figures.limnverdicts.json").write_text(
            json.dumps({**WORDS, "verdicts": words, "page": True}, ensure_ascii=False), encoding="utf-8"
        )
        sides = """()=>[...document.querySelectorAll('#pv-panel .vd-b')].flatMap(b=>{const r=b.getBoundingClientRect(),edge=parseFloat(getComputedStyle(b).borderLeftWidth),
          drawn=[...b.children].map(e=>e.getBoundingClientRect()).filter(q=>q.width);
          return [Math.min(...drawn.map(q=>q.left))-r.left-edge,r.right-edge-Math.max(...drawn.map(q=>q.right))];})"""
        cases = [(lang, before) for lang in ("ko", "en") for before in ("", "채택")]
        for n, (lang, before) in enumerate(cases, 1):
            with self.subTest(lang=lang, before=before or "none"):
                if before:
                    self.verdict(n, before)
                page = self.on(n_open=len(self.pins()), lang=lang, clock=clock_now(), **WIDE)
                self.to(page, n)
                clock_still(page)
                page.locator('#pv-panel button[data-key="삭제"]').click()
                self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), n)
                got = [round(x, 1) for x in page.evaluate(sides)]
                self.assertEqual(len(got), 8, got)
                self.assertGreaterEqual(min(got), 4, got)
                self.assertLessEqual(max(got) - min(got), 1, got)
                page.context.close()

    def test_the_reason_fields_focus_ring_is_whole_and_a_long_reason_scrolls_in_the_field(self):
        """The field in the panel, focused: its ring (the outline past its edge) lies inside every box between it and the
        panel that clips, so none cuts it. Eight lines scroll in the field; the popover does not scroll."""
        page = self.on()
        self.to(page, 2)
        page.locator(WORD % (2, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator(LINE_ACT % (2, "pv-reason-open")).click()
        settle(page)
        cut = """()=>{const f=document.querySelector('#pv-panel .pv-reason'),c=getComputedStyle(f),out=parseFloat(c.outlineWidth)+parseFloat(c.outlineOffset),r=f.getBoundingClientRect(),hit=[];
          if(!(out>0))return ['no ring'];
          for(let e=f.parentElement;e&&e.id!=='pv-panel';e=e.parentElement){const s=getComputedStyle(e); if(s.overflowX==='visible'&&s.overflowY==='visible')continue;
            const b=e.getBoundingClientRect(); if(r.left-out<b.left||r.right+out>b.right||r.top-out<b.top||r.bottom+out>b.bottom)hit.push(e.className);}
          return hit;}"""
        self.assertEqual(page.evaluate(cut), [], "a box cuts the field's focus ring")
        for i in range(8):
            page.keyboard.type("줄 %d" % i)
            page.keyboard.press("Shift+Enter")
        settle(page)
        got = page.evaluate(
            """()=>{const f=document.querySelector('#pv-panel .pv-reason'),p=document.querySelector('#pv-panel>.pv-pop');
              return {field:f.scrollHeight>f.clientHeight,pop:getComputedStyle(p).overflowY,panel:document.getElementById('pv-panel').getBoundingClientRect().bottom<=document.querySelector('#left').getBoundingClientRect().bottom};}"""
        )
        self.assertEqual(got, {"field": True, "pop": "visible", "panel": True})

    def test_a_page_with_no_verdict_names_itself_in_one_form(self):
        """A list page ('목록') and a comparison board ('비교판 · 다섯 쌍', which a verdict page's name would cut at its ' · '):
        both name their page alone on the name's row and their whole title on the title's row, one row high, the notice
        right under it. A page with no title keeps no room for one: the notice stands right under its name."""
        page = self.on()
        name = """()=>{const p=document.getElementById('pv-panel'),t=p.querySelector('.pv-fig-t'),id=p.querySelector('.pv-fig-id').getBoundingClientRect();
          return {id:p.querySelector('.pv-fig-id').textContent,title:t?t.textContent:null,h:t?Math.round(t.getBoundingClientRect().height):0,
            gap:Math.round(p.querySelector('.pv-s').getBoundingClientRect().top-(t?t.getBoundingClientRect().bottom:id.bottom))};}"""
        forms = []
        for n, title in ((TAKING + 1, "목록"), (N_PAGES, BOARD_TITLE)):
            with self.subTest(page=n):
                self.to(page, n)
                got = page.evaluate(name)
                self.assertEqual((got["id"], got["title"]), ("%d쪽" % n, title), got)
                self.assertLess(got["gap"], 32, got)
                forms.append((got["h"], got["gap"]))
        self.assertEqual(forms[0], forms[1], "the two pages' names differ in form")
        page.evaluate("()=>{META.pages[%d].title=''; drawPageVerdicts();}" % (N_PAGES - 1))
        settle(page)
        got = page.evaluate(name)
        self.assertEqual((got["id"], got["title"]), ("%d쪽" % N_PAGES, None), got)
        self.assertLess(got["gap"], 32, got)

    def test_the_pressed_words_description_is_its_context_under_the_panel_and_no_box_over_its_name(self):
        """The pressed word in the panel: a mouse's hover brings up neither a description box over the panel's name nor its
        context under the panel - a long press shows the description (data-tip-press), the keyboard's focus the context. A
        word not pressed and the '#1' link keep their boxes, left of the panel: over neither its name nor its controls.
        Under a page (1400) the pressed word keeps its box, over the word, and its context on a hover, as before."""
        self.verdict(1, "채택")
        page = self.on(n_open=1)
        pressed, other = '#pv-panel button[data-key="채택"]', '#pv-panel button[data-key="보류"]'
        tips = "s=>{const b=document.querySelector(s);return [b.dataset.tip||null,!!b.dataset.tipPress];}"
        self.assertEqual(page.evaluate(tips, pressed)[0], None)
        self.assertTrue(page.evaluate(tips, pressed)[1])
        page.locator(pressed).hover()
        settle(page)
        got = page.evaluate(
            """()=>{const t=document.getElementById('tip'),p=document.getElementById('pv-panel'),h=p.querySelector('.pv-onhint').getBoundingClientRect();
              return {box:!t.hidden,hint:h.height>0&&h.top>=p.getBoundingClientRect().bottom};}"""
        )
        self.assertEqual(got, {"box": False, "hint": False})
        # Every other description in the panel stands left of it, level with its control: over neither the name nor a control.
        clear = """()=>{const t=document.getElementById('tip'),b=t.getBoundingClientRect(),p=document.getElementById('pv-panel').getBoundingClientRect(),
            f=document.querySelector('#pv-panel .pv-fig').getBoundingClientRect(),cut=r=>b.left<r.right&&r.left<b.right&&b.top<r.bottom&&r.top<b.bottom;
          return {shown:!t.hidden,name:cut(f),panel:cut(p),text:t.textContent.length>0};}"""
        for sel in (other, '#pv-panel [data-act="pin-ref"]'):
            with self.subTest(control=sel):
                page.mouse.move(5, 500)
                settle(page)
                page.locator(sel).hover()
                settle(page)
                self.assertEqual(page.evaluate(clear), {"shown": True, "name": False, "panel": False, "text": True})
        # Over the page beside the panel it reads as a floating box in both themes: an edge unlike its ground, and a shadow.
        edge = """()=>{const c=getComputedStyle(document.getElementById('tip'));
          return {beside:document.getElementById('tip').classList.contains('tip-beside'),edge:parseFloat(c.borderTopWidth)>=1&&c.borderTopColor!==c.backgroundColor,shadow:c.boxShadow!=='none'};}"""
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                page.mouse.move(5, 500)
                settle(page)
                page.locator(other).hover()
                settle(page)
                self.assertEqual(page.evaluate(edge), {"beside": True, "edge": True, "shadow": True})
        page.mouse.move(5, 500)
        page.locator(other).focus()
        page.keyboard.press("Shift+Tab")
        settle(page)
        self.assertEqual(page.evaluate("()=>document.activeElement.dataset.key"), "채택")
        got = page.evaluate(
            """()=>{const t=document.getElementById('tip'),p=document.getElementById('pv-panel'),h=p.querySelector('.pv-onhint').getBoundingClientRect();
              return {box:!t.hidden,hint:h.height>0&&h.top>=p.getBoundingClientRect().bottom};}"""
        )
        self.assertEqual(got, {"box": False, "hint": True}, "the keyboard's focus shows the context, and no box")
        under = self.on(n_open=1, viewport={"width": 1400, "height": 850})
        self.to(under, 1, 200)
        got = under.evaluate(tips, WORD % (1, "채택"))
        self.assertTrue(got[0] and not got[1], got)
        under.locator(WORD % (1, "보류")).hover()
        settle(under)
        got = under.evaluate(
            """s=>{const t=document.getElementById('tip').getBoundingClientRect(),b=document.querySelector(s).getBoundingClientRect(); return t.bottom<=b.top;}""",
            WORD % (1, "보류"),
        )
        self.assertTrue(got, "the line's description no longer stands over its word")
        under.locator(WORD % (1, "채택")).hover()
        settle(under)
        self.assertTrue(
            under.evaluate(
                "()=>document.querySelector('#doc .pv[data-page=\"1\"]>.pv-onhint').getBoundingClientRect().height>0"
            ),
            "the line's context no longer shows on a hover",
        )
        self.assertFalse(under.evaluate("()=>document.getElementById('tip').classList.contains('tip-beside')"))


class WideTouch(PanelBase):
    """A touch screen wide enough for the panel."""

    DEVICE = {
        "viewport": {"width": 1920, "height": 1080},
        "is_mobile": True,
        "has_touch": True,
        "device_scale_factor": 1,
    }

    def test_the_rows_keep_apart_and_the_words_stay_while_a_reason_is_typed(self):
        """The title's two rows end above the words; a reason started moves no word; the '#N' link and a summary answer 44px."""
        page = self.on(**self.DEVICE)
        self.assertTrue(page.evaluate(SHAPE)["beside"])
        self.to(page, 2)
        page.locator('#pv-panel button[data-key="채택"]').tap()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.evaluate("()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})")
        settle(page)
        got = page.evaluate(
            "()=>{const p=document.getElementById('pv-panel');return p.querySelector('.vd-btns').getBoundingClientRect().top-p.querySelector('.pv-fig').getBoundingClientRect().bottom;}"
        )
        self.assertGreaterEqual(got, 0, "the title lies over the words")
        self.assertEqual(page.evaluate(MISSES_44, "#pv-panel .pv-ref"), [])
        self.to(page, 2, off=-500)
        self.assertEqual(page.evaluate(MISSES_44, '#doc .pv-sum[data-page="2"]'), [])
        self.to(page, 2)
        top = page.evaluate(PANEL)["wordTop"]
        page.locator('#pv-panel [data-act="pv-reason-open"]').tap()
        page.wait_for_selector("#pv-panel .pv-reason")
        settle(page)
        self.assertEqual(page.evaluate(PANEL)["wordTop"], top, "starting a reason moved the words")

    def test_a_summary_shows_its_press_and_a_long_press_only_describes(self):
        """Pressed, a summary is marked; a long press shows what it says and its release does not go to the page."""
        page = self.on(**self.DEVICE)
        self.to(page, 1, off=-500)
        s = page.locator('#doc .pv-sum[data-page="1"]')
        box = s.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        self.assertIn("inset", s.evaluate("e=>getComputedStyle(e).boxShadow"))
        page.mouse.move(x, y + 200)
        page.mouse.up()
        top = page.evaluate(TOP)
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        page.wait_for_function("()=>!document.querySelector('#tip').hidden", timeout=3000)
        self.assertIn("판정 없음", page.evaluate("()=>document.querySelector('#tip').textContent"))
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        nothing_follows(page)
        self.assertEqual(page.evaluate(TOP), top, "the long press's release brought the page")


class FarJump(PanelBase):
    """A jump to a far page glides past every page between: the panel is filled once, where it lands."""

    # Records every page the panel shows from now on (its data-page, at each change and each frame) and the page it shows
    # whenever it flashes.
    WATCH = """() => {const p = document.getElementById('pv-panel'), w = window.__shown = {pages: [p.dataset.page], flash: []};
      const note = () => {const n = p.dataset.page; if (w.pages[w.pages.length - 1] !== n) w.pages.push(n); if (p.classList.contains('flash') && !w.flash.includes(n)) w.flash.push(n);};
      new MutationObserver(note).observe(p, {attributes: true, attributeFilter: ['data-page', 'class']});
      const tick = () => {note(); requestAnimationFrame(tick);}; requestAnimationFrame(tick);}"""
    # The page list's jump from page 1 to page 5 (arrivePage), and at the first scroll event of its glide that brings page 3 or
    # a later one under the reading line while the viewer still glides, the pin list's redraw (drawPageVerdicts) - in the
    # page, in the same event: the jump, the look and the redraw are one call. A test that started the jump, then looked
    # on its frames from its own process, then redrew, had to catch the glide across three round trips: a test process
    # late by the glide's length never saw it under way (#423). A scroll event comes before the glide's end (scrollend),
    # so the redraw always meets the glide, however late the test or the frames are. Returns the page under the reading
    # line, whether the viewer glides and the page the panel shows, after the redraw; null if the glide ended first; and
    # when neither came within GLIDE_WAIT_MS of the jump (no glide at all), what the page stood at then (timeout).
    READ_AGAIN_ON_THE_WAY = """async wait => {const L = document.querySelector('#left');
      const at = await new Promise(done => {let timer = 0; const stop = n => {clearTimeout(timer); L.removeEventListener('scroll', look); L.removeEventListener('scrollend', end); done(n);};
        const look = () => {if (isAutoScrolling() && pageUnderReadingLine() >= 3) stop(pageUnderReadingLine());}, end = () => stop(0);
        timer = setTimeout(() => stop(-1), wait);
        L.addEventListener('scroll', look, {passive: true}); L.addEventListener('scrollend', end); arrivePage(5);});
      if (at < 0) return {timeout: wait, reading: pageUnderReadingLine(), gliding: isAutoScrolling(), top: L.scrollTop};
      if (!at) return null;
      drawPageVerdicts();
      return {at, gliding: isAutoScrolling(), panel: +document.getElementById('pv-panel').dataset.page};}"""
    # The same jump, and at the first scroll event of its glide past page 1 while the viewer still glides, the hand on the
    # pages (HAND_ON_PAGES, as a wheel's first event) - in the page, in the same event - then, on the next frame, the reading
    # page and the page the panel shows. The glide's end (scrollend) is kept from the viewer until then, so only the hand
    # can have let the panel go: a glide landing in that frame would have let it go too. Null if the glide ended first;
    # what the page stood at (timeout) when neither came within GLIDE_WAIT_MS of the jump.
    HAND_ON_THE_WAY = """async wait => {const L = document.querySelector('#left');
      let look = () => {}, hold = () => {}, ends = 0, timer = 0;
      try {const at = await new Promise(done => {look = () => {if (isAutoScrolling() && pageUnderReadingLine() > 1) done(pageUnderReadingLine());};
          hold = e => {if (e.target === L) {e.stopImmediatePropagation(); ends++; done(0);}};
          timer = setTimeout(() => done(-1), wait);
          addEventListener('scrollend', hold, true); L.addEventListener('scroll', look, {passive: true}); arrivePage(5);});
        clearTimeout(timer); L.removeEventListener('scroll', look);
        if (at < 0) return {timeout: wait, reading: pageUnderReadingLine(), gliding: isAutoScrolling(), top: L.scrollTop, ends};
        if (!at) return null;
        HAND_ON_PAGES();
        await new Promise(r => requestAnimationFrame(() => r()));
        return {at, reading: pageUnderReadingLine(), panel: +document.getElementById('pv-panel').dataset.page};}
      finally {clearTimeout(timer); L.removeEventListener('scroll', look); removeEventListener('scrollend', hold, true); if (ends) L.dispatchEvent(new Event('scrollend'));}}"""
    # How long the two above wait, from the jump, for the glide's scroll or its end: page.evaluate has no time limit of its
    # own, so a jump that never glides fails here, saying where the page stood, instead of holding the job to its limit.
    GLIDE_WAIT_MS = 10000

    def landed(self, page, n):
        page.wait_for_function(RESTING, polling="raf", timeout=10000)
        settle(page)
        got = (
            page.evaluate("readingPageWithLine()"),
            page.evaluate(PANEL)["page"],
            page.evaluate("()=>document.querySelector('#doc .pv-sum.on').dataset.page"),
        )
        self.assertEqual(got, (n, n, str(n)), got)
        self.assertTrue(page.locator("#section-page-t").inner_text().startswith("%d " % n))

    def test_the_panel_is_filled_once_where_an_outline_or_page_list_jump_lands(self):
        """From page 1 to page 5 by the page list's jump, and back to page 1 by an outline entry: the panel shows the page it
        left until the glide lands, then that page - never one passed (2, 3, 4). At rest the panel, the bold summary, the
        section strip and the keys name the page landed on: a digit saves there."""
        page = self.on()
        page.evaluate(self.WATCH)
        page.evaluate("arrivePage(5)")
        self.landed(page, 5)
        self.assertEqual(page.evaluate("window.__shown.pages"), ["1", "5"])
        page.evaluate(self.WATCH)
        page.evaluate("()=>{OUTLINE_ENTRIES=[{page:1,frac:0,title:'F01',level:0}]; pickOutline(0);}")
        self.landed(page, 1)
        self.assertEqual(page.evaluate("window.__shown.pages"), ["5", "1"])
        page.evaluate("searchToPage()")
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual([(p["page"], p["verdict"]) for p in self.pins().values()], [(1, "보류")])

    def test_a_cards_view_flashes_the_panel_when_it_shows_the_cards_page(self):
        """A verdict card's [보기] for page 5 from page 1: the panel flashes once it shows page 5, not while it still shows
        page 1."""
        pid = self.verdict(5, "채택")
        page = self.on(n_open=1)
        page.evaluate(self.WATCH)
        page.locator('#list .pin.card[data-id="%d"] button.b-view' % pid).click()
        self.landed(page, 5)
        self.assertEqual(page.evaluate("window.__shown"), {"pages": ["1", "5"], "flash": ["5"]})

    def test_a_list_read_again_during_the_glide_keeps_the_panel_held(self):
        """The pin list read again while the pages glide past page 3 (drawPageVerdicts): the panel still shows the page it
        left, and fills once where the jump lands. The redraw is made in the page as the glide passes (READ_AGAIN_ON_THE_WAY)."""
        page = self.on()
        page.evaluate(self.WATCH)
        got = page.evaluate(self.READ_AGAIN_ON_THE_WAY, self.GLIDE_WAIT_MS)
        self.assertIsNotNone(got, "the glide ended before page 3 came under the reading line")
        self.assertNotIn("timeout", got, "no scroll or scrollend within GLIDE_WAIT_MS of the jump: %r" % got)
        self.assertGreaterEqual(got["at"], 3, got)
        self.assertEqual((got["gliding"], got["panel"]), (True, 1), got)
        self.landed(page, 5)
        self.assertEqual(page.evaluate("window.__shown.pages"), ["1", "5"])

    def test_a_hand_on_the_pages_during_the_glide_lets_the_panel_follow_at_once(self):
        """The wheel during a jump's glide takes the pages over: the panel follows the reading page from the next frame. The
        hand comes in the page as the glide passes page 1, and the glide's end waits meanwhile (HAND_ON_THE_WAY)."""
        page = self.on()
        got = page.evaluate(self.HAND_ON_THE_WAY, self.GLIDE_WAIT_MS)
        self.assertIsNotNone(got, "the glide ended before it left page 1")
        self.assertNotIn("timeout", got, "no scroll or scrollend within GLIDE_WAIT_MS of the jump: %r" % got)
        self.assertGreater(got["reading"], 1, got)
        self.assertEqual(got["panel"], got["reading"], got)


class MixedWidths(PanelBase):
    """A figure document whose pages differ in width (612, 396, 792, 612, 504 pt; the list pages 612): the widest page decides
    the room, so scrolling never turns the panel on or off, every page stands on one axis beside it, and none lies under it or
    scrolls sideways."""

    WIDTHS = (1275, 825, 1650, 1275, 1050, 1275, 1275)  # page images at 150 dpi: 612, 396, 792, 612, 504, 612, 612 pt

    def setUp(self):
        super().setUp()
        for i, w in enumerate(self.WIDTHS, 1):
            (self.pages_dir / ("page-%d.png" % i)).write_bytes(blank_png(w, 1650))

    # Scrolled from the top to the end in steps of `step` px, two frames apart, by the hand: at every step the shape, the
    # in-view pages' centres and right edges, the panel's left edge, the page it shows and whether the area scrolls sideways.
    SWEEP = """async step => {const L = document.querySelector('#left'), frame = () => new Promise(r => requestAnimationFrame(() => r())), out = [];
      L.scrollTop = 0; await frame(); await frame();
      for (;;) {const lr = L.getBoundingClientRect(), p = document.getElementById('pv-panel'), pr = p ? p.getBoundingClientRect() : null;
        const pages = [...document.querySelectorAll('#doc .pg')].map(g => g.getBoundingClientRect()).filter(r => r.bottom > lr.top && r.top < lr.bottom);
        out.push({side: IS_BESIDE_PAGES, centres: pages.map(r => Math.round(r.left + r.width / 2)), rights: pages.map(r => r.right), panel: pr ? Math.round(pr.left) : null,
          shows: p ? +p.dataset.page : 0, read: pageUnderReadingLine(), sideways: L.scrollWidth > L.clientWidth});
        if (L.scrollTop >= L.scrollHeight - L.clientHeight - 1) break;
        HAND_ON_PAGES(); L.scrollTop += step; await frame(); await frame();}
      return out;}"""

    def test_the_widest_page_decides_and_scrolling_across_widths_near_the_bar_moves_nothing_sideways(self):
        """With the pin panel closed, the room beside the widest page (1056px at print size) made 361, 340 (between the bars,
        coming from above) and 329px: through the whole document in 90px steps the panel stays on, every page's centre is
        one, the panel stands at one place 24px or more right of every page in view and shows the reading page, and nothing
        scrolls sideways. 320px: the lines are under the pages, for every page. The pin panel opened at 1920 leaves the
        common page 444px but the widest 204px: the lines are under the pages - the common page's room put the panel on and
        the widest page's block took the column past the area, every page moving right under the panel."""
        page = self.on()
        self.assertEqual(page.evaluate("META.pages.map(p=>Math.round(p.pt_w))"), [612, 396, 792, 612, 504, 612, 612])
        self.assertGreaterEqual(page.evaluate("pdfAreaInnerWidth()-pageWidth(commonPageWidth(),PAGE_SCALE)"), 360)
        self.assertLess(page.evaluate(ROOM), 328)
        self.assertFalse(page.evaluate(SHAPE)["beside"])
        page.evaluate("setSide(false)")
        settle(page)
        for room in (361, 340, 329):
            with self.subTest(room=room):
                self.resize(page, room)
                steps = page.evaluate(self.SWEEP, 90)
                self.assertGreater(len(steps), 40)
                self.assertEqual({s["side"] for s in steps}, {True})
                self.assertEqual({s["sideways"] for s in steps}, {False})
                self.assertLessEqual(max(max(s["centres"]) - min(s["centres"]) for s in steps), 1, "pages off one axis")
                self.assertLessEqual(len({s["panel"] for s in steps}), 1, "the panel moved sideways")
                self.assertGreaterEqual(min(s["panel"] - max(s["rights"]) for s in steps), 23, "a page under the panel")
                self.assertEqual([s for s in steps if s["shows"] != s["read"]], [])
        self.resize(page, 320)
        steps = page.evaluate(self.SWEEP, 90)
        self.assertEqual({s["side"] for s in steps}, {False})
        self.assertEqual(page.evaluate(SHAPE)["lines"], TAKING)


class TallPanel(PanelBase):
    """A long reason being written in a short window (1920 x 400): the panel is taller than the PDF area shows and scrolls
    inside (.pv-tall)."""

    # The focused control: what it is, and by how much its focus ring (its outline past its edge) stays inside the panel's
    # view on each side (negative: cut), or its place outside the panel.
    RING = """() => {const a = document.activeElement, p = document.getElementById('pv-panel'); if (!a || !p.contains(a)) return {act: a ? (a.dataset.act || a.id || a.tagName) : null, inside: null};
      const c = getComputedStyle(a), out = (parseFloat(c.outlineWidth) || 0) + Math.max(0, parseFloat(c.outlineOffset) || 0), r = a.getBoundingClientRect(), b = p.getBoundingClientRect();
      const top = b.top + p.clientTop, left = b.left + p.clientLeft;
      return {act: a.dataset.act || a.className, ring: out > 0, inside: Math.round(Math.min(r.top - out - top, top + p.clientHeight - r.bottom - out, r.left - out - left, left + p.clientWidth - r.right - out))};}"""
    # Both scrollers rest: the PDF area and the panel stood still for ten frames.
    STILL = """() => {const L = document.querySelector('#left'), P = document.getElementById('pv-panel'), w = window.__still || (window.__still = {a: -1, b: -1, n: 0});
      if (L.scrollTop === w.a && P.scrollTop === w.b) w.n++; else {w.a = L.scrollTop; w.b = P.scrollTop; w.n = 0;} if (w.n < 10) return false; window.__still = null; return true;}"""
    TOPS = "()=>[document.getElementById('pv-panel').scrollTop, document.querySelector('#left').scrollTop]"

    def writing(self):
        page = self.on(viewport={"width": 1920, "height": 400})
        self.to(page, 2)
        page.locator(WORD % (2, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        # The save's undo chip stands in the panel and would leave after six seconds, in the middle of a test: it stays.
        page.evaluate(
            "()=>NOTICES.forEach(n=>{if(n.place==='chip'){clearTimeout(n.timer);n.life=NOTICE_LIFE.STICKY;}})"
        )
        page.locator(LINE_ACT % (2, "pv-reason-open")).click()
        settle(page)
        for i in range(10):
            page.keyboard.type("긴 이유의 줄 %d 입니다 " % i * 3)
            page.keyboard.press("Shift+Enter")
        settle(page)
        self.assertTrue(page.evaluate("()=>document.getElementById('pv-panel').classList.contains('pv-tall')"))
        return page

    def still(self, page):
        page.wait_for_function(self.STILL, polling="raf", timeout=10000)
        settle(page)
        return page.evaluate(self.TOPS)

    def test_tab_and_shift_tab_round_the_popover_show_every_control_whole_with_its_ring(self):
        """Tab twice round the popover and its line (the field, [접기], [닫기], [저장], the chip's [되돌리기], the words, '#1',
        [판정 취소]) and Shift+Tab back: every control is whole in the panel's view with its focus ring. The popover's loop
        focused without scrolling, which left the first word and the chip out of view, and the browser's Tab cut the ring
        at the panel's edge. The page does not move."""
        page = self.writing()
        top = page.evaluate(TOP)
        seen = []
        for key in ["Tab"] * 18 + ["Shift+Tab"] * 18:
            page.keyboard.press(key)
            settle(page)
            got = page.evaluate(self.RING)
            seen.append(got["act"])
            self.assertGreaterEqual(got["inside"], 0, (key, got))
        self.assertGreaterEqual(len(set(seen)), 8, seen)
        self.assertIn("pv-save", seen)
        self.assertIn("notice-act", seen)
        self.assertEqual(page.evaluate(TOP), top)

    def test_a_press_on_a_control_half_in_view_leaves_the_panel_where_it_is(self):
        """The panel scrolled to its top, the field half out of view below and the focus on a word: a press on the field's
        visible part focuses it without scrolling the panel under the pointer (a press is no keyboard focus to reveal)."""
        page = self.writing()
        page.locator(WORD % (2, "보류")).focus()
        page.evaluate("()=>{document.getElementById('pv-panel').scrollTop=0;}")
        settle(page)
        box = page.evaluate(
            """()=>{const p=document.getElementById('pv-panel').getBoundingClientRect(),f=document.querySelector('#pv-panel .pv-reason').getBoundingClientRect();
              return f.bottom>p.bottom&&f.top<p.bottom-20?[f.left+20,f.top+10]:null;}"""
        )
        self.assertIsNotNone(box, "the field is not half in view")
        page.mouse.click(*box)
        settle(page)
        self.assertEqual(page.evaluate(self.TOPS)[0], 0)
        self.assertEqual(page.evaluate("()=>document.activeElement.classList.contains('pv-reason')"), True)

    def test_with_the_pin_panel_closed_the_panel_keeps_above_the_cards_at_the_areas_foot(self):
        """The pin panel closed: its tool bar and the status line's hint float as cards at the PDF area's bottom right, under
        the panel. The tall panel ends above them, and the reason field, focused by Tab, is whole with its focus ring above
        them too: the hint covered its last line and ring."""
        page = self.on(viewport={"width": 1920, "height": 400})
        page.evaluate("setSide(false)")
        settle(page)
        self.to(page, 2)
        page.locator(WORD % (2, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.locator(LINE_ACT % (2, "pv-reason-open")).click()
        page.locator(FIELD).fill("\n".join("긴 이유 %d 12345" % i for i in range(50)))
        settle(page)
        page.locator(WORD % (2, "보류")).focus()
        for _ in range(10):
            page.keyboard.press("Tab")
            settle(page)
            if page.evaluate("()=>isReasonField(document.activeElement)"):
                break
        got = page.evaluate(
            """()=>{const p=document.getElementById('pv-panel'),f=document.activeElement,c=getComputedStyle(f),out=parseFloat(c.outlineWidth)+Math.max(0,parseFloat(c.outlineOffset)),
                pr=p.getBoundingClientRect(),fr=f.getBoundingClientRect(),cards=['bar2','banner','status-wide'].map(i=>document.getElementById(i)).filter(e=>e&&e.getClientRects().length).map(e=>e.getBoundingClientRect())
                  .filter(r=>r.height&&r.left<pr.right&&r.right>pr.left);
              return {tall:p.classList.contains('pv-tall'),field:isReasonField(f),cards:cards.length,
                panel:cards.every(r=>pr.bottom<=r.top),ring:cards.every(r=>fr.bottom+out<=r.top)&&fr.bottom+out<=pr.bottom};}"""
        )
        self.assertEqual(got, {"tall": True, "field": True, "cards": got["cards"], "panel": True, "ring": True})
        self.assertGreater(got["cards"], 0, "no card under the panel to keep clear of")

    def test_the_popover_lets_the_keyboard_out_and_tab_leaves_the_panel(self):
        """No trap: [접기] by key closes the popover and keeps the draft, and from there Tab reaches the panel's last control
        and leaves for the pin panel; Shift+Tab comes back into the panel. No message's window runs: Shift+Tab can land on the
        save chip's [되돌리기], and on a busy machine the chip's 6 s ended right then and took the focus with it."""
        page = self.writing()
        page.evaluate("()=>{armNotice=()=>{}; NOTICES.forEach(n=>clearTimeout(n.timer));}")
        for _ in range(12):
            if page.evaluate("()=>document.activeElement.dataset.act") == "pv-reason-fold":
                break
            page.keyboard.press("Tab")
            settle(page)
        page.keyboard.press("Enter")
        settle(page)
        self.assertFalse(page.evaluate("()=>!!document.querySelector('#pv-panel>.pv-pop')"))
        out = None
        for _ in range(12):
            page.keyboard.press("Tab")
            settle(page)
            got = page.evaluate(FOCUS)
            if got and not got["panel"]:
                out = got
                break
        self.assertTrue(out and out["id"] == "grip", out)
        page.keyboard.press("Shift+Tab")
        settle(page)
        self.assertTrue(page.evaluate(FOCUS)["panel"])

    def test_the_wheel_and_the_keys_scroll_the_panel_then_the_pages(self):
        """The wheel over the panel scrolls it to its end before the pages move, and back up; the scroll keys on a control in
        it do the same (↓ inside, PageDown at its end moves the pages). The reading page and the popover stay."""
        page = self.writing()
        page.evaluate("()=>{document.getElementById('pv-panel').scrollTop=0;}")
        start = self.still(page)
        box = page.evaluate(
            "()=>{const r=document.getElementById('pv-panel').getBoundingClientRect(); return [r.left+r.width/2, r.top+40];}"
        )
        page.mouse.move(*box)
        end = page.evaluate("()=>{const p=document.getElementById('pv-panel'); return p.scrollHeight-p.clientHeight;}")
        self.assertGreater(end, 40)
        page.mouse.wheel(0, 40)
        got = self.still(page)
        self.assertEqual((got[0] > start[0], got[1]), (True, start[1]), got)
        for _ in range(5):
            page.mouse.wheel(0, 120)
        got = self.still(page)
        self.assertEqual(got[0], end)
        self.assertGreater(got[1], start[1], "the wheel never reached the pages")
        page.mouse.wheel(0, -60)
        self.assertLess(self.still(page)[0], end)
        page.locator(LINE_ACT % (2, "pv-cancel")).focus()
        page.evaluate("()=>{document.getElementById('pv-panel').scrollTop=0;}")
        start = self.still(page)
        page.keyboard.press("ArrowDown")
        got = self.still(page)
        self.assertEqual((got[0] > 0, got[1]), (True, start[1]), got)
        for _ in range(4):
            page.keyboard.press("PageDown")
            got = self.still(page)
            if got[0] == end:
                break
        self.assertEqual(got, [end, start[1]], "PageDown moved the pages before the panel's end")
        page.keyboard.press("PageDown")
        got = self.still(page)
        self.assertGreater(got[1], start[1], "the keys never reached the pages")
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
        self.assertTrue(page.evaluate("()=>!!document.querySelector('#pv-panel>.pv-pop')"))


class Fallback(PanelBase):
    """Where the room is short, the lines stand under the pages exactly as 0.4.36 draws them."""

    LINES = """() => [...document.querySelectorAll('#doc .pgw')].map(b => [getComputedStyle(b).display,
      [...b.children].map(c => c.className.replace(/\\s*\\b(flash|pv-far)\\b/g, '') + '|' + (c.classList.contains('pv') ? c.style.width + '|' + c.textContent : ''))])"""

    def test_a_narrow_window_has_the_lines_under_the_pages_as_before_and_a_wide_one_put_back_draws_the_same(self):
        """1400 x 850 (CI's desktop): no panel, no summary, a line under each page. The same viewer opened at 1920 and made
        1400 again draws every block, line and width as the one opened at 1400."""
        self.verdict(2, "채택")
        narrow = self.on(n_open=1, viewport={"width": 1400, "height": 850})
        self.assertEqual(
            narrow.evaluate(SHAPE), {"beside": False, "panel": False, "lines": TAKING, "sums": 0, "side": False}
        )
        want = narrow.evaluate(self.LINES)
        wide = self.on(n_open=1)
        self.assertTrue(wide.evaluate(SHAPE)["beside"])
        wide.set_viewport_size({"width": 1400, "height": 850})
        settle(wide)
        wide.evaluate("()=>{document.querySelector('#left').scrollTop=0;}")
        settle(wide)
        self.assertEqual(
            wide.evaluate(SHAPE), {"beside": False, "panel": False, "lines": TAKING, "sums": 0, "side": False}
        )
        self.assertEqual(wide.evaluate(self.LINES), want)

    def test_the_foldable_and_the_phone_never_take_the_panel(self):
        """The unfolded foldable (both orientations), a tablet and a phone: lines under the pages, no panel."""
        for name in ("fold inner 841x673", "fold inner 673x841", "tablet 1024x768", "phone 390x844"):
            with self.subTest(device=name):
                page = self.on(**VIEWPORTS[name])
                got = page.evaluate(SHAPE)
                self.assertEqual((got["panel"], got["beside"], got["sums"]), (False, False, 0), got)
                self.assertEqual(got["lines"], TAKING, got)
