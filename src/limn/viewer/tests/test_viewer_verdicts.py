"""Verdict pins in the real viewer (docs/handbook/viewer.md §판정 핀; spec 2026-10-26-verdict-pins.md §뷰어, §검증 뷰어).

The three documents of helpers_figure.viewer_docs - a LaTeX manuscript (ms), a figure document (fig) and a view-only PDF
(rv) - each with a word file declaring 채택, 보류 and 삭제 (a confirm word), page: true on the figure and the PDF. The
composer's verdict row saves the selection and its note as a verdict; a page verdict line under each page saves a verdict
about the page's whole target and leaves the composer alone, says the newest verdict's state, and takes the place of its
page-size mark; a confirm word takes two presses bound to what it was armed on; the undo withdraws the pin; a verdict pin's
edit card keeps its verdict and target; a viewer reads the line without buttons. The figure document's and the PDF's picks
go to the real handler (the map pick; pdftotext stood in for), the manuscript's to BrowserBase's computed answer.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_verdicts.py
"""

import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from limn.pins.location import source as pick_source

import helpers_figure
from helpers import ps, split_resp, sq
from helpers_access import ALICE, BOB, member_add, member_set_role, talk_to
from helpers_browser import (
    IME_END_AFTER,
    IME_REPEAT_DELAY,
    IME_REPEAT_EVERY,
    MISSES_44,
    BrowserBase,
    booted,
    caret_to_end,
    caret_to_start,
    clock_now,
    clock_still,
    copy_selection,
    ime_commit,
    ime_commit_ended,
    ime_compose,
    ime_end_held,
    ime_end_with,
    ime_key_down,
    ime_key_press,
    ime_key_repeats,
    ime_key_up,
    nothing_follows,
    paste_clipboard,
    redo_edit,
    settle,
    undo_edit,
    until,
    wait_out_double_press,
    watch_idle,
)
from helpers_csp import add_test_style

WORDS = {"format": "limn-verdicts/1", "verdicts": [{"key": "채택"}, {"key": "보류"}, {"key": "삭제", "confirm": True}]}
AGENT = {"Tailscale-User-Login": "agentb@example.com", "Tailscale-User-Name": "Agent B"}
CAROL_VIEWER = {"Tailscale-User-Login": "carol@example.com", "Tailscale-User-Name": "Carol Lee"}
# Ends every save chip on the pages now, as its window would (a line's words hold their descriptions back while one stands).
END_CHIPS = "()=>NOTICES.forEach(n=>{if(n.place==='chip')endNotice(n,false);})"
# The text of page n's line (its state, without [판정 취소], [이유 추가] or a draft's mark and the dot before them), its
# buttons' words, the [판정 취소] it offers
# (the pin it takes back, or null), and whether its line is there at all.
LINE = """n => {const l = document.querySelector('#doc .pv[data-page="' + n + '"]'); if (!l) return null;
  const t = [...l.querySelector('.pv-t').childNodes].filter(n => !(n.classList && (n.classList.contains('pv-cn') || n.classList.contains('pv-un') || n.classList.contains('pv-ra')))).map(n => n.textContent).join(' ');
  const c = l.querySelector('button.pv-cancel');
  return {text: t.replace(/·/g, ' · ').replace(/\\s+/g, ' ').trim(), pin: l.dataset.pin || null, cancel: c ? Number(c.dataset.ref) : null,
    words: [...l.querySelectorAll('button.vd-b')].map(b => b.textContent), tips: [...l.querySelectorAll('button.vd-b')].map(b => b.dataset.tip)};}"""
# A smooth scroll of the PDF area to page 2's top that the viewer did not start (no jump of its own, so its guard judges the
# scroll by the hand's last touch: layout/flow-scroll.ts isAutoScrolling), held open: the browser's end of it (scrollend) is kept from
# the viewer and counted until glide_let_go hands it on. The browser's glide is over in about half a second, and a test that
# looked or pressed its key one round trip after starting it found it over on a loaded runner: IS_GLIDING read false, or was
# never seen true (#423). Run with the page's clock standing still (clock_still), so that the guard's own lapse - a second
# after the last scroll event - does not run either: the glide is on when the key comes, however long the test takes.
GLIDE_HELD = """() => {const L = document.querySelector('#left'), r = document.getElementById('p2').getBoundingClientRect();
  const held = window.__glideHeld = {ends: 0, hold: e => {if (e.target === L) {e.stopImmediatePropagation(); held.ends++;}}};
  addEventListener('scrollend', held.hold, true);
  L.scrollTo({top: L.scrollTop + r.top - L.getBoundingClientRect().top, behavior: 'smooth'});}"""


def glide_let_go(page):
    """End the glide GLIDE_HELD holds: once the browser has ended it (the pages at rest), the viewer gets its scrollend, and
    the page's clock runs at real speed again."""
    until(page, "window.__glideHeld.ends > 0")
    page.evaluate(
        "() => {removeEventListener('scrollend', __glideHeld.hold, true); document.querySelector('#left').dispatchEvent(new Event('scrollend'));}"
    )
    page.clock.resume()


class VerdictBase(BrowserBase):
    """The three documents with their word files; the figure's and the PDF's picks reach the real handler."""

    def setUp(self):
        super().setUp()
        self.ms, self.fig, self.rv = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        src = ps.APP.C.src
        self.word_files = {
            "ms": src / "main.limnverdicts.json",
            "fig": self.fig.main.parent / "figures.limnverdicts.json",
            "rv": src / "reviewer.limnverdicts.json",
        }
        for key, path in self.word_files.items():
            path.write_text(json.dumps({**WORDS, "page": key != "ms"}, ensure_ascii=False), encoding="utf-8")
        member_add(ps.APP.C.state, AGENT["Tailscale-User-Login"], "agent")
        self.fail_pin = 0  # how many POST /api/pin to lose on the network (route.abort)
        self.held: list | None = (
            None  # POST /api/pin routes held unanswered while not None (release with self.release())
        )
        self.held_pick: list | None = None  # POST /api/pick routes held unanswered while not None
        self.held_list: list | None = None  # GET /api/pins (the pin list) held unanswered while not None
        patch = mock.patch.object(pick_source, "region_text", return_value="")
        patch.start()
        self.addCleanup(patch.stop)

    def take_held_list(self, page, timeout_ms=10000):
        """The held GET /api/pins routes, once the viewer has asked for the list at least once; stops holding.
        The page verdict line can draw before the list is asked for, so taking the routes as soon as the line is
        there could take none and let the real list through unheld (a CI flake: the line read the verdict, not
        '판정 읽는 중…')."""
        return self._take_held(page, "held_list", "the viewer never asked for the pin list", timeout_ms)

    def take_held(self, page, timeout_ms=10000):
        """The held POST /api/pin routes, once the viewer has sent a pin's save at least once; stops holding. A page line's
        save sends its pick first, so its POST /api/pin can still be on its way while the line says it saves (SAVING_LINES)."""
        return self._take_held(page, "held", "the viewer never sent a pin's save", timeout_ms)

    def _take_held(self, page, name, never, timeout_ms):
        """The routes held in self.<name>, once one is there (the route handler runs while Playwright waits on the page),
        and stops holding them; fails with `never` after timeout_ms."""
        waited = 0
        while not getattr(self, name):
            if waited >= timeout_ms:
                self.fail(never)
            page.wait_for_timeout(20)
            waited += 20
        held = getattr(self, name)
        setattr(self, name, None)
        return held

    def route(self, route):
        """A pick on the figure or the PDF goes to the handler; the manuscript's gets the computed answer. A new pin's POST
        may be lost (fail_pin) or held (held)."""
        rq = route.request
        if urlparse(rq.url).path == "/api/pins" and rq.method == "GET" and self.held_list is not None:
            self.held_list.append(route)
            return None
        if urlparse(rq.url).path == "/api/pick" and self.held_pick is not None:
            self.held_pick.append(route)
            return None
        if urlparse(rq.url).path == "/api/pin" and rq.method == "POST":
            if self.fail_pin:
                self.fail_pin -= 1
                return route.abort()
            if self.held is not None:
                self.held.append(route)
                return None
        if urlparse(rq.url).path == "/api/pick" and (json.loads(rq.post_data or "{}").get("doc") in ("fig", "rv")):
            return self.forward(route)
        return super().route(route)

    def call(self, method, path, body=None, who=ALICE):
        """One request to the handler as who (Tailscale headers, a same-origin Origin on a POST) -> (status, JSON)."""
        data = json.dumps(body).encode() if body is not None else b""
        h = {"Host": "127.0.0.1:18999", **who}
        if data:
            h.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
        if method == "POST":
            h["Origin"] = "http://127.0.0.1:18999"
        raw = ("%s %s HTTP/1.1\r\n" % (method, path) + "".join("%s: %s\r\n" % kv for kv in h.items()) + "\r\n").encode()
        code, _, out = split_resp(talk_to(ps, raw + data))
        return code, json.loads(out or b"null")

    def release(self):
        """Answer every held POST /api/pin and stop holding."""
        held, self.held = self.held or [], None
        for r in held:
            self.forward(r)

    def pins(self):
        """Every pin as GET /api/pins?all=1 answers, by id."""
        return {p["id"]: p for p in self.call("GET", "/api/pins?all=1")[1]}

    def on(self, doc, n_open=0, **device):
        """The viewer showing document doc, settled (a phone in Firefox without is_mobile, a mode it does not have)."""
        if self.BROWSER_ENGINE == "firefox":
            device.pop("is_mobile", None)
        page = self.open(n_open, **device)
        if doc != "ms":
            page.evaluate("k=>switchDoc(k)", doc)
            page.wait_for_function("k=>DOC===k&&META&&META.doc===k&&document.querySelector('#p1')", arg=doc)
            settle(page)
        return page

    def press_page(self, page, n, key):
        """Press word key on page n's line once and wait until the new pin is on the list; its id. A press that saves
        nothing fails at once with what happened: the pointer and click events the document saw and their targets, where
        the click went, the element under that point now, whether the button and the line are still the elements that
        were pressed, the page's save state and its status line. It is never pressed again: a press lost to the viewer
        re-laying out or replacing what was under the pointer is the bug this would hide."""
        from playwright.sync_api import (
            TimeoutError as PlaywrightTimeout,
        )  # as helpers_browser: only where a browser runs

        before = set(self.pins())
        want = len([p for p in self.pins().values() if p.get("state") == "open"]) + 1
        line, btn = '#doc .pv[data-page="%d"]' % n, '#doc .pv[data-page="%d"] button[data-key="%s"]' % (n, key)
        page.evaluate(PRESS_WATCH, [line, btn])
        box = page.locator(btn).bounding_box()
        page.locator(btn).click()
        try:
            page.wait_for_function("n=>OPEN_ALL.length>=n", arg=want, timeout=10000)
        except PlaywrightTimeout:
            at = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2] if box else None
            self.fail("the press on %s saved nothing: %s" % (btn, page.evaluate(PRESS_SEEN, [line, btn, at])))
        settle(page)
        (new,) = set(self.pins()) - before
        return new

    def run_until_saved(self, page, n):
        """Runs the page's stopped clock (clock_still) on, 10 ms at a time, until no save is out and n verdicts are open: from here
        the test stands within 10 ms of the save's end by the page's time, however slow the machine is."""
        give_up = time.monotonic() + 20
        while not page.evaluate("n=>SAVING_LINES.size===0&&OPEN_ALL.length===n", n):
            self.assertLess(time.monotonic(), give_up, "the press was not saved")
            page.clock.run_for(10)

    def reload(self, page):
        """The list read again (an agent's change elsewhere)."""
        page.evaluate("loadPins()")
        settle(page)


class NoticeFocus(VerdictBase):
    """A button that goes with its message leaves the focus on the line or the pages, not on nothing: Tab would start again
    from the top of the page. The press on an action had this already; the window's end and [x] did not."""

    WHERE = """() => {const a = document.activeElement; if (!a || a === document.body) return 'nothing';
      const l = a.closest('#doc .pv'); return l ? 'line ' + l.dataset.page : a.id || a.className;}"""
    END = "() => NOTICES.forEach(n => {if (n.life === NOTICE_LIFE.TIMER) {n.at = 0; n.hover = false; armNotice(n);}})"

    def chip(self, page):
        self.press_page(page, 2, "보류")
        act = '#doc .pv[data-page="2"]>.nt-chip [data-act="notice-act"]'
        page.wait_for_selector(act)
        return act

    def line_note(self, page):
        """A timed message with an action on the status line; the selector of its buttons."""
        n = page.evaluate(
            "() => lineNote('시험', NOTICE_KIND.INFO, {label: '되돌리기', fn: () => {}}, {literal: true, life: NOTICE_LIFE.TIMER}).n"
        )
        act = '#status [data-n="%d"]' % n
        page.wait_for_selector(act)
        return act

    def test_the_end_of_a_window_leaves_the_focus_on_the_line(self):
        """A save chip's [되돌리기] with the focus when its six seconds end: the focus goes to the line of the chip's page."""
        page = self.on("fig")
        act = self.chip(page)
        page.locator(act).focus()
        page.evaluate(self.END)
        page.wait_for_function("s => !document.querySelector(s)", arg=act)
        self.assertEqual(page.evaluate(self.WHERE), "line 2")

    def test_the_end_of_a_window_leaves_a_focus_that_is_elsewhere(self):
        """The focus on something else stays there: the window takes nothing from a person who has moved on."""
        page = self.on("fig")
        act = self.chip(page)
        page.locator("#section-page").focus()
        page.evaluate(self.END)
        page.wait_for_function("s => !document.querySelector(s)", arg=act)
        self.assertEqual(page.evaluate(self.WHERE), "section-page")

    def test_the_end_of_a_window_without_page_lines_leaves_the_focus_on_the_pages(self):
        """On a document with no page lines ("ms") the focus goes to the PDF's scroller, where the keys scroll."""
        page = self.on("ms")
        note = self.line_note(page)
        page.locator(note + '[data-act="notice-act"]').focus()
        page.evaluate(self.END)
        page.wait_for_function("s => !document.querySelector(s)", arg=note)
        self.assertEqual(page.evaluate(self.WHERE), "left")

    def test_the_end_of_a_window_keeps_the_focus_out_of_the_pages_while_a_reply_is_open(self):
        """A card's reply open: inside the pages a digit is a verdict key, so a window's end does not put the focus there,
        and a 2 changes no verdict (it took a page's 보류 back)."""
        page = self.on("fig")
        pid = self.press_page(page, 2, "보류")
        page.evaluate("id => openReply(id)", pid)
        page.wait_for_function("() => !!REPLY")
        note = self.line_note(page)
        act = page.locator(note + '[data-act="notice-act"]')
        act.focus()
        self.assertEqual(page.evaluate("()=>document.activeElement.dataset.act"), "notice-act")
        page.evaluate(self.END)
        page.wait_for_function("s => !document.querySelector(s)", arg=note)
        self.assertEqual(page.evaluate(self.WHERE), "nothing")
        page.keyboard.press("2")
        settle(page)
        self.assertEqual(self.pins()[pid]["state"], "open")

    def test_closing_a_message_leaves_the_focus_on_the_reading_line(self):
        """[x] pressed from the keyboard takes its own button away: the focus goes to the reading page's line."""
        page = self.on("fig")
        note = self.line_note(page)
        page.locator(note + '[data-act="notice-x"]').focus()
        page.keyboard.press("Enter")
        page.wait_for_function("s => !document.querySelector(s)", arg=note)
        self.assertEqual(page.evaluate(self.WHERE), "line %d" % page.evaluate("READING_LINE_PAGE"))


class ComposerRow(VerdictBase):
    """The composer's verdict row: shown with words, saves the selection as a verdict, two presses for a confirm word."""

    def test_the_row_offers_the_words_in_file_order_only_where_there_are_words(self):
        """With words the row stands after the note and before the kind row: '판정 바로 저장' and a button per word in file
        order, the confirm word in the danger colour, each saying that a press saves the selection and note at once; without a
        word file there is no row and no page line."""
        page = self.on("ms")
        self.open_composer(page)
        row = page.evaluate("""()=>{const r=document.querySelector('#c-verdict-row'), kids=[...document.querySelector('#composer').children].map(e=>e.id);
          return {shown: !r.hidden && r.getClientRects().length>0, words: [...r.querySelectorAll('button')].map(b=>b.textContent),
            lead: r.querySelector('.vd-l').textContent, tip: r.querySelector('button').dataset.tip,
            confirm: [...r.querySelectorAll('button.vd-confirm')].map(b=>b.dataset.key), order: kids.indexOf('c-verdict-row') - kids.indexOf('c-kind-row'),
            afterNote: !!(document.querySelector('#note').compareDocumentPosition(r) & Node.DOCUMENT_POSITION_FOLLOWING)};}""")
        want = {"shown": True, "words": ["채택", "보류", "삭제"], "confirm": ["삭제"], "order": -1, "afterNote": True}
        want.update(lead="판정 바로 저장", tip="누르면 지금 선택과 메모를 채택 판정 핀으로 바로 저장합니다")
        self.assertEqual(row, want)
        self.assertEqual(page.locator("#popover-verdict, #sel-pop .vd-b").count(), 0)  # never in the note popover
        for f in self.word_files.values():
            f.unlink()
        page = self.on("ms")
        self.open_composer(page)
        self.assertTrue(page.evaluate("document.querySelector('#c-verdict-row').hidden"))
        page = self.on("fig")
        self.assertEqual(page.locator("#doc .pv").count(), 0)

    def test_a_word_saves_the_selection_and_its_note_as_a_verdict_pin(self):
        """채택 saves the selection with its note as a fix request carrying the verdict and no suggestion; the composer
        closes, '#N 저장됨' is offered, and the card's badge reads '판정 채택'."""
        page = self.on("ms")
        self.open_composer(page)
        page.fill("#note", "keep it")
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual(
            (pin["verdict"], pin["note"], pin["kind_req"], "suggest" in pin), ("채택", "keep it", "fix", False)
        )
        self.assertTrue(page.evaluate("document.querySelector('#composer').hidden"))
        self.assertIn("#%d 저장됨" % pin["id"], page.evaluate("document.body.textContent"))
        self.assertEqual(page.locator('.pin[data-id="%d"] .tags .badge-verdict' % pin["id"]).inner_text(), "판정 채택")

    def test_a_confirm_word_takes_two_presses_bound_to_what_it_armed_on(self):
        """삭제's first press saves nothing: it reads '삭제 확정' and a screen reader hears that the next press saves. Esc,
        a press elsewhere, another range and the time running out each let it go; two presses in a row save it."""
        page = self.on("ms")
        self.open_composer(page)
        btn = '#c-verdict-row button[data-key="삭제"]'

        def arm():
            page.locator(btn).click()
            settle(page)
            self.assertEqual(page.locator(btn).inner_text(), "삭제 확정")

        arm()
        self.assertEqual(self.pins(), {})
        self.assertIn("한 번 더 누르면 저장합니다", page.evaluate("document.querySelector('#sr-news').textContent"))
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제")
        self.assertFalse(page.evaluate("document.querySelector('#composer').hidden"))  # Esc only let the press go
        self.assertEqual(page.evaluate("document.querySelector('#sr-news').textContent"), "삭제 확정을 풀었습니다")
        arm()
        page.locator("#note").click()
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제")
        arm()
        page.locator("#c-levels button:not(.on)").first.click()  # another range
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제")
        arm()
        page.wait_for_function("!ARMED_VERDICT", timeout=8000)  # 4s
        self.assertEqual(page.locator(btn).inner_text(), "삭제")
        self.assertEqual(self.pins(), {})
        arm()
        page.locator(btn).click()
        page.wait_for_function("OPEN_ALL.length===1")
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["삭제"])

    def test_a_question_or_a_suggested_edit_turns_the_words_off_with_the_reason(self):
        """The kind 질문 and [제안 수정] on each turn every word off with its reason under them; back to a fix request with the
        switch off, they are on again."""
        page = self.on("ms")
        self.open_composer(page)
        state = "()=>({off:[...document.querySelectorAll('#c-verdict-row button')].every(b=>b.disabled),why:(document.querySelector('#c-verdict-row .vd-why')||{}).textContent||''})"
        page.locator('#c-kind button[data-kind="question"]').click()
        settle(page)
        s = page.evaluate(state)
        self.assertTrue(s["off"], s)
        self.assertEqual(s["why"], "질문에는 판정을 붙이지 않습니다 — 아래에서 [수정 요청]을 고릅니다")
        page.locator('#c-kind button[data-kind="fix"]').click()
        settle(page)
        self.assertEqual(page.evaluate(state), {"off": False, "why": ""})
        page.locator("#c-sg-tg").click()
        settle(page)
        s = page.evaluate(state)
        self.assertTrue(s["off"], s)
        self.assertEqual(s["why"], "판정을 저장하려면 [제안 수정]을 끕니다")

    def test_the_edit_card_of_a_verdict_pin_offers_its_note_only(self):
        """A verdict pin's edit card has no kind, range, suggestion or [위치 다시 잡기]; its note is saved and the
        verdict stays."""
        page = self.on("ms")
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="보류"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        (pid,) = self.pins()
        page.evaluate("id=>openEdit(id)", pid)
        settle(page)
        shown = page.evaluate("""()=>Object.fromEntries(['.e-kind','.e-sg-row','.e-levels','.e-xp','.b-repick','.e-note','.b-esave']
          .map(s=>{const e=document.querySelector('.edit '+s); return [s, !!e&&e.getClientRects().length>0];}))""")
        self.assertEqual(
            shown,
            {
                ".e-kind": False,
                ".e-sg-row": False,
                ".e-levels": False,
                ".e-xp": False,
                ".b-repick": False,
                ".e-note": True,
                ".b-esave": True,
            },
        )
        page.fill(".edit .e-note", "later note")
        page.locator(".edit .b-esave").click()
        page.wait_for_function("!EDITOR.current")
        settle(page)
        pin = self.pins()[pid]
        self.assertEqual((pin["note"], pin["verdict"]), ("later note", "보류"))


class PageLine(VerdictBase):
    """The page verdict line of a figure document and a view-only PDF."""

    def test_a_page_verdict_takes_the_page_figure_and_leaves_the_composer(self):
        """On the figure, a selection with a note open: 채택 on page 1's line saves a verdict about the page's figure
        (el.path == [el.id]) with no note, and the selection and its note stay. The line says it, its page-size mark is not
        drawn and [보기] goes to the line; another word is a new pin, which the line now shows, with the earlier one as
        '이전 1건' (named '이전 판정 1건 · 새 판정으로 대체됨') and no page-size mark either - the line accounts for both. Page 2 has none. The line
        reads '판정 #N 채택 · 처리 대기'; its current word is pressed and says a press takes it back, the others that a press
        saves them as the page's verdict."""
        page = self.on("fig")
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:p[0]*META.pages[0].pt_w,y0:p[1]*META.pages[0].pt_h,"
            "x1:(p[0]+p[2])*META.pages[0].pt_w,y1:(p[1]+p[3])*META.pages[0].pt_h,frac:p});}",
            list(helpers_figure.CELL_DRAG),
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        page.fill("#note", "draft")
        sel = page.evaluate("JSON.stringify([COMPOSE.current.lo,COMPOSE.current.hi,COMPOSE.current.elSel.id])")
        first = self.press_page(page, 1, "채택")
        pin = self.pins()[first]
        self.assertEqual((pin["verdict"], pin["el"]["path"], pin["el"]["id"], pin["note"]), ("채택", ["B2"], "B2", ""))
        self.assertEqual(
            page.evaluate(
                "[document.querySelector('#note').value, !document.querySelector('#composer').hidden, "
                "JSON.stringify([COMPOSE.current.lo,COMPOSE.current.hi,COMPOSE.current.elSel.id])]"
            ),
            ["draft", True, sel],
        )
        page.evaluate(
            END_CHIPS
        )  # while its save chip stands the line's words hold their descriptions back (TipAfterSave)
        settle(page)
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["pin"], line["words"]), (str(first), ["채택", "보류", "삭제"]))
        self.assertEqual(line["text"], "판정 #%d 채택 · 처리 대기" % first)
        self.assertEqual(
            line["tips"],
            [
                "지금 판정입니다 · 다시 누르면 이 판정을 거둡니다(판정 취소)",
                "누르면 이 쪽의 판정으로 저장합니다 · 다시 누르면 거둡니다",
                "누르면 이 쪽의 판정으로 저장합니다 · 다시 누르면 거둡니다",
            ],
        )
        self.assertEqual(page.locator('.mark[data-pin="%d"]' % first).count(), 0)
        self.assertIn("판정 없음", page.evaluate(LINE, 2)["text"])
        second = self.press_page(page, 1, "보류")
        line = page.evaluate(LINE, 1)
        self.assertEqual(line["pin"], str(second))
        self.assertEqual(line["text"], "판정 #%d 보류 · 처리 대기 · 이전 1건" % second)
        self.assertEqual(
            page.evaluate("document.querySelector('#doc .pv[data-page=\"1\"] .pv-early').getAttribute('aria-label')"),
            "이전 판정 1건 · 새 판정으로 대체됨",
        )
        self.assertEqual(page.locator('.mark[data-pin="%d"]' % first).count(), 0)
        self.assertEqual(page.locator('.mark[data-pin="%d"]' % second).count(), 0)
        page.evaluate("id=>jumpPin(id)", second)
        self.assertTrue(
            page.evaluate("document.querySelector('#doc .pv[data-page=\"1\"]').classList.contains('flash')")
        )

    def test_the_line_says_each_state_and_the_newest_number_wins(self):
        """On the PDF, in one order '판정 #N 채택 · <state>': 처리 대기, then '처리 중(Agent B)' once that agent claims it (the
        claimer named, not the author), 검토 대기 once it
        closes it; the number is a link to the card. On page 2 a newer
        verdict by someone else that a person closed reads '처리됨' with its author, and the older open one stays an
        earlier verdict - closing the newest never brings the older back."""
        page = self.on("rv")
        a = self.press_page(page, 1, "채택")
        self.assertEqual(page.evaluate(LINE, 1)["text"], "판정 #%d 채택 · 처리 대기" % a)
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % a, {}, AGENT)[0], 200)
        self.reload(page)
        self.assertEqual(page.evaluate(LINE, 1)["text"], "판정 #%d 채택 · 처리 중(Agent B)" % a)
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % a, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        self.assertEqual(page.evaluate(LINE, 1)["text"], "판정 #%d 채택 · 검토 대기" % a)
        page.locator('#doc .pv[data-page="1"] .pv-ref').click()
        page.wait_for_function("id=>document.querySelector('.pin[data-id=\"'+id+'\"].flash')", arg=a)
        older = self.press_page(page, 2, "보류")
        build = page.evaluate("META.pages_build")
        code, made = self.call(
            "POST",
            "/api/pin",
            {
                "doc": "rv",
                "page": 2,
                "frac": [0, 0, 1, 1],
                "pdf_build": build,
                "note": "",
                "kind_req": "fix",
                "assignee": "agent",
                "verdict": "채택",
            },
            BOB,
        )
        self.assertEqual(code, 200, made)
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % made["id"], {}, ALICE)[0], 200)
        self.reload(page)
        line = page.evaluate(LINE, 2)
        self.assertEqual(line["pin"], str(made["id"]))
        self.assertRegex(line["text"], r"^판정 #%d 채택 · 처리됨 · Bob .+ 이전 1건$" % made["id"])
        page.locator('#doc .pv[data-page="2"] .pv-early').click()
        page.wait_for_function("id=>document.querySelector('.pin[data-id=\"'+id+'\"].flash')", arg=older)

    def test_the_undo_withdraws_the_verdict_and_says_so_when_it_was_being_handled(self):
        """'#N 저장됨 [되돌리기]' on the line deletes the pin and opens no composer; one an agent claimed meanwhile still goes,
        and the status line says it may already have run - the whole sentence on the folded line."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        page.locator('#doc .pv[data-page="1"] .nt-chip [data-act="notice-act"]').click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertNotIn(a, self.pins())
        self.assertTrue(page.evaluate("document.querySelector('#composer').hidden"))
        b = self.press_page(page, 1, "채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % b, {}, AGENT)[0], 200)
        page.locator('#doc .pv[data-page="1"] .nt-chip [data-act="notice-act"]').click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=b)
        settle(page)
        self.assertIn(
            "처리 중이던 판정이라 이미 실행됐을 수 있습니다",
            page.evaluate("document.querySelector('#status .st-msg,#status').innerText"),
        )

    def test_a_confirm_word_on_the_line_is_bound_to_its_page(self):
        """삭제 armed on page 1 is let go by a press on page 2's line, and two presses on one page save it."""
        page = self.on("fig")
        one, two = ('#doc .pv[data-page="%d"] button[data-key="삭제"]' % n for n in (1, 2))
        page.locator(one).click()
        settle(page)
        self.assertEqual(page.locator(one).inner_text(), "삭제 확정")
        page.locator(two).click()
        settle(page)
        self.assertEqual((page.locator(one).inner_text(), page.locator(two).inner_text()), ("삭제", "삭제 확정"))
        page.locator(two).click()
        page.wait_for_function("OPEN_ALL.length===1")
        self.assertEqual([(p["verdict"], p["el"]["id"]) for p in self.pins().values()], [("삭제", "B3")])

    def test_the_page_list_the_cards_and_the_done_row_carry_the_verdict(self):
        """The page list ends page 1's row with '#N 채택'; the card's badge reads '판정 채택', and so does the done row."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        page.evaluate("togglePageList(document.querySelector('#section-page'))")
        settle(page)
        self.assertEqual(page.locator('#page-pop-list .pl-row[data-page="1"] .pl-v').inner_text(), "#%d 채택" % a)
        self.assertEqual(page.locator('#page-pop-list .pl-row[data-page="2"] .pl-v').count(), 0)
        self.assertEqual(page.locator('.pin[data-id="%d"] .tags .badge-verdict' % a).inner_text(), "판정 채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % a, {}, ALICE)[0], 200)
        page.evaluate("selectSection('done')")
        self.reload(page)
        self.assertEqual(page.locator('.arc-row[data-id="%d"] .badge-verdict' % a).inner_text(), "판정 채택")
        self.assertIn("처리됨", page.evaluate(LINE, 1)["text"])

    def test_without_page_verdicts_the_marks_are_as_before(self):
        """page: false on the PDF: no line, and a whole-page verdict pin is drawn as its mark."""
        build = self.on("rv").evaluate("META.pages_build")
        code, made = self.call(
            "POST",
            "/api/pin",
            {
                "doc": "rv",
                "page": 1,
                "frac": [0, 0, 1, 1],
                "pdf_build": build,
                "note": "",
                "kind_req": "fix",
                "assignee": "agent",
                "verdict": "채택",
            },
        )
        self.assertEqual(code, 200, made)
        self.word_files["rv"].write_text(json.dumps({**WORDS, "page": False}, ensure_ascii=False), encoding="utf-8")
        page = self.on("rv", n_open=1)
        self.assertEqual(page.locator("#doc .pv").count(), 0)
        self.assertEqual(page.locator('.mark[data-pin="%d"]' % made["id"]).count(), 1)

    def test_the_figure_page_body_takes_only_the_page_figure(self):
        """pageVerdictBody: a rung whose element is its own path's root, else a region whose element is, else - the pick
        chose an element inside the figure, a region answer or a ladder without the root - a region over the whole page
        naming that element's figure; an answer naming no element gives nothing, so nothing is saved; a PDF's region is
        kept as it is. Lines go with the version of the script they were counted in."""
        page = self.on("ms")
        out = page.evaluate("""()=>{const root={id:'B2',path:['B2'],frac:[0,0,1,1]},panel={id:'B2/p',path:['B2','B2/p'],frac:[0,0,.5,1]};
          const line={file:'f',name:'s.py',page:1,lo:3,hi:9,raw_lo:3,raw_hi:9,via:'map',score:1,frac:[0,0,1,1],quote:'',pdf_build:'b',src_mtime:7.5};
          const rung=pageVerdictBody({...line,el:panel,levels:[{level:'el:1',lo:4,hi:6,el:panel},{level:'fig',lo:1,hi:40,el:root}]},'figure');
          return [rung&&[rung.lo,rung.hi,rung.scope,rung.kind,rung.el.id,rung.src_mtime], !!pageVerdictBody({kind:'region',page:1,frac:[0,0,1,1],el:root},'figure'),
            pageVerdictBody({kind:'region',page:1,frac:[0,0,1,1],quote:'q',pdf_build:'b',el:panel},'figure'),
            pageVerdictBody({...line,el:panel,levels:[{level:'el:1',lo:4,hi:6,el:panel}]},'figure'),
            pageVerdictBody({kind:'region',page:1,frac:[0,0,1,1],quote:'',pdf_build:'b'},'figure'),
            pageVerdictBody({kind:'region',page:2,frac:[0,0,1,1],quote:'q',pdf_build:'b'},'pdf')];}""")
        whole = {
            "page": 1,
            "frac": [0, 0, 1, 1],
            "quote": "",
            "pdf_build": "b",
            "el": {"id": "B2", "path": ["B2"], "frac": [0, 0, 1, 1]},
        }
        self.assertEqual(
            out,
            [
                [1, 40, "fig", "figure", "B2", 7.5],
                True,
                whole,
                whole,
                None,
                {"page": 2, "frac": [0, 0, 1, 1], "quote": "q", "pdf_build": "b"},
            ],
        )

    def test_a_page_verdict_takes_the_figure_where_a_large_element_wins_the_whole_page_pick(self):
        """A figure element covering 40% of the page or more wins the line's whole-page pick (pick_element), as on the
        concept figures' pages 1 and 17: page 1's lanes, drawn without code, gave a region answer naming the lanes and page
        2's rows, whose figure has no code of its own, a ladder without the figure's rung. Both pages said '이 그림은 쪽
        판정을 받지 못합니다' and saved nothing; each press now saves the verdict of the page's figure (el.path == [el.id])
        over the whole page."""
        fmap = {
            "format": "limn-figure-map/1",
            "pdf": "figures.pdf",
            "pdf_sha256": "0" * 64,
            "pages": [
                {
                    "page": 1,
                    "figure": "B3",
                    "title": "[후보] Information boundary",
                    "elements": [
                        {"id": "B3", "frac": [0, 0, 1, 1], "src": {"file": "src/B2_calendar.py", "lo": 12, "hi": 140}},
                        {"id": "B3/lanes", "parent": "B3", "label": "lanes", "frac": [0.038, 0.193, 0.923, 0.444]},
                    ],
                },
                {
                    "page": 2,
                    "figure": "TA2",
                    "title": "[후보] All rows",
                    "elements": [
                        {"id": "TA2", "frac": [0, 0, 1, 1]},
                        {
                            "id": "TA2/rows",
                            "parent": "TA2",
                            "label": "rows",
                            "frac": [0.023, 0.137, 0.954, 0.533],
                            "src": {"file": "src/B2_calendar.py", "lo": 80, "hi": 97},
                        },
                    ],
                },
            ],
        }
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, fmap)
        meta = self.call("GET", "/api/meta?doc=fig")[1]
        for n, chosen, kind in ((1, "B3/lanes", "region"), (2, "TA2/rows", "lines")):
            pg = meta["pages"][n - 1]
            pick = {"doc": "fig", "page": n, "x0": 0, "y0": 0, "x1": pg["pt_w"], "y1": pg["pt_h"], "frac": [0, 0, 1, 1]}
            code, d = self.call("POST", "/api/pick", {**pick, "pdf_build": helpers_figure.BUILD2})
            self.assertEqual((code, d["el"]["id"], d.get("kind") == "region"), (200, chosen, kind == "region"), d)
            self.assertFalse(any(lv["el"]["path"] == [lv["el"]["id"]] for lv in d.get("levels") or []), d)
        page = self.on("fig")
        for n, fig in ((1, "B3"), (2, "TA2")):
            made = self.press_page(page, n, "채택")
            pin = self.pins()[made]
            self.assertEqual(
                (pin["verdict"], pin["page"], pin["el"]["id"], pin["el"]["path"], pin["frac"], pin["pdf_build"]),
                ("채택", n, fig, [fig], [0, 0, 1, 1], helpers_figure.BUILD2),
                pin,
            )
            self.assertIn("판정 #%d 채택" % pin["id"], page.evaluate(LINE, n)["text"])


class ViewerRole(VerdictBase):
    """A viewer reads the line and makes no verdict."""

    WHO = CAROL_VIEWER

    def test_a_viewer_reads_the_line_without_buttons(self):
        """The line's words are there and no button is, on the line or in the composer."""
        member_add(ps.APP.C.state, CAROL_VIEWER["Tailscale-User-Login"], "viewer")
        page = self.on("fig")
        line = page.evaluate(LINE, 1)
        self.assertEqual(line["words"], [])
        self.assertIn("판정 없음", line["text"])
        self.assertEqual(page.locator("#c-verdict-row button").count(), 0)


class Touch(VerdictBase):
    """On touch screens the words answer 44px, and five words fit one line at 320px."""

    def test_five_words_fit_at_320_and_every_word_answers_44px(self):
        """320x720 with five words: one line, no word cut, nothing past the row; every button of the row and of a page line
        answers a 44px press (390x844)."""
        five = {**WORDS, "verdicts": WORDS["verdicts"] + [{"key": "수정"}, {"key": "이동"}]}
        self.word_files["ms"].write_text(json.dumps(five, ensure_ascii=False), encoding="utf-8")
        page = self.on("ms", viewport={"width": 320, "height": 720}, is_mobile=True, has_touch=True)
        page.evaluate("LAST_POINTER='touch'; pick({page:1,x0:10,y0:10,x1:200,y1:60})")
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        settle(page)
        page.locator("#c-verdict-row").scroll_into_view_if_needed()
        row = page.evaluate("""()=>{const r=document.querySelector('#c-verdict-row .vd-btns'), bs=[...r.querySelectorAll('button')], R=r.getBoundingClientRect();
          return {n:bs.length, lines:new Set(bs.map(b=>Math.round(b.getBoundingClientRect().top))).size,
            cut:bs.filter(b=>{const l=b.querySelector('.lbl'); return l.scrollWidth>l.clientWidth+0.5;}).length,
            past:bs.filter(b=>b.getBoundingClientRect().right>R.right+0.5).length};}""")
        self.assertEqual(row, {"n": 5, "lines": 1, "cut": 0, "past": 0})
        self.assertEqual(page.evaluate(MISSES_44, "#c-verdict-row button"), [])
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.locator('#doc .pv[data-page="1"]').scroll_into_view_if_needed()
        settle(page)
        self.assertEqual(page.evaluate(MISSES_44, '#doc .pv[data-page="1"] button'), [])

    def test_with_the_keyboard_up_the_row_under_the_note_stays_on_screen(self):
        """Every touch size, the note focused and the keyboard up (the layout 300px shorter): the location line, the note
        and the verdict row under it are whole on screen (the tablet sheet's lift reaches the row; the panel scrolls on as far
        as the note stays under the location line, which sticks at the top of the sheet or, on the mid bands, of the panel -
        at 841x673 it went 20px under the nav bar)."""
        shown = """sel => {const e = document.querySelector(sel), r = e.getBoundingClientRect(), x = r.left + r.width / 2; let n = 0;
          for (let y = Math.max(0, Math.ceil(r.top)); y < Math.min(innerHeight, r.bottom); y++) {const t = document.elementFromPoint(x, y); if (t && (t === e || e.contains(t))) n++;}
          return n === Math.ceil(r.bottom) - Math.ceil(r.top);}"""
        for w, h in ((320, 720), (390, 844), (344, 882), (768, 1024), (673, 841), (841, 673), (1024, 768)):
            with self.subTest(w=w, h=h):
                page = self.on("ms", viewport={"width": w, "height": h}, is_mobile=True, has_touch=True)
                page.evaluate("LAST_POINTER='touch'; pick({page:1,x0:10,y0:10,x1:200,y1:60})")
                page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
                settle(page)
                page.focus("#note")
                page.set_viewport_size({"width": w, "height": h - 300})
                settle(page)
                self.assertEqual(
                    [page.evaluate(shown, s) for s in ("#c-loc", "#note", "#c-verdict-row")], [True, True, True]
                )


class ReviewFixes(VerdictBase):
    """The 0.4.26 review's behaviour fixes (each a regression test)."""

    def test_a_retry_after_a_failed_verdict_save_keeps_the_verdict(self):
        """A verdict save lost on the network leaves [다시 저장]; pressed with the same selection it saves that verdict - it
        used to save a plain pin and lose the author's verdict."""
        page = self.on("ms")
        self.open_composer(page)
        page.fill("#note", "keep it")
        self.fail_pin = 1
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("document.querySelector('#btn-save').textContent.includes('다시 저장')")
        settle(page)
        self.assertEqual(self.pins(), {})
        page.locator("#btn-save").click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual((pin["verdict"], pin["note"]), ("채택", "keep it"))

    def test_a_retry_on_another_range_is_a_plain_save(self):
        """The retry's verdict is bound to the selection it was pressed on: after the range changed, [다시 저장] saves a
        plain pin of the new range."""
        page = self.on("ms")
        self.open_composer(page)
        self.fail_pin = 1
        page.locator('#c-verdict-row button[data-key="보류"]').click()
        page.wait_for_function("document.querySelector('#btn-save').textContent.includes('다시 저장')")
        settle(page)
        page.locator("#c-levels button:not(.on)").first.click()
        settle(page)
        page.locator("#btn-save").click()
        page.wait_for_function("OPEN_ALL.length===1")
        (pin,) = self.pins().values()
        self.assertNotIn("verdict", pin)

    def test_a_verdict_waiting_for_its_confirmation_is_still_the_newest(self):
        """The newest verdict awaiting review, confirmed with [확인]: during the undo window (and a list reload in it) the
        line still shows it, not the older open one."""
        page = self.on("rv")
        older = self.press_page(page, 1, "보류")
        newer = self.press_page(page, 1, "채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % newer, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        page.evaluate("()=>{selectSection('review'); setSide(true); drawPins();}")
        page.locator('#review-pins .pin[data-id="%d"] [data-act="confirm"]' % newer).click()
        settle(page)
        self.assertTrue(page.evaluate("id=>!REVIEW_ALL.some(p=>p.id===id)&&CONFIRMING.has(id)", newer))
        for _ in range(2):
            line = page.evaluate(LINE, 1)
            self.assertEqual(line["pin"], str(newer), line)
            self.assertNotEqual(line["pin"], str(older))
            self.reload(page)

    def test_the_verdict_buttons_come_back_when_a_save_ends_on_a_new_selection(self):
        """A verdict save in flight turns the row off; a selection picked meanwhile is drawn off too, and when the request
        ends its buttons are on again (only [핀 저장] used to come back)."""
        page = self.on("ms")
        self.open_composer(page)
        self.held = []
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("COMPOSE.saving")
        page.evaluate("pick({page:1,x0:10,y0:100,x1:200,y1:150})")
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking&&COMPOSE.saving")
        off = "()=>[...document.querySelectorAll('#c-verdict-row button')].map(b=>b.disabled)"
        self.assertEqual(page.evaluate(off), [True, True, True])
        self.release()
        page.wait_for_function("!COMPOSE.saving")
        settle(page)
        self.assertEqual(page.evaluate(off), [False, False, False])

    def test_a_keyboard_save_on_the_line_gives_the_focus_back(self):
        """Enter on a page line's word saves it, opening no popover; the focus goes to the line's way to the reason ('Enter 이유
        쓰기' - Enter on the now pressed word would take it back), and Enter there opens it - unless the person moved the
        focus meanwhile."""
        page = self.on("fig")
        btn = '#doc .pv[data-page="1"] button[data-key="채택"]'
        page.focus(btn)
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.press("Escape")
        settle(page)
        page.focus('#doc .pv[data-page="1"] button[data-key="보류"]')  # 채택 is pressed now: Enter there takes it back
        self.held = []
        page.keyboard.press("Enter")
        page.wait_for_function("SAVING_LINES.size===1")
        page.focus(".pin .b-view")
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===2")
        settle(page)
        self.assertFalse(page.evaluate("!!document.activeElement.closest('#doc .pv')"))  # not taken back to the line

    def test_a_card_of_another_document_names_its_own_word(self):
        """Under [모든 문서] a verdict card of the PDF shows the PDF's label for its word, not the document on screen's."""
        self.word_files["rv"].write_text(
            json.dumps({**WORDS, "page": True, "verdicts": [{"key": "채택", "label": "받음"}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        build = self.on("rv").evaluate("META.pages_build")
        code, made = self.call(
            "POST",
            "/api/pin",
            {
                "doc": "rv",
                "page": 1,
                "frac": [0, 0, 1, 1],
                "pdf_build": build,
                "note": "",
                "kind_req": "fix",
                "assignee": "agent",
                "verdict": "채택",
            },
        )
        self.assertEqual(code, 200, made)
        page = self.on("ms", n_open=1)
        page.evaluate("()=>{SHOW_ALL=true; drawPins();}")
        settle(page)
        self.assertEqual(page.locator('.pin[data-id="%d"] .tags .badge-verdict' % made["id"]).inner_text(), "판정 받음")

    def test_the_earlier_verdicts_link_is_underlined_only_on_hover(self):
        """'이전 판정 N건 · 새 판정으로 대체됨' has the viewer's link look - no underline at rest, a solid one on hover - in the
        light and the dark theme."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        link = "#doc .pv .pv-early"
        deco = "s=>getComputedStyle(document.querySelector(s)).textDecorationLine"
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                page.mouse.move(1, 1)
                settle(page)
                self.assertEqual(page.evaluate("document.documentElement.dataset.theme"), theme)
                self.assertEqual(page.evaluate(deco, link), "none")
                page.hover(link)
                self.assertEqual(page.evaluate(deco, link), "underline")

    def test_on_a_phone_each_line_decides_its_own_rows(self):
        """390x844: a line too narrow for a verdict's state beside its words is stacked whatever it shows - '판정 없음' too - so
        a press that brings a longer state never stacks it under the finger (RC review: a phone's line went 44 -> 131px and its
        words moved). A stacked line's words fill the row over its state. The decision stays per line (P2-7 of the 0.4.33
        review: one long line stacked every page's): the desktop keeps a long state on one row on its wide page."""
        rows = """()=>[...document.querySelectorAll('#doc .pv')].map(l=>{const t=l.querySelector('.pv-t').getBoundingClientRect(),
          b=l.querySelector('.vd-btns').getBoundingClientRect(),L=l.getBoundingClientRect();
          return {over: b.bottom<=t.top+1, start: Math.abs(b.left-L.left)<=1, stack: l.classList.contains('pv-stack'), h: L.height};})"""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        before = page.evaluate(rows)
        self.assertEqual([(r["over"], r["stack"]) for r in before], [(True, True)] * 2)
        self.press_page(page, 2, "보류")
        got = page.evaluate(rows)
        self.assertEqual(
            {k: got[1][k] for k in ("over", "start", "stack")}, {"over": True, "start": True, "stack": True}
        )
        self.assertFalse(page.evaluate("document.querySelector('#doc').classList.contains('pv-stack')"))
        page = self.on("fig", n_open=1)
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        page.evaluate("()=>{REASON_SESSION=null; drawPageVerdicts();}")  # no reason popover: the row alone
        settle(page)
        one = page.evaluate(rows)[0]
        self.assertEqual((one["over"], one["stack"]), (False, False))
        self.assertLessEqual(one["h"], 40)

    def test_two_verdicts_about_one_page_target_show_no_overlap_badge(self):
        """Two page verdicts on the figure's page 1 resolve to the same target: their cards carry no '#N와 같은 범위' (the
        page line orders them). An ordinary pin inside the figure keeps its overlap badge with a verdict pin."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        self.assertTrue(
            any(r["id"] == a for r in self.pins()[b].get("rel", []))
        )  # the server still reports the overlap
        badges = "id=>[...document.querySelectorAll('.pin[data-id=\"'+id+'\"] .tags .badge')].map(e=>e.textContent)"
        for pid in (a, b):
            self.assertFalse([t for t in page.evaluate(badges, pid) if "범위" in t or "겹침" in t], pid)
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:p[0]*META.pages[0].pt_w,y0:p[1]*META.pages[0].pt_h,"
            "x1:(p[0]+p[2])*META.pages[0].pt_w,y1:(p[1]+p[3])*META.pages[0].pt_h,frac:p});}",
            list(helpers_figure.CELL_DRAG),
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        page.locator("#btn-save").click()
        page.wait_for_function("OPEN_ALL.length===3")
        settle(page)
        (plain,) = set(self.pins()) - {a, b}
        self.assertTrue([t for t in page.evaluate(badges, plain) if "범위 안" in t], page.evaluate(badges, plain))

    def test_an_empty_memo_verdict_spends_no_line_on_it(self):
        """A verdict pin without a note has no note line ('(판정만)' is pins.md's, not the card's) - open, awaiting review and
        done; its '판정 채택' badge says it."""
        page = self.on("rv")
        a = self.press_page(page, 1, "채택")
        card = '.pin[data-id="%d"]' % a
        self.assertEqual(page.locator(card + " .note").count(), 0)
        self.assertNotIn("(판정만)", page.locator(card).inner_text())
        self.assertEqual(page.locator(card + " .tags .badge-verdict").inner_text(), "판정 채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % a, {"reply": "done"}, AGENT)[0], 200)
        page.evaluate("selectSection('review')")
        self.reload(page)
        self.assertEqual(page.locator("#review-pins " + card + " .note").count(), 0)
        self.assertNotIn("(판정만)", page.locator("#review-pins " + card).inner_text())
        self.assertEqual(self.call("POST", "/api/pins/%d/confirm" % a, {}, ALICE)[0], 200)
        page.evaluate("selectSection('done')")
        self.reload(page)
        self.assertNotIn("(판정만)", page.locator('.arc-row[data-id="%d"]' % a).inner_text())


class ConfirmationRoundFixes(VerdictBase):
    """The confirmation round's fixes on #267 (each a regression test)."""

    def fail_a_verdict_save(self, page, key="채택"):
        """Open the composer, lose word key's save on the network and wait for [다시 저장]."""
        self.open_composer(page)
        self.fail_pin = 1
        page.locator('#c-verdict-row button[data-key="%s"]' % key).click()
        page.wait_for_function("document.querySelector('#btn-save').textContent.includes('다시 저장')")
        settle(page)
        self.assertEqual(self.pins(), {})

    def retry(self, page):
        """Press [다시 저장] and return the one pin it saved."""
        page.locator("#btn-save").click()
        page.wait_for_function("OPEN_ALL.length===1||REVIEW_ALL.length===1")
        settle(page)
        (pin,) = self.pins().values()
        return pin

    def test_a_retry_after_the_kind_became_a_question_saves_the_question(self):
        """A verdict save fails, the author makes the selection a question and presses [다시 저장]: a question without a
        verdict (it was saved as verdict 채택, kind_req fix)."""
        page = self.on("ms")
        self.fail_a_verdict_save(page)
        page.locator('#c-kind button[data-kind="question"]').click()
        settle(page)
        pin = self.retry(page)
        self.assertEqual((pin.get("verdict"), pin["kind_req"]), (None, "question"))

    def test_a_retry_after_the_kind_went_to_question_and_back_is_a_plain_pin(self):
        """Changing the kind drops the pending verdict even when it comes back to 수정 요청: [다시 저장] saves a plain fix pin."""
        page = self.on("ms")
        self.fail_a_verdict_save(page)
        for kind in ("question", "fix"):
            page.locator('#c-kind button[data-kind="%s"]' % kind).click()
            settle(page)
        pin = self.retry(page)
        self.assertEqual((pin.get("verdict"), pin["kind_req"]), (None, "fix"))

    def test_a_retry_after_turning_on_the_suggested_edit_has_no_verdict(self):
        """A verdict save fails, the author turns [제안 수정] on and presses [다시 저장]: no verdict is saved."""
        page = self.on("ms")
        self.fail_a_verdict_save(page)
        page.locator("#c-sg-tg").click()
        settle(page)
        pin = self.retry(page)
        self.assertIsNone(pin.get("verdict"))

    def test_a_retry_after_the_range_went_away_and_back_is_a_plain_pin(self):
        """A verdict save fails; the author picks another rung and then the first one again, so the lines are the ones the
        failed save had: [다시 저장] saves a plain pin. Any change of range is a new intent, also one back to where it was."""
        page = self.on("ms")
        self.fail_a_verdict_save(page)
        first = page.evaluate("COMPOSE.current.scope")
        page.locator("#c-levels button:not(.on)").first.click()
        settle(page)
        page.locator('#c-levels [data-level="%s"]' % first).click()
        settle(page)
        self.assertEqual(page.evaluate("COMPOSE.current.scope"), first)
        pin = self.retry(page)
        self.assertEqual((pin.get("verdict"), pin["kind_req"]), (None, "fix"))

    def test_a_retry_after_the_selection_was_discarded_and_brought_back_is_a_plain_pin(self):
        """A verdict save fails; the author writes a note, discards the selection with [취소] and brings it back with the
        status line's [되돌리기] (the same selection object): [다시 저장] saves a plain pin with the note."""
        page = self.on("ms")
        self.fail_a_verdict_save(page)
        page.fill("#note", "남길 메모")
        page.locator("#btn-cancel").click()
        settle(page)
        page.locator("#status", has_text="선택 취소됨").locator("[data-act=notice-act]").click()
        page.wait_for_function("!!COMPOSE.current&&!document.querySelector('#composer').hidden")
        settle(page)
        pin = self.retry(page)
        self.assertEqual((pin.get("verdict"), pin["note"]), (None, "남길 메모"))

    def test_a_kind_change_while_the_failed_save_was_out_leaves_no_retry(self):
        """A verdict save is still out when the author makes the selection a question and then a fix request again; the
        save then fails: no retry is left for the verdict, the banner says the save failed as a pin's and the picked
        verdict was cleared, and [다시 저장] saves a plain pin."""
        page = self.on("ms")
        self.open_composer(page)
        self.held = []
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("COMPOSE.saving")
        for kind in ("question", "fix"):
            page.evaluate("k=>setKind(k)", kind)  # what the kind row's press does (the row is busy while a save is out)
        held, self.held = self.held, None
        for r in held:
            r.abort()
        page.wait_for_function("!COMPOSE.saving&&document.querySelector('#btn-save').textContent.includes('다시 저장')")
        settle(page)
        self.assertEqual((self.pins(), page.evaluate("COMPOSE.retryVerdict")), ({}, None))
        banner = page.evaluate("document.querySelector('#c-actions .nt-banner').innerText")
        self.assertNotIn("판정 저장 실패", banner)  # the failure says the verdict is no longer asked for
        self.assertIn("핀 저장 실패", banner)
        self.assertIn("선택했던 판정은 해제됐습니다", banner)
        pin = self.retry(page)
        self.assertEqual((pin.get("verdict"), pin["kind_req"]), (None, "fix"))

    def test_moving_the_focus_during_a_line_save_keeps_it_where_it_went(self):
        """Enter on page 1's word, then - while its save runs - the focus goes to page 2's button, or to the '#N' link: when
        the save ends the focus stays there and does not jump back to page 1's button."""
        page = self.on("fig")
        one = '#doc .pv[data-page="1"] button[data-key="채택"]'
        page.focus(one)
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        for n, target, word in (
            (2, '#doc .pv[data-page="2"] button[data-key="보류"]', "보류"),
            (3, '#doc .pv[data-page="1"] .pv-ref', "채택"),  # a word that is not current: the current one is taken back
        ):
            with self.subTest(target=target):
                one = '#doc .pv[data-page="1"] button[data-key="%s"]' % word
                page.focus(one)
                self.held = []
                page.keyboard.press("Enter")
                page.wait_for_function("SAVING_LINES.size===1")
                page.focus(target)
                self.release()
                page.wait_for_function("n=>SAVING_LINES.size===0&&OPEN_ALL.length===n", arg=n)
                settle(page)
                self.assertFalse(page.evaluate("s=>document.activeElement===document.querySelector(s)", one))
                if n == 2:
                    self.assertTrue(page.evaluate("s=>document.activeElement===document.querySelector(s)", target))

    def test_overlap_badges_stay_where_no_page_line_orders_the_verdicts(self):
        """Two page verdicts on the figure's page 1 keep their overlap where no page line shows them: with page false the
        cards show '같은 범위' again, and under [모든 문서] while another document is on screen their cards keep their whole
        rel (the card of another document never had the same-range badge, which reads the document on screen's pins - only
        the overlaps are checked there)."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        texts = "()=>[...document.querySelectorAll('.pin .tags .badge')].map(e=>e.textContent).filter(t=>t.includes('같은 범위'))"
        self.assertEqual(page.evaluate(texts), [])  # the line orders them
        kept = "ids=>ids.map(id=>{const p=OPEN_ALL.find(x=>x.id===id); return !!p.rel&&p.rel.length>0&&dropPageLineOverlaps(p).rel.length===p.rel.length;})"
        self.assertEqual(page.evaluate(kept, [a, b]), [False, False])
        page = self.on("ms", n_open=2)
        page.evaluate("()=>{SHOW_ALL=true; drawPins();}")
        settle(page)
        self.assertEqual(page.evaluate(kept, [a, b]), [True, True])
        self.word_files["fig"].write_text(json.dumps({**WORDS, "page": False}, ensure_ascii=False), encoding="utf-8")
        page = self.on("fig", n_open=2)
        self.assertEqual(page.locator("#doc .pv").count(), 0)
        self.assertTrue(page.evaluate(texts))


# Before a press (VerdictBase.press_page): keep the line and button pressed, and record every pointer, mouse and click event
# from now on at the window's capture phase - before any of the viewer's handlers, the document's capture-phase
# SWALLOW_CLICK (platform/tooltip.ts) among them - with its type, target, point and whether the browser made it; and whether a click
# then reached the pressed button itself.
PRESS_WATCH = """([line, btn]) => {const d = (e) => e ? e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().replace(/\\s+/g, '.') : '') + (e.dataset && e.dataset.key ? '[' + e.dataset.key + ']' : '') : null;
  const b = document.querySelector(btn);
  window.__press = {line: document.querySelector(line), btn: b, events: [], windowClicks: 0, buttonClicks: 0, d};
  if (b) b.addEventListener('click', () => {if (window.__press && window.__press.btn === b) window.__press.buttonClicks++;});
  if (!window.__pressWatch) {window.__pressWatch = true;
    for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
      window.addEventListener(t, (e) => {const w = window.__press; if (!w) return; w.events.push([t, w.d(e.target), Math.round(e.clientX), Math.round(e.clientY), e.isTrusted]);
        if (t === 'click' && w.btn && w.btn.contains(e.target)) w.windowClicks++;}, true);}}"""
# After a press that saved nothing: what happened to the click (PRESS_WATCH), where it went and what is there now.
PRESS_SEEN = """([line, btn, at]) => {const w = window.__press || {events: [], d: () => null}, b = document.querySelector(btn), r = b ? b.getBoundingClientRect() : null;
  const what = !w.windowClicks ? 'the click never reached the button (no click on it, even at the window)'
    : !w.buttonClicks ? 'the click reached the window on the button but was stopped before it (a capture-phase handler such as SWALLOW_CLICK)'
    : 'the click reached the button and the press saved nothing';
  return {what, events: w.events, clickAt: at, underThere: at ? w.d(document.elementFromPoint(at[0], at[1])) : null,
    buttonNow: r ? [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)] : null,
    sameButton: !!b && b === w.btn, sameLine: document.querySelector(line) === w.line, pressedConnected: !!w.btn && w.btn.isConnected,
    swallowArmed: typeof SWALLOW_CLICK !== 'undefined' && Date.now() < SWALLOW_CLICK,
    busy: SAVING_LINES.size, open: OPEN_ALL.length, doc: DOC, status: (document.querySelector('#status') || {}).innerText || ''};}"""


# A card's '이전 판정' marker on screen (a card has one in its tags and one in its folded preview; one shows): its text,
# the id its link goes to and its name, or None.
OLD = """id=>{const m=[...document.querySelectorAll('.pin[data-id="'+id+'"] .vd-old,.arc-row[data-id="'+id+'"] .vd-old')].find(e=>e.getClientRects().length);
  if(!m) return null;
  return {text: m.textContent, ref: Number(m.querySelector('.vd-old-ref').dataset.ref), label: m.getAttribute('aria-label')};}"""


def ro(n):
    """'로' or '으로' after number n read in Korean (verdict/flow-line.ts josaToward)."""
    return "으로" if str(n)[-1] in "036" else "로"


def replaced(n):
    """The marker's words for a verdict replaced by #n."""
    return "이전 판정 · #%d%s 대체됨" % (n, ro(n))


class SupersededMarker(VerdictBase):
    """A verdict pin that is not the current verdict of its target says so on its card: '이전 판정 · #N로 대체됨', #N a link to
    the current verdict's card. The order is the page line's (verdictOrder)."""

    def drop_with_the_card(self, page, pid):
        """Delete pin pid with its card's [삭제] and wait until it is gone."""
        page.locator('.pin[data-id="%d"] [data-act="drop"]' % pid).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)

    def test_the_marker_follows_new_deleted_and_undone_verdicts(self):
        """On the figure's page 1: one verdict has no marker; a newer one marks the older '이전 판정 · #N로 대체됨'; undoing the
        newer save takes the marker away; another newer one brings it back, pointing at it; deleting that one takes it away.
        The line and the marker name the same current verdict."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        self.assertIsNone(page.evaluate(OLD, a))
        b = self.press_page(page, 1, "채택")
        old = page.evaluate(OLD, a)
        self.assertEqual((old["text"], old["ref"]), (replaced(b), b))
        self.assertIn("#%d" % b, old["label"])
        self.assertIsNone(page.evaluate(OLD, b))
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))  # the line's current verdict is the marker's
        page.evaluate(
            "id=>verdictUndo(id)()", b
        )  # undo b's save - what its chip's (or the status line's) [되돌리기] runs
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=b)
        settle(page)
        self.assertIsNone(page.evaluate(OLD, a))
        c = self.press_page(page, 1, "채택")
        self.assertEqual(page.evaluate(OLD, a)["ref"], c)
        self.drop_with_the_card(page, c)
        self.assertIsNone(page.evaluate(OLD, a))

    def test_the_number_goes_to_the_current_verdicts_card(self):
        """The marker's '#N' opens and flashes the current verdict's card."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        page.locator('.pin[data-id="%d"] .vd-old-ref:visible' % a).click()
        page.wait_for_function(
            "id=>[...document.querySelectorAll('.pin.flash')].some(e=>e.dataset.id===String(id))", arg=b
        )

    def test_without_a_page_line_the_marker_still_shows(self):
        """page false on the figure: no line, and the older verdict's card still says it is superseded."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        self.word_files["fig"].write_text(json.dumps({**WORDS, "page": False}, ensure_ascii=False), encoding="utf-8")
        page = self.on("fig", n_open=2)
        self.assertEqual(page.locator("#doc .pv").count(), 0)
        self.assertEqual(page.evaluate(OLD, a)["ref"], b)

    def test_another_documents_cards_carry_it_under_all_documents(self):
        """Under [모든 문서], with the LaTeX manuscript on screen, the figure's older verdict card is marked."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        page = self.on("ms", n_open=2)
        page.evaluate("()=>{SHOW_ALL=true; drawPins();}")
        settle(page)
        self.assertEqual(page.evaluate(OLD, a)["ref"], b)

    def test_a_folded_card_on_a_phone_shows_it(self):
        """On a phone the cards are folded and only their preview line shows: the older verdict's preview is its badge and
        the marker, one marker on screen, its '#N' a link to the current card that answers 44px (the preview does not clip
        it)."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        page = self.on("fig", n_open=2, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("()=>{setSide(true); drawPins();}")
        settle(page)
        got = page.evaluate(
            """id=>{const c=document.querySelector('.pin[data-id="'+id+'"]'), s=c.querySelector('.sum');
              const m=[...c.querySelectorAll('.vd-old')].filter(e=>e.getClientRects().length);
              return {folded: !c.classList.contains('open'), shown: m.length, inSum: m.length===1&&s.contains(m[0]),
                badge: !!s.querySelector('.badge-verdict'), ref: m.length?Number(m[0].querySelector('.vd-old-ref').dataset.ref):null,
                noteCue: !!s.querySelector('.sum-has')};}""",
            a,
        )
        self.assertEqual(got, {"folded": True, "shown": 1, "inSum": True, "badge": True, "ref": b, "noteCue": False})
        page.evaluate("id=>document.querySelector('.pin[data-id=\"'+id+'\"]').scrollIntoView({block:'center'})", a)
        self.assertEqual(page.evaluate(MISSES_44, '.pin[data-id="%d"] .sum .vd-old-ref' % a), [])
        page.locator('.pin[data-id="%d"] .sum .vd-old-ref' % a).click()
        page.wait_for_function(
            "id=>[...document.querySelectorAll('.pin.flash')].some(e=>e.dataset.id===String(id))", arg=b
        )

    def test_a_folded_older_verdict_with_a_note_previews_its_badges(self):
        """A superseded verdict with a note: folded, its preview is (after its time) its badge, the marker and the words '메모 있음' (the note
        shows when opened); without a note there are no such words; the current verdict's preview leads with its badge and
        then its note (P2-9 of the 0.4.33 review: a note took the whole preview and hid which verdict it was)."""
        page = self.on("ms")
        made = []
        for key, note in (("보류", "옛 판단"), ("채택", "새 판단")):
            self.open_composer(page)
            page.fill("#note", note)
            page.locator('#c-verdict-row button[data-key="%s"]' % key).click()
            page.wait_for_function("n=>OPEN_ALL.length===n", arg=len(made) + 1)
            settle(page)
            (new,) = set(self.pins()) - set(made)
            made.append(new)
        a, b = made
        page = self.on("ms", n_open=2, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("()=>{setSide(true); drawPins();}")
        settle(page)
        sums = page.evaluate(
            """ids=>ids.map(id=>{const s=document.querySelector('.pin[data-id="'+id+'"] .sum'),t=s.querySelector('.sum-t');
              return {text: s.textContent.slice(t?t.textContent.length:0), marker: !!s.querySelector('.vd-old'), shown: s.getClientRects().length>0,
                time: !!t&&s.firstElementChild===t};})""",
            [a, b],
        )
        self.assertEqual([s.pop("time") for s in sums], [True, True])  # first, when it was written (§뜻과 모양)
        self.assertEqual(sums[0], {"text": "판정 보류" + replaced(b) + "메모 있음", "marker": True, "shown": True})
        self.assertEqual(sums[1], {"text": "판정 채택새 판단", "marker": False, "shown": True})

    def test_a_done_row_with_the_marker_keeps_its_facts_on_two_lines(self):
        """A superseded verdict's done row at 320, 344 and 390 px (touch), in the ~300 px panel at 841 x 673 and at 1400 px:
        the first line is the number, its verdict badge and the marker (one block, the marker under the badge where the
        line is short) with [답글] at the row's end beside the number - never on a line of its own; the second line is
        '2쪽 영역' (as every card names a page) and the time, on one line; the panel does not scroll sideways."""
        page = self.on("rv")
        a = self.press_page(page, 2, "보류")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % a, {"reply": "보류 절로 옮겼습니다"}, ALICE)[0], 200)
        self.reload(page)
        b = self.press_page(page, 2, "채택")
        touch = {"is_mobile": True, "has_touch": True}
        for w, h, more in ((320, 720, touch), (344, 882, touch), (390, 844, touch), (841, 673, touch), (1400, 850, {})):
            with self.subTest(width=w):
                page = self.on("rv", n_open=1, viewport={"width": w, "height": h}, **more)
                page.evaluate("()=>{selectSection('done'); setSide(true); drawPins();}")
                if page.is_visible("#sheet-tabs"):
                    page.click("#sheet-tabs [data-sec=done]")
                settle(page)
                self.assertEqual(page.evaluate(OLD, a)["ref"], b)
                got = page.evaluate(
                    r"""id=>{const r=document.querySelector('.arc-row[data-id="'+id+'"]'), R=r.getBoundingClientRect(), p=document.querySelector('#right');
                      const box=s=>r.querySelector(s).getBoundingClientRect(), mid=x=>x.top+x.height/2, n=box('.n'), k=box('.b-reply'), m=box('.vd-old'), v=box('.badge-verdict');
                      const l1=r.querySelector('.arc-l1'), l2=r.querySelector('.arc-l1b'), two=l2?[...l2.children].map(e=>mid(e.getBoundingClientRect())):[];
                      return {head: [...r.querySelectorAll('.arc-l1 .arc-head>*')].map(e=>e.classList.contains('n')?'n':e.classList.contains('badge-verdict')?'verdict':e.classList.contains('vd-old')?'marker':e.tagName.toLowerCase()),
                        replyBesideNumber: k.top<=mid(n)&&mid(n)<=k.bottom, markerLeftOfReply: m.right<=k.left+0.5, badgeLeftOfReply: v.right<=k.left+0.5,
                        atEnd: Math.abs(k.right-R.right)<=1, second: l2?l2.textContent.replace(/\s+/g,' ').trim():null,
                        secondOneLine: two.length>0&&Math.max(...two)-Math.min(...two)<=2, below: !!l2&&l2.getBoundingClientRect().top>=l1.getBoundingClientRect().bottom-0.5,
                        sideways: p.scrollWidth-p.clientWidth};}""",
                    a,
                )
                self.assertEqual(got["head"], ["svg", "n", "verdict", "marker"])
                self.assertTrue(got["second"].startswith("2쪽 영역"), got["second"])
                flags = (
                    "replyBesideNumber",
                    "markerLeftOfReply",
                    "badgeLeftOfReply",
                    "atEnd",
                    "secondOneLine",
                    "below",
                )
                self.assertEqual(
                    {k: got[k] for k in flags + ("sideways",)}, {**{k: True for k in flags}, "sideways": 0}, got
                )

    def test_a_closed_latex_verdict_on_lines_that_now_hold_other_text_is_its_own_target(self):
        """A LaTeX verdict is closed (awaiting review: the server no longer re-matches its lines), then two lines are added
        above it, so its line numbers now hold other text, and a new verdict is saved on those numbers: the two are not
        about the same lines - no marker on the old one, and the new one is current for nothing else."""
        self.PICK = {"lo": 10, "hi": 12, "raw_lo": 10, "raw_hi": 12, "levels": [], "default_level": "raw"}
        page = self.on("ms")
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="보류"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        (a,) = self.pins()
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % a, {"reply": "done"}, AGENT)[0], 200)
        self.main.write_text("% added\n% added\n" + self.main.read_text(encoding="utf-8"), encoding="utf-8")
        self.reload(page)
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        (b,) = set(self.pins()) - {a}
        old, new = self.pins()[a], self.pins()[b]
        self.assertEqual((old["lo"], old["hi"]), (new["lo"], new["hi"]))  # the same numbers...
        self.assertNotEqual(old["anchor"], new["anchor"])  # ...on other text
        page.evaluate("selectSection('review')")
        self.reload(page)
        self.assertIsNone(page.evaluate(OLD, a))
        self.assertEqual(
            page.evaluate("ids=>ids.map(id=>verdictSuperseder({id,verdict:'x',doc:DOC||DEFAULT_DOC}))", [a, b]),
            [None, None],
        )

    def test_undoing_a_confirm_of_a_pin_deleted_elsewhere_does_not_bring_it_back(self):
        """[확인] on the newest verdict awaiting review, another window deletes that pin, the list is read again, and the
        confirm's [되돌리기] is pressed: the deleted pin does not come back into the order - the line and the older card
        keep the older verdict - and the status line says it was deleted elsewhere."""
        page = self.on("rv")
        older = self.press_page(page, 1, "보류")
        newer = self.press_page(page, 1, "채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % newer, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        page.evaluate("()=>{selectSection('review'); setSide(true); drawPins();}")
        page.locator('#review-pins .pin[data-id="%d"] [data-act="confirm"]' % newer).click()
        settle(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % newer, {}, ALICE)[0], 200)
        self.reload(page)
        page.evaluate(
            "id=>{const n=[...document.querySelectorAll('.nt-row,.nt-chip,.nt-banner,#status')].find(e=>e.textContent.includes('핀 #'+id+' 확인'));"
            " n.querySelector('[data-act=notice-act]').click();}",
            newer,
        )
        settle(page)
        got = page.evaluate(
            "id=>({review: REVIEW_ALL.some(p=>p.id===id), confirming: CONFIRMING.has(id), order: [...verdictOrder(DOC).cur.keys()].includes(id)})",
            newer,
        )
        self.assertEqual(got, {"review": False, "confirming": False, "order": False})
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(older))
        page.click("#sheet-tabs [data-sec=open]")
        self.assertIsNone(page.evaluate(OLD, older))
        self.assertIn(
            "핀 #%d 은 그사이 다른 곳에서 지워졌습니다" % newer,
            page.evaluate("document.querySelector('#status').innerText"),
        )
        self.assertNotIn(newer, self.pins())

    def test_undoing_a_confirm_still_brings_the_pin_back_as_the_list_has_it(self):
        """The same undo when nothing happened elsewhere: the pin goes back to the review list and is the line's verdict."""
        page = self.on("rv")
        self.press_page(page, 1, "보류")
        newer = self.press_page(page, 1, "채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % newer, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        page.evaluate("()=>{selectSection('review'); setSide(true); drawPins();}")
        page.locator('#review-pins .pin[data-id="%d"] [data-act="confirm"]' % newer).click()
        settle(page)
        self.reload(page)
        page.evaluate(
            "id=>{const n=[...document.querySelectorAll('.nt-row,.nt-chip,.nt-banner,#status')].find(e=>e.textContent.includes('핀 #'+id+' 확인'));"
            " n.querySelector('[data-act=notice-act]').click();}",
            newer,
        )
        settle(page)
        self.assertTrue(page.evaluate("id=>REVIEW_ALL.some(p=>p.id===id)&&!CONFIRMING.has(id)", newer))
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(newer))

    def test_the_first_press_after_opening_a_document_saves(self):
        """Opening the figure document or the PDF and pressing a page line's word at once - the first press, no retry - at
        1440 x 900 with a mouse and at 390 x 844 on touch: the verdict is saved."""
        for doc in ("fig", "rv"):
            for size, more, word in (
                ((1440, 900), {}, "보류"),
                (
                    (390, 844),
                    {"is_mobile": True, "has_touch": True},
                    "채택",
                ),  # 보류 is current now: it would be taken back
            ):
                with self.subTest(doc=doc, size=size):
                    n = len(self.pins())
                    page = self.on(doc, n_open=n, viewport={"width": size[0], "height": size[1]}, **more)
                    self.press_page(page, 1, word)

    def test_a_confirmed_verdict_deleted_elsewhere_in_its_undo_window_leaves_the_order(self):
        """The newest verdict awaiting review is confirmed with [확인]; during the undo window another window deletes it and
        the list is read again: the page line and the older verdict's card go back to the older verdict - nothing names the
        deleted pin."""
        page = self.on("rv")
        older = self.press_page(page, 1, "보류")
        newer = self.press_page(page, 1, "채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % newer, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        page.evaluate("()=>{selectSection('open'); setSide(true); drawPins();}")
        self.assertEqual(page.evaluate(OLD, older)["ref"], newer)
        page.click("#sheet-tabs [data-sec=review]")
        page.locator('#review-pins .pin[data-id="%d"] [data-act="confirm"]' % newer).click()
        settle(page)
        self.assertTrue(page.evaluate("id=>CONFIRMING.has(id)", newer))
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % newer, {}, ALICE)[0], 200)
        self.reload(page)
        self.assertTrue(page.evaluate("id=>CONFIRMING.has(id)", newer))  # still in its undo window
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(older))
        page.click("#sheet-tabs [data-sec=open]")
        self.assertIsNone(page.evaluate(OLD, older))

    def test_latex_verdicts_on_the_same_lines_and_the_review_and_done_rows(self):
        """Two composer verdicts on the same lines of the LaTeX manuscript: the older is marked, in its open card, then as
        a review card and a done row; a verdict on other lines has no target in common and no marker."""
        page = self.on("ms")
        made = []
        for key in ("보류", "채택"):
            self.open_composer(page)
            page.locator('#c-verdict-row button[data-key="%s"]' % key).click()
            page.wait_for_function("n=>OPEN_ALL.length===n", arg=len(made) + 1)
            settle(page)
            (new,) = set(self.pins()) - set(made)
            made.append(new)
        a, b = made
        self.assertEqual(page.evaluate(OLD, a)["ref"], b)
        self.assertIsNone(page.evaluate(OLD, b))
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % a, {"reply": "done"}, AGENT)[0], 200)
        page.evaluate("selectSection('review')")
        self.reload(page)
        self.assertEqual(page.evaluate(OLD, a)["ref"], b)  # the review card
        self.assertEqual(self.call("POST", "/api/pins/%d/confirm" % a, {}, ALICE)[0], 200)
        page.evaluate("selectSection('done')")
        self.reload(page)
        self.assertEqual(page.evaluate(OLD, a)["ref"], b)  # the done row
        self.PICK = {"lo": 20, "hi": 21, "raw_lo": 20, "raw_hi": 21, "levels": [], "default_level": "raw"}
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===2")
        settle(page)
        (c,) = set(self.pins()) - {a, b}
        self.assertIsNone(page.evaluate(OLD, c))
        self.assertIsNone(page.evaluate(OLD, b))


class PressAcrossARedraw(VerdictBase):
    """The pin list redraws on every poll; a page line whose words did not change keeps its buttons."""

    def test_a_press_held_while_the_list_redraws_still_saves(self):
        """The mouse goes down on a page-line word, the marks and lines redraw (a poll's answer), the mouse comes up: the
        press saves a verdict. Buttons rewritten between down and up would send the click to the line and lose it."""
        page = self.on("fig")
        box = page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.evaluate("marks()")
        page.mouse.up()
        page.wait_for_function("OPEN_ALL.length===1", timeout=5000)
        settle(page)
        self.assertEqual([p.get("verdict") for p in self.pins().values()], ["보류"])


# What a verdict pin's body is when another person saves it again (the server sets the rest).
PIN_FIELDS = (
    "file",
    "name",
    "page",
    "lo",
    "hi",
    "raw_lo",
    "raw_hi",
    "via",
    "score",
    "frac",
    "quote",
    "pdf_build",
    "scope",
    "kind",
    "el",
    "doc",
    "kind_req",
    "assignee",
    "verdict",
    "note",
)


class FunctionalUiFixes(VerdictBase):
    """The independent functional UI test's findings on 4945e1b (each a regression test)."""

    def bob_again(self, pid, key):
        """Bob saves a verdict word key about the same target as pin pid, through the API; its id."""
        body = {k: v for k, v in self.pins()[pid].items() if k in PIN_FIELDS}
        code, data = self.call("POST", "/api/pin", {**body, "verdict": key}, BOB)
        self.assertEqual(code, 200, data)
        return data["id"]

    def test_a_zoomed_page_line_stays_in_view_with_a_mouse(self):
        """1440 x 900 with a mouse, the PDF zoomed with Ctrl+= five times: scrolled sideways to 30% and to the end, page 1's
        line - its words and its buttons - stays whole inside the PDF area (the pages' column is as wide as the page)."""
        for doc in ("rv", "fig"):
            with self.subTest(doc=doc):
                page = self.on(doc, viewport={"width": 1440, "height": 900})
                self.press_page(page, 1, "보류")
                page.locator("#left").hover()
                for _ in range(5):
                    page.keyboard.press("Control+Equal")
                settle(page)
                self.assertGreater(page.evaluate("PAGE_SCALE/fitScale()"), 2)
                page.evaluate(
                    """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'), L=document.querySelector('#left');
                      L.scrollTop+=l.getBoundingClientRect().top-L.getBoundingClientRect().top-300;}"""
                )
                for frac in (0.3, 1.0):
                    page.evaluate(
                        "f=>{const L=document.querySelector('#left'); L.scrollLeft=(L.scrollWidth-L.clientWidth)*f;}",
                        frac,
                    )
                    settle(page)
                    got = page.evaluate(
                        """()=>{const L=document.querySelector('#left'), r=L.getBoundingClientRect(), l=document.querySelector('#doc .pv[data-page="1"]');
                          const inside=e=>{const b=e.getBoundingClientRect(); return b.width>0&&b.left>=r.left-0.5&&b.right<=r.left+L.clientWidth+0.5;};
                          return {scrolled: L.scrollLeft>0, words: inside(l.querySelector('.pv-t')), buttons: [...l.querySelectorAll('button.vd-b')].every(inside)};}"""
                    )
                    self.assertEqual(got, {"scrolled": True, "words": True, "buttons": True}, (doc, frac))

    def test_a_press_held_while_a_newer_verdict_arrives_still_saves(self):
        """Alice's mouse goes down on page 1's 보류 while Bob saves a newer verdict there and her list is read again (the
        line's words change: a new number, Bob's name); the mouse comes up: her verdict is saved."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        box = page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        b = self.bob_again(a, "채택")
        page.evaluate("loadPins()")
        page.wait_for_function(
            "id=>(document.querySelector('#doc .pv[data-page=\"1\"]')||{}).dataset.pin===String(id)", arg=b
        )
        page.mouse.up()
        page.wait_for_function("OPEN_ALL.length===3", timeout=8000)
        settle(page)
        (mine,) = set(self.pins()) - {a, b}
        self.assertEqual(self.pins()[mine]["verdict"], "보류")

    def test_a_press_across_the_minute_tick_still_saves(self):
        """The mouse goes down on a word of a line that shows Bob's verdict and its relative time; the time is drawn again
        (the minute tick and a redraw with a new time); the mouse comes up: the press saves."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        b = self.bob_again(a, "보류")
        self.reload(page)
        box = page.locator('#doc .pv[data-page="1"] button[data-key="채택"]').bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.evaluate(
            "id=>{const p=OPEN_ALL.find(x=>x.id===id); OPEN_ALL=OPEN_ALL.map(x=>x===p?{...p,at:'2026-01-01 00:00:00'}:x); tickRel(); marks();}",
            b,
        )
        page.mouse.up()
        page.wait_for_function("OPEN_ALL.length===3", timeout=8000)

    def test_the_line_number_link_answers_44px_and_is_named_like_the_cards(self):
        """On touch (390 x 844, 841 x 673; Korean and English) page 1's '#N' link answers 44 x 44 px - also on a long line
        whose buttons stand on a row of their own under it (390) - and so do the buttons; its name is the card marker's
        link's: '지금 판정 #N 카드로 갑니다'."""
        page = self.on("fig")
        first = self.press_page(page, 1, "채택")
        a = self.bob_again(first, "보류")  # Bob's newer verdict, claimed by an agent: a long line with an earlier link
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % a, {}, AGENT)[0], 200)
        for (w, h), lang in (((390, 844), "ko"), ((841, 673), "ko"), ((390, 844), "en")):
            with self.subTest(size=(w, h), lang=lang):
                page = self.on(
                    "fig", n_open=2, lang=lang, viewport={"width": w, "height": h}, is_mobile=True, has_touch=True
                )
                ref = '#doc .pv[data-page="1"] .pv-ref'
                page.evaluate("s=>document.querySelector(s).scrollIntoView({block:'center'})", ref)
                settle(page)
                if w == 390:
                    self.assertTrue(
                        page.evaluate(
                            "document.querySelector('#doc .pv[data-page=\"1\"]').classList.contains('pv-stack')"
                        )
                    )
                self.assertEqual(page.evaluate(MISSES_44, ref), [])
                self.assertEqual(page.evaluate(MISSES_44, '#doc .pv[data-page="1"] button.vd-b'), [])
                name = page.evaluate("s=>document.querySelector(s).getAttribute('aria-label')", ref)
                self.assertEqual(
                    name,
                    "지금 판정 #%d 카드로 갑니다" % a if lang == "ko" else "Goes to the current verdict #%d's card" % a,
                )

    def test_tab_during_a_line_save_keeps_the_focus_and_a_renumbered_link_keeps_it(self):
        """A page with a verdict: Enter on 채택, and while its save runs the focus is still on that button (its presses are
        taken - the last one is applied after the save - so it is neither disabled nor waiting); Tab moves it to the next
        word. Then Enter on 보류 and, during the save, the focus goes to the '#N' link: the save renumbers the link, and the
        focus stays on it."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        one = '#doc .pv[data-page="1"] button[data-key="채택"]'
        page.focus(one)
        self.held = []
        page.keyboard.press("Enter")
        page.wait_for_function("SAVING_LINES.size===1")
        self.assertTrue(page.evaluate("s=>document.activeElement===document.querySelector(s)", one))
        self.assertIsNone(page.evaluate("s=>document.querySelector(s).getAttribute('aria-disabled')", one))
        page.keyboard.press("Tab")
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===2")
        settle(page)
        self.assertEqual(
            page.evaluate("[document.activeElement.dataset.act, document.activeElement.dataset.key]"),
            ["pv-save", "보류"],
        )
        page.focus('#doc .pv[data-page="1"] button[data-key="보류"]')  # 채택 is pressed now: Enter there takes it back
        self.held = []
        page.keyboard.press("Enter")
        page.wait_for_function("SAVING_LINES.size===1")
        page.focus('#doc .pv[data-page="1"] .pv-ref')
        before = page.evaluate("document.activeElement.dataset.ref")
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===3")
        settle(page)
        got = page.evaluate("[document.activeElement.classList.contains('pv-ref'), document.activeElement.dataset.ref]")
        self.assertTrue(got[0], got)
        self.assertNotEqual(got[1], before)

    def test_the_retry_banner_says_when_the_verdict_was_dropped(self):
        """A verdict save fails, then the kind goes to 질문 and back, or [제안 수정] is turned on and off: the banner no longer
        says '판정 저장 실패' - it says the save failed as a pin's and that the verdict was dropped - and [다시 저장] saves a plain
        pin."""
        for how in ("kind", "switch"):
            with self.subTest(how=how):
                page = self.on("ms")
                self.open_composer(page)
                self.fail_pin = 1
                page.locator('#c-verdict-row button[data-key="채택"]').click()
                page.wait_for_function("document.querySelector('#btn-save').textContent.includes('다시 저장')")
                settle(page)
                self.assertIn(
                    "판정 저장 실패", page.evaluate("document.querySelector('#c-actions .nt-banner').innerText")
                )
                if how == "kind":
                    for kind in ("question", "fix"):
                        page.locator('#c-kind button[data-kind="%s"]' % kind).click()
                        settle(page)
                else:
                    for _ in range(2):
                        page.locator("#c-sg-tg").click()
                        settle(page)
                text = page.evaluate("document.querySelector('#c-actions .nt-banner').innerText")
                self.assertNotIn("판정 저장 실패", text)
                self.assertIn("핀 저장 실패", text)
                self.assertIn("선택했던 판정은 해제됐습니다 — 판정으로 저장하려면 판정 버튼을 다시 누릅니다", text)
                page.locator("#btn-save").click()
                page.wait_for_function("OPEN_ALL.length>=1")
                settle(page)
                self.assertTrue(all(p.get("verdict") is None for p in self.pins().values()))
                for pid in list(self.pins()):
                    self.call("POST", "/api/pins/%d/drop" % pid, {}, ALICE)

    def test_a_second_pick_turns_the_buttons_off_with_the_reason(self):
        """A selection is open and a second drag starts: while its place is being found the verdict buttons are disabled
        (not only greyed) and the line under them says '위치를 찾는 중입니다'; Enter on one saves nothing."""
        page = self.on("ms")
        self.open_composer(page)
        self.held_pick = []
        page.evaluate(
            "()=>{LAST_POINTER='mouse'; pick({page:1,x0:10,y0:80,x1:200,y1:120});}"
        )  # not awaited: its answer is held
        page.wait_for_function("COMPOSE.picking")
        got = page.evaluate(
            "()=>({off:[...document.querySelectorAll('#c-verdict-row button')].map(b=>b.disabled),why:(document.querySelector('#c-verdict-row .vd-why')||{}).textContent||''})"
        )
        self.assertEqual(got, {"off": [True] * 3, "why": "위치를 찾는 중입니다"})
        page.locator('#c-verdict-row button[data-key="채택"]').focus()
        page.keyboard.press("Enter")
        held, self.held_pick = self.held_pick, None
        for r in held:
            self.route(r)
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        settle(page)
        self.assertEqual(self.pins(), {})
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#c-verdict-row button')].map(b=>b.disabled)"), [False] * 3
        )

    def test_the_line_draws_no_page_mark_for_any_verdict_it_accounts_for(self):
        """On the PDF, two verdicts on page 1: neither draws a page-size mark - the line accounts for the earlier one too -
        and an ordinary pin's mark is drawn as before."""
        page = self.on("rv")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        settle(page)
        self.assertEqual([page.locator('.mark[data-pin="%d"]' % i).count() for i in (a, b)], [0, 0])
        self.assertEqual(page.evaluate("ids=>ids.map(id=>isShownOnLine({id}))", [a, b]), [True, True])

    def test_a_narrow_english_panel_wraps_the_armed_words_without_cutting_them(self):
        """English, five words, the panel at its least width: with 삭제 armed ('Confirm 삭제') no word is cut short - the group
        wraps - and the panel does not scroll sideways."""
        five = [{"key": "채택"}, {"key": "보류"}, {"key": "삭제", "confirm": True}, {"key": "수정"}, {"key": "이동"}]
        self.word_files["ms"].write_text(
            json.dumps({**WORDS, "verdicts": five, "page": False}, ensure_ascii=False), encoding="utf-8"
        )
        page = self.on("ms", lang="en", viewport={"width": 1440, "height": 900})
        page.evaluate("setSideWidth(0)")
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="삭제"]').click()
        settle(page)
        got = page.evaluate(
            """()=>{const bs=[...document.querySelectorAll('#c-verdict-row button')], p=document.querySelector('#right');
              return {cut: bs.filter(b=>{const l=b.querySelector('.lbl'); return l.scrollWidth>l.clientWidth+0.5||b.scrollWidth>b.clientWidth+0.5;}).map(b=>b.dataset.key),
                armed: document.querySelector('#c-verdict-row button.armed').textContent, sideways: p.scrollWidth-p.clientWidth,
                panel: Math.round(p.getBoundingClientRect().width)};}"""
        )
        self.assertLessEqual(got["panel"], 300, got)
        self.assertEqual((got["cut"], got["sideways"]), ([], 0), got)
        self.assertIn("삭제", got["armed"])

    def test_the_armed_word_lets_go_when_the_time_runs_out_and_says_so(self):
        """삭제 armed on a page line: when its time runs out it reads 삭제 again and a screen reader hears it was let go."""
        page = self.on("fig")
        btn = '#doc .pv[data-page="1"] button[data-key="삭제"]'
        page.locator(btn).click()
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제 확정")
        page.evaluate(
            "clearTimeout(ARMED_VERDICT.timer); disarmVerdict(true,true)"
        )  # what the timer's end runs (armVerdict)
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제")
        self.assertEqual(page.evaluate("document.querySelector('#sr-news').textContent"), "삭제 확정을 풀었습니다")
        self.assertIn(sq("disarmVerdict(true,true)"), sq(page.evaluate("String(armVerdict)")))

    def test_a_new_build_lets_an_armed_word_go(self):
        """삭제 armed on a page line, then the PDF is drawn again from a new build: the press is let go - one more press arms
        it again and saves nothing."""
        page = self.on("fig")
        btn = '#doc .pv[data-page="1"] button[data-key="삭제"]'
        page.locator(btn).click()
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제 확정")
        page.evaluate("META.pages_build=META.pages_build+'-next'; drawPageVerdicts()")
        settle(page)
        self.assertEqual(page.locator(btn).inner_text(), "삭제")
        page.locator(btn).click()
        settle(page)
        self.assertEqual((page.locator(btn).inner_text(), self.pins()), ("삭제 확정", {}))

    def test_the_save_chip_shows_the_word(self):
        """A page line's save and the composer's verdict save: the chip reads '#N 저장됨 · <낱말>'."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        self.assertIn(  # its text - shown where the room holds it (placeLineChips), else folded to [되돌리기]
            "#%d 저장됨 · 보류" % a,
            page.evaluate("document.querySelector('#doc .pv[data-page=\"1\"] .nt-chip').textContent"),
        )
        page = self.on("ms")
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (b,) = set(self.pins()) - {a}
        self.assertIn("#%d 저장됨 · 채택" % b, page.evaluate("document.body.innerText"))


SIZES = (
    ((1440, 900), {}),
    ((390, 844), {"is_mobile": True, "has_touch": True}),
    ((320, 720), {"is_mobile": True, "has_touch": True}),
    ((768, 1024), {"is_mobile": True, "has_touch": True}),
    ((1024, 768), {"is_mobile": True, "has_touch": True}),
    ((344, 882), {"is_mobile": True, "has_touch": True}),
    ((673, 841), {"is_mobile": True, "has_touch": True}),
    ((841, 673), {"is_mobile": True, "has_touch": True}),
)

# The save chip's [되돌리기] on screen: whether a press at its middle lands on it, and the chip's words and box.
CHIP_UNDO = """id=>{const c=document.querySelector('.mark[data-pin="'+id+'"] .nt-chip'); if(!c) return null;
  const b=c.querySelector('[data-act=notice-act]'), r=b.getBoundingClientRect(), x=r.left+r.width/2, y=r.top+r.height/2, h=document.elementFromPoint(x,y);
  const t=c.querySelector('.nt-t');
  return {pressable: !!h&&b.contains(h), under: h?h.className||h.tagName:null, cut: t.scrollWidth>t.clientWidth+0.5, undoWhole: b.scrollWidth<=b.clientWidth+0.5};}"""


class RetestFixes(VerdictBase):
    """The functional re-test's findings on 5bc3c6b (each a regression test)."""

    def test_the_save_chips_undo_can_be_pressed_at_every_size(self):
        """A composer verdict save on a selection in the lower right of the page: at all eight sizes the chip's [되돌리기],
        scrolled to the middle of the screen, is where a press lands on it - on the unfolded foldable (841 x 673) the longer
        verdict chip ran under the panel laid over the PDF area, also when it was drawn below the fold and scrolled up
        beside the panel, and then under the touch area the panel's handle reaches into the PDF area with at its middle -
        and the action is never cut (the words may be)."""
        self.PICK = {"frac": [0.55, 0.8, 0.4, 0.05]}  # low on the page: below the fold when the chip is drawn
        for (w, h), more in SIZES:
            with self.subTest(size=(w, h)):
                page = self.on("ms", n_open=len(self.pins()), viewport={"width": w, "height": h}, **more)
                self.open_composer(page)
                before = set(self.pins())
                page.locator('#c-verdict-row button[data-key="채택"]').click()
                page.wait_for_function("n=>OPEN_ALL.length===n", arg=len(before) + 1)
                settle(page)
                (pid,) = set(self.pins()) - before
                # drawn again while the mark is below the fold (a list read redraws the chips), then scrolled up to
                page.evaluate("()=>{document.querySelector('#left').scrollTop=0; drawChips();}")
                page.evaluate(
                    "id=>{const c=document.querySelector('.mark[data-pin=\"'+id+'\"] .nt-chip'); if(c)c.scrollIntoView({block:'center',inline:'nearest'});}",
                    pid,
                )  # the chip at the middle of the screen: where the panel's handle answers presses on touch
                settle(page)
                got = page.evaluate(CHIP_UNDO, pid)
                self.assertIsNotNone(got, "no chip on the mark")
                self.assertTrue(got["pressable"] and got["undoWhole"], got)

    def test_the_save_chip_follows_a_zoom_and_a_sideways_scroll(self):
        """At 841 x 673 (touch, the panel over the PDF area) and 1440 x 900 (mouse): after a verdict save the PDF is zoomed
        to about 2.5x and scrolled sideways to its start, middle and end, the chip brought into view each time: its
        [되돌리기] is where a press lands - placed again after the zoom and while the PDF area scrolls, never left where the
        fitted page had it (off the PDF area, under the panel or its handle)."""
        self.PICK = {"frac": [0.55, 0.8, 0.4, 0.05]}
        for (w, h), more in (((841, 673), {"is_mobile": True, "has_touch": True}), ((1440, 900), {})):
            with self.subTest(size=(w, h)):
                page = self.on("ms", n_open=len(self.pins()), viewport={"width": w, "height": h}, **more)
                self.open_composer(page)
                before = set(self.pins())
                page.locator('#c-verdict-row button[data-key="채택"]').click()
                page.wait_for_function("n=>OPEN_ALL.length===n", arg=len(before) + 1)
                settle(page)
                (pid,) = set(self.pins()) - before
                page.evaluate("zoomTo(PAGE_SCALE*2.5)")
                settle(page)
                self.assertGreater(page.evaluate("PAGE_SCALE/fitScale()"), 2.2)
                for frac in (0, 0.5, 1):
                    page.evaluate(
                        """([id,f])=>{const L=document.querySelector('#left'); L.scrollLeft=(L.scrollWidth-L.clientWidth)*f;
                          const c=document.querySelector('.mark[data-pin="'+id+'"] .nt-chip');
                          L.scrollTop+=c.getBoundingClientRect().top-L.getBoundingClientRect().top-L.clientHeight/2;}""",
                        [pid, frac],
                    )
                    settle(page)
                    got = page.evaluate(CHIP_UNDO, pid)
                    self.assertIsNotNone(got, "no chip on the mark")
                    self.assertTrue(got["pressable"] and got["undoWhole"], (frac, got))

    def test_the_page_line_after_a_failed_first_list_an_empty_one_and_a_switch(self):
        """The first pin list fails: the line keeps reading '판정 읽는 중…' with its buttons waiting (never '판정 없음'), and the
        list read again shows the page's verdict. With no pins at all the list arriving makes it '판정 없음' with live
        buttons. A switch to the PDF before the first list arrives: its line reads too, until the list comes."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        waiting = "s=>[...document.querySelectorAll(s+' button.vd-b')].map(b=>b.getAttribute('aria-disabled')==='true')"

        def reading(p, _line):
            """The line's words (as LINE reads them) and whether each button waits."""
            return {"text": p.evaluate(LINE, 1)["text"], "waiting": p.evaluate(waiting, line)}

        line = '#doc .pv[data-page="1"]'

        def boot(doc):
            context = self.browser.new_context(viewport={"width": 1400, "height": 850})
            self.addCleanup(context.close)
            watch_idle(context)
            p = context.new_page()
            p.route("**/*", self.route)
            self.held_list = []
            p.goto("http://viewer.test/?lang=ko#doc=%s" % doc)
            p.wait_for_function(
                "k=>DOC===k&&!!document.querySelector('#doc .pv[data-page=\"1\"] button.vd-b')", arg=doc, timeout=20000
            )
            return p

        with self.subTest(case="the first list fails"):
            p = boot("fig")
            held = self.take_held_list(p)
            for r in held:
                r.fulfill(status=500, headers={"content-type": "application/json"}, body='{"error": "boom"}')
            p.wait_for_function("typeof LIGHT_TIMER!=='undefined'&&LIGHT_TIMER!==null", timeout=20000)
            settle(p)
            self.assertEqual(reading(p, line), {"text": "판정 읽는 중…", "waiting": [True, True, True]})
            p.evaluate("loadPins()")
            p.wait_for_function("OPEN_ALL.length===1", timeout=10000)
            settle(p)
            self.assertEqual(
                reading(p, line), {"text": "판정 #%d 보류 · 처리 대기" % a, "waiting": [False, False, False]}
            )
        with self.subTest(case="a switch before the first list"):
            p = boot("fig")
            p.evaluate("()=>{switchDoc('rv');}")
            # the list is still held, so the page never settles: wait for the PDF's first line itself
            p.wait_for_function(
                "DOC==='rv'&&META&&META.doc==='rv'&&!!document.querySelector('#doc .pv[data-page=\"1\"] button.vd-b')",
                timeout=20000,
            )
            self.assertEqual(reading(p, line), {"text": "판정 읽는 중…", "waiting": [True, True, True]})
            held = self.take_held_list(p)
            for r in held:
                self.route(r)
            p.wait_for_function("typeof LIGHT_TIMER!=='undefined'&&LIGHT_TIMER!==null", timeout=20000)
            settle(p)
            self.assertEqual(reading(p, line), {"text": "판정 없음", "waiting": [False, False, False]})
        with self.subTest(case="an empty list"):
            self.assertEqual(self.call("POST", "/api/pins/%d/drop" % a, {}, ALICE)[0], 200)
            p = boot("fig")
            held = self.take_held_list(p)
            for r in held:
                self.route(r)
            p.wait_for_function("typeof LIGHT_TIMER!=='undefined'&&LIGHT_TIMER!==null", timeout=20000)
            settle(p)
            self.assertEqual(reading(p, line), {"text": "판정 없음", "waiting": [False, False, False]})

    def test_the_page_line_waits_for_the_first_pin_list(self):
        """Opening the figure document while its pin list is still on its way: the line reads '판정 읽는 중…' and its
        buttons wait (aria-disabled; a press saves nothing), not '판정 없음' with live buttons; once the list arrives it
        shows the page's verdict and the buttons work."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        context = self.browser.new_context(viewport={"width": 1400, "height": 850})
        self.addCleanup(context.close)
        watch_idle(context)
        page = context.new_page()
        page.route("**/*", self.route)
        self.held_list = []
        page.goto("http://viewer.test/?lang=ko#doc=fig")
        line = '#doc .pv[data-page="1"]'
        page.wait_for_function("s=>DOC==='fig'&&!!document.querySelector(s+' button.vd-b')", arg=line, timeout=20000)
        self.assertEqual(page.evaluate(LINE, 1)["text"], "판정 읽는 중…")
        self.assertEqual(
            page.evaluate(
                "s=>[...document.querySelectorAll(s+' button.vd-b')].map(b=>b.getAttribute('aria-disabled'))", line
            ),
            ["true", "true", "true"],
        )
        page.evaluate("s=>document.querySelector(s+' button[data-key=\"채택\"]').click()", line)
        held = self.take_held_list(page)
        for r in held:
            self.route(r)
        page.wait_for_function(booted(1), timeout=20000)
        settle(page)
        self.assertEqual(set(self.pins()), {a})  # the press while reading saved nothing
        self.assertEqual(page.evaluate(LINE, 1)["text"], "판정 #%d 보류 · 처리 대기" % a)
        self.assertEqual(
            page.evaluate(
                "s=>[...document.querySelectorAll(s+' button.vd-b')].map(b=>b.getAttribute('aria-disabled'))", line
            ),
            [None, None, None],
        )

    def test_an_agent_role_is_offered_no_delete_or_restore_of_a_verdict_pin(self):
        """A person with the agent role sees a verdict card without [삭제] (D16: the server refuses it) and an ordinary card
        with it; in the Trash a verdict pin has no [되살리기] for them, an ordinary one does."""
        page = self.on("fig")
        v = self.press_page(page, 1, "보류")
        self.open_composer(page)
        page.fill("#note", "보통 핀")
        page.locator("#btn-save").click()
        page.wait_for_function("OPEN_ALL.length===2")
        (plain,) = set(self.pins()) - {v}
        member_add(ps.APP.C.state, "dave@example.com", "agent")
        dave = {"Tailscale-User-Login": "dave@example.com", "Tailscale-User-Name": "Dave"}
        with mock.patch.object(type(self), "WHO", dave):
            page = self.on("fig", n_open=2)
            page.evaluate("()=>{setSide(true); drawPins();}")
            settle(page)
            drops = page.evaluate(
                "ids=>ids.map(id=>!!document.querySelector('.pin[data-id=\"'+id+'\"] [data-act=drop]'))", [v, plain]
            )
            self.assertEqual(drops, [False, True])
        for pid in (v, plain):
            self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {}, ALICE)[0], 200)
        with mock.patch.object(type(self), "WHO", dave):
            page = self.on("fig")
            page.evaluate(
                "()=>{const t=document.querySelector('#trash'); if(t&&!t.open)t.open=true; if(typeof drawTrash==='function')drawTrash();}"
            )
            page.wait_for_function("n=>document.querySelectorAll('#trash .arc-row').length>=n", arg=2, timeout=10000)
            restores = page.evaluate(
                "ids=>ids.map(id=>!!document.querySelector('#trash .arc-row[data-id=\"'+id+'\"] [data-act=restore]'))",
                [v, plain],
            )
            self.assertEqual(restores, [False, True])

    def test_a_lone_wrapped_word_keeps_its_own_width(self):
        """English, five words, the panel at its least width, 삭제 armed: the group wraps and a word alone on the second
        row keeps its own width at the row's start - not stretched across it."""
        five = [{"key": "채택"}, {"key": "보류"}, {"key": "삭제", "confirm": True}, {"key": "수정"}, {"key": "이동"}]
        self.word_files["ms"].write_text(
            json.dumps({**WORDS, "verdicts": five, "page": False}, ensure_ascii=False), encoding="utf-8"
        )
        page = self.on("ms", lang="en", viewport={"width": 1440, "height": 900})
        page.evaluate("setSideWidth(0)")
        self.open_composer(page)
        page.locator('#c-verdict-row button[data-key="삭제"]').click()
        settle(page)
        got = page.evaluate(
            """()=>{const g=document.querySelector('#c-verdict-row .vd-btns'), G=g.getBoundingClientRect(), bs=[...g.children];
              const rows=new Map(); bs.forEach(b=>{const t=Math.round(b.getBoundingClientRect().top); rows.set(t,(rows.get(t)||[]).concat([b]));});
              const last=[...rows.values()].pop(), b=last[0].getBoundingClientRect(), l=last[0].querySelector('.lbl');
              return {rows: rows.size, lastCount: last.length, startsAtLeft: Math.abs(b.left-G.left)<=1, natural: b.width<=l.scrollWidth+2*12+4, groupWidth: Math.round(G.width), width: Math.round(b.width)};}"""
        )
        self.assertGreater(got["rows"], 1, got)
        self.assertTrue(got["startsAtLeft"] and got["natural"], got)

    def test_press_page_tells_a_swallowed_click_from_one_that_never_reached_the_button(self):
        """The helper's own check: a click the viewer's SWALLOW_CLICK stops (a long touch press's tooltip window) fails with
        'stopped before it', not 'never reached the button'."""
        page = self.on("fig")
        page.evaluate("SWALLOW_CLICK=Date.now()+60000")
        with self.assertRaises(AssertionError) as caught:
            self.press_page(page, 1, "보류")
        self.assertIn("was stopped before it", str(caught.exception))


# Page 2's page (the tall portrait page of the figure), its line and the PDF area, in viewport px: the area's bottom is its
# client bottom (a sideways scroll bar is no part of what shows), and whether the line floats (.stuck).
FLOAT = """n => {const L = document.querySelector('#left'), lr = L.getBoundingClientRect(), pg = document.getElementById('p' + n),
  pv = document.querySelector('#doc .pv[data-page="' + n + '"]'), r = e => (b => ({top: b.top, bottom: b.bottom}))(e.getBoundingClientRect());
  return {area: {top: lr.top, bottom: lr.top + L.clientHeight}, page: r(pg), line: r(pv), stuck: pv.classList.contains('stuck')};}"""
# Scroll the PDF area so page n's top (top), middle (mid) or end - its bottom 100px above the area's bottom (end) - is there.
SCROLL = """([n, where]) => {const L = document.querySelector('#left'), lr = L.getBoundingClientRect(), r = document.getElementById('p' + n).getBoundingClientRect();
  L.scrollTop += where === 'top' ? r.top - lr.top : where === 'mid' ? r.top + r.height / 2 - (lr.top + L.clientHeight / 2) : r.bottom - (lr.top + L.clientHeight - 100);}"""
# What the topmost element at the middle of selector sel's first match is: its own (or inside it) - true - or another.
ON_TOP = """sel => {const e = document.querySelector(sel); if (!e) return null; const b = e.getBoundingClientRect();
  const h = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); return !!h && (h === e || e.contains(h));}"""


WHAT = """sel => {const e = document.querySelector(sel), b = e.getBoundingClientRect(), h = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
  const d = x => x ? x.tagName + '.' + x.className + '#' + x.id : null; const line = document.querySelector('#doc .pv[data-page="1"]').getBoundingClientRect();
  return {hit: d(h), parents: [h && h.parentElement, h && h.parentElement && h.parentElement.parentElement].map(d), chip: [b.top, b.bottom, b.left, b.right], line: [line.top, line.bottom], mark: (m => [m.top, m.bottom])(e.closest('.mark').getBoundingClientRect())};}"""


class FloatingLine(VerdictBase):
    """The page line floats at the PDF area's bottom while its page is in view and settles under the page at its end; it
    stays under save chips, over the page's marks, and not over a selection being written or an open phone sheet."""

    def tall(self, page):
        """Page 2 drawn taller than the PDF area (150% of the print size)."""
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        got = page.evaluate(FLOAT, 2)
        self.assertGreater(got["page"]["bottom"] - got["page"]["top"], got["area"]["bottom"] - got["area"]["top"] + 200)

    def at(self, page, where):
        page.evaluate(SCROLL, [2, where])
        settle(page)
        return page.evaluate(FLOAT, 2)

    def test_the_line_floats_while_its_page_is_in_view_and_settles_at_its_end(self):
        """Page 2 taller than the area: with its top, then its middle in view the line floats 8px above the area's bottom
        (.stuck); with its end in view the line stands 8px under the page (not .stuck). Page 1's line, whose page is above,
        stands under page 1."""
        page = self.on("fig")
        self.tall(page)
        for where in ("top", "mid"):
            with self.subTest(where=where):
                got = self.at(page, where)
                self.assertAlmostEqual(got["line"]["bottom"], got["area"]["bottom"] - 8, delta=1)
                self.assertTrue(got["stuck"], got)
        got = self.at(page, "end")
        self.assertAlmostEqual(got["line"]["top"], got["page"]["bottom"] + 8, delta=1)
        self.assertFalse(got["stuck"], got)
        one = page.evaluate(FLOAT, 1)
        self.assertAlmostEqual(one["line"]["top"], one["page"]["bottom"] + 8, delta=1)

    def test_the_floating_line_is_under_save_chips_and_over_marks(self):
        """A save from the floating line puts its chip in the line's row, pressable: as high as the words, just before the
        first one and after the figure's name - above the line it covered the name and the plot (P3-14 of the 0.4.33
        review); a pin's mark lying under the floating line does not take its buttons; the save chip on that mark - drawn
        where the line floats - stays pressable over the line."""
        helpers_figure.viewer_build(
            self.fig, helpers_figure.BUILD2, helpers_figure.viewer_map(july=(0.47, 0.70, 0.07, 0.12))
        )
        page = self.on("fig")
        self.tall(page)
        self.at(page, "top")
        self.press_page(page, 2, "보류")
        line = page.evaluate(FLOAT, 2)
        self.assertTrue(line["stuck"], line)
        chip = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),c=l.querySelector(':scope>.nt-chip'),R=e=>e.getBoundingClientRect();
              if(!c)return null; const w=R(l.querySelector('.vd-b')),f=R(l.querySelector('.pv-fig'));
              return {top:R(c).top,bottom:R(c).bottom,left:R(c).left,right:R(c).right,wordsTop:w.top,wordsBottom:w.bottom,words:w.left,name:f.right};}"""
        )
        self.assertIsNotNone(chip)
        self.assertGreaterEqual(chip["top"], chip["wordsTop"] - 1, chip)
        self.assertLessEqual(chip["bottom"], chip["wordsBottom"] + 1, chip)
        self.assertLessEqual(chip["right"], chip["words"] - 8 + 1, chip)
        self.assertGreaterEqual(chip["left"], chip["name"], chip)
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="2"]>.nt-chip [data-act="notice-act"]'))
        # the July cell (drawn low on page 1 in this build) pinned from the composer at three times the print size - page 1
        # then taller than the area - its mark scrolled 30px under the floating line's top: the mark's save chip, drawn
        # over the line, stays pressable
        page.evaluate("setScale(POINT_PX*3,false)")
        settle(page)
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:p[0]*META.pages[0].pt_w,y0:p[1]*META.pages[0].pt_h,"
            "x1:(p[0]+p[2])*META.pages[0].pt_w,y1:(p[1]+p[3])*META.pages[0].pt_h,frac:p});}",
            [0.48, 0.72, 0.04, 0.08],
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        page.fill("#note", "under the line")
        page.evaluate("savePin()")
        page.wait_for_function("!COMPOSE.saving&&$('#composer').hidden&&!!document.querySelector('.mark>.nt-chip')")
        page.evaluate(
            """()=>{const L=document.querySelector('#left'), m=document.querySelector('.mark:has(>.nt-chip)'), pv=document.querySelector('#doc .pv[data-page="1"]');
              const floats=L.getBoundingClientRect().top+L.clientHeight-8-pv.getBoundingClientRect().height;   // where the line's top floats
              L.scrollTop += m.getBoundingClientRect().top - (floats + 30);}"""
        )
        settle(page)
        got = page.evaluate(FLOAT, 1)
        self.assertTrue(got["stuck"], got)
        chip = page.evaluate(
            """()=>(b=>[b.top,b.bottom])(document.querySelector('.mark>.nt-chip [data-act="notice-act"]').getBoundingClientRect())"""
        )
        self.assertLess(chip[0], got["line"]["bottom"])  # the chip's [되돌리기] lies over the floating line
        self.assertGreater(chip[1], got["line"]["top"])
        self.assertTrue(
            page.evaluate(ON_TOP, '.mark>.nt-chip [data-act="notice-act"]'),
            page.evaluate(WHAT, '.mark>.nt-chip [data-act="notice-act"]'),
        )
        # The mark's undo must leave every verdict choice reachable, including the rightmost one.
        choices = '#doc .pv[data-page="1"] .vd-btns'
        saved = page.locator(".mark>.nt-chip").bounding_box()
        self.assertLessEqual(saved["x"] + saved["width"], page.locator(choices).bounding_box()["x"])
        for key in ("채택", "보류", "삭제"):
            self.assertTrue(page.evaluate(ON_TOP, f'{choices} button[data-key="{key}"]'))

    def test_the_line_does_not_float_over_a_selection_being_written(self):
        """A pick on page 2 opens the composer: the line goes back under its page (not .stuck) until the selection is
        cancelled, then floats again."""
        page = self.on("fig")
        self.tall(page)
        self.assertTrue(self.at(page, "top")["stuck"])
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:2,pdf_build:META.pages_build,x0:50,y0:50,x1:300,y1:120,frac:[0.08,0.06,0.5,0.15]});}"
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        settle(page)
        got = page.evaluate(FLOAT, 2)
        self.assertFalse(got["stuck"], got)
        self.assertAlmostEqual(got["line"]["top"], got["page"]["bottom"] + 8, delta=1)
        page.keyboard.press("Escape")
        settle(page)
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])

    def test_on_a_phone_it_floats_over_the_sheet_bar_and_not_over_an_open_sheet(self):
        """390x844 touch: the floating line stands 4px above what covers the PDF area's bottom (a compact screen keeps
        its plot) - the sheet's toolbar; with the sheet open it does not float."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(false)")
        self.tall(page)
        got = self.at(page, "top")
        cover = page.evaluate("document.querySelector('#right').getBoundingClientRect().top")
        self.assertTrue(got["stuck"], got)
        self.assertAlmostEqual(got["line"]["bottom"], cover - TOUCH_GAP, delta=1)
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] button[data-key="채택"]'))
        page.evaluate("setSide(true)")
        settle(page)
        self.assertFalse(page.evaluate(FLOAT, 2)["stuck"])

    def test_beside_an_overlay_panel_the_line_keeps_left_of_it(self):
        """841x673 touch (the unfolded foldable), the panel open over the PDF area: the floating line is no wider than
        the room left of the panel and its handle's touch area, and every word is pressable."""
        page = self.on("fig", viewport={"width": 841, "height": 673}, is_mobile=True, has_touch=True)
        self.tall(page)
        self.at(page, "top")
        page.evaluate("setSide(true)")
        settle(page)
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="2"]').getBoundingClientRect(), r=document.querySelector('#right').getBoundingClientRect();
              return {body: document.body.className, right: l.right, panel: r.left};}"""
        )
        self.assertIn("mid-overlay", got["body"])
        self.assertLessEqual(got["right"], got["panel"] - 4 + 0.5, got)
        self.assertEqual(page.evaluate(MISSES_44, '#doc .pv[data-page="2"] button'), [])
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])

    def test_only_the_reading_pages_line_floats_and_names_its_figure(self):
        """Page 1 under the reading line and page 2's top already in view: page 2's line stays in its place (below the
        area) - only page 1's line is the reading one, naming '1쪽 · Deployment calendar'; page 2's says its page alone. With
        page 2 under the reading line its line floats, names '2쪽 · Review flow' and carries the keys; page 1's goes back to
        its place, its page alone on it."""
        page = self.on("fig")
        self.tall(page)
        page.evaluate(
            """()=>{const L=document.querySelector('#left'), r=document.getElementById('p1').getBoundingClientRect();
              L.scrollTop += r.bottom - (L.getBoundingClientRect().top + L.clientHeight * 0.6);}"""
        )
        settle(page)
        state = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'), f=l.querySelector('.pv-fig');
          return {reading: l.classList.contains('reading'), stuck: l.classList.contains('stuck'), name: f&&!f.hidden?f.textContent:null,
            keys: [...l.querySelectorAll('button[data-kn]')].length};}"""
        two = page.evaluate(FLOAT, 2)
        self.assertLess(two["page"]["top"], two["area"]["bottom"] - 100)  # page 2's top is in view
        self.assertEqual(page.evaluate(state, 2), {"reading": False, "stuck": False, "name": "2쪽", "keys": 0})
        self.assertGreater(two["line"]["top"], two["area"]["bottom"])  # its line in its place, under page 2
        self.assertEqual(
            page.evaluate(state, 1), {"reading": True, "stuck": False, "name": "1쪽 · Deployment calendar", "keys": 3}
        )
        self.at(page, "top")
        self.assertEqual(
            page.evaluate(state, 2), {"reading": True, "stuck": True, "name": "2쪽 · Review flow", "keys": 3}
        )
        self.assertEqual(page.evaluate(state, 1), {"reading": False, "stuck": False, "name": "1쪽", "keys": 0})

    def test_focusing_a_floating_word_does_not_scroll(self):
        """A floating line's button taking the focus (Tab, or focus() as here) leaves the PDF area where it was and the
        line floating."""
        page = self.on("fig")
        self.tall(page)
        self.assertTrue(self.at(page, "mid")["stuck"])
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.evaluate("""document.querySelector('#doc .pv[data-page="2"] button[data-key="채택"]').focus()""")
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])


# ---- The line's layout (the 0.4.33 review of the figure document `pl`): one row on a wide screen even with an earlier
# verdict and a reason, stacking decided per line; the words, [판정 취소] and the '#N' link answer 32px with a mouse, 8px
# apart, the confirm word 16px and a divider apart; the words' outline reads 3:1 in both themes; a line starts where its
# page does beside what lies over the area's right; on the folded-open foldable in portrait the line floats on the open
# sheet's top edge and typing the reason folds the figure's name, the save chip and the status line; a folded verdict card
# shows its badge and figure; no description box while a confirm word waits.
FOLD_PORTRAIT = {"viewport": {"width": 882, "height": 1104}, "is_mobile": True, "has_touch": True}
# No status message changes the gap between a floating line and the sheet.
TOUCH_GAP = 4
# Page n's line: its box, its classes, its words' boxes, [판정 취소], the '#N' link and its area (::after), the figure's
# name, and whether its buttons share the state's row.
GEOM = """n => {const l = document.querySelector('#doc .pv[data-page="' + n + '"]'), R = e => e && e.getClientRects().length ?
    (b => ({left: b.left, top: b.top, right: b.right, bottom: b.bottom, width: b.width, height: b.height}))(e.getBoundingClientRect()) : null;
  const t = l.querySelector(':scope>.pv-t'), g = l.querySelector(':scope>.vd-btns'), ref = l.querySelector('.pv-ref'), a = ref ? getComputedStyle(ref, '::after') : null;
  const conf = l.querySelector('.vd-b.vd-confirm'), div = conf ? getComputedStyle(conf, '::before') : null;
  return {line: R(l), cls: l.className, page: R(document.getElementById('p' + n)), words: [...l.querySelectorAll('.vd-b')].map(R),
    cancel: R(l.querySelector('.pv-cancel')), early: R(l.querySelector('.pv-early')), ref: R(ref),
    refArea: a && a.content !== 'none' ? [parseFloat(a.width), parseFloat(a.height)] : null,
    divider: div && div.content !== 'none' ? parseFloat(div.width) : null, fig: R(l.querySelector(':scope>.pv-fig')),
    oneRow: !!g && g.getBoundingClientRect().top < t.getBoundingClientRect().bottom - 1};}"""
# Contrast of the single frame against its fill and the page ground.
BORDER = """() => {const b = document.querySelector('#doc .pv .vd-btns');
  const probe = (prop, el) => {const c = document.createElement('canvas').getContext('2d'); c.fillStyle = '#000'; c.fillStyle = getComputedStyle(el)[prop];
    c.fillRect(0, 0, 1, 1); const d = c.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255];};
  const over = (f, g) => [0, 1, 2].map(i => f[i] * f[3] + g[i] * (1 - f[3]));
  const lum = c => {const l = c.map(v => {v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);}); return 0.2126 * l[0] + 0.7152 * l[1] + 0.0722 * l[2];};
  const cr = (a, b) => {const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);};
  let ground = [255, 255, 255]; const up = []; for (let e = b.parentElement; e; e = e.parentElement) up.push(e);
  up.reverse().forEach(e => {ground = over(probe('backgroundColor', e), ground);});   // what the page paints under the button, root first
  const fill = over(probe('backgroundColor', b), ground), edge = over(probe('outlineColor', b), fill);
  const style = getComputedStyle(b);
  return {fill: cr(edge, fill), ground: cr(edge, ground), frame: style.outlineStyle, width: style.outlineWidth,
    separate: [...b.querySelectorAll('.vd-b')].some(btn=>getComputedStyle(btn).borderTopColor!=='rgba(0, 0, 0, 0)')};}"""


class FloatingLineWebKit(VerdictBase):
    """In Safari's engine, which gives the floating line's place from before a scroll in that scroll's own frame, the
    save chip of a mark keeps off the line's words after a scroll all the same."""

    BROWSER_ENGINE = "webkit"
    tall, at = FloatingLine.tall, FloatingLine.at
    test_the_floating_line_is_under_save_chips_and_over_marks = (
        FloatingLine.test_the_floating_line_is_under_save_chips_and_over_marks
    )


class LineLayout(VerdictBase):
    """The line's row, its targets and its outline."""

    def tall(self, page):
        """Page 2 drawn taller than the PDF area (150% of the print size), its top in view: its line floats."""
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)

    def test_a_wide_line_with_an_earlier_verdict_and_a_reason_stays_one_row(self):
        """1440 x 900: page 1's line with an earlier verdict, [판정 취소] and a saved reason is one row no taller than 40px,
        its buttons at the row's end; the floating line cuts its figure's name and keeps it; no line stacks (P2-7: one such
        line stacked every page's, 88px over the plot)."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        field = open_reason(page, 1)
        field.fill("범례가 막대를 가려 보류 쪽으로 기울지만 일단 채택")
        field.press("Enter")
        page.wait_for_function(
            "()=>!document.querySelector('#doc .pv .pv-reason')&&!!document.querySelector('#doc .pv[data-page=\"1\"] .pv-note')"
        )
        page.evaluate(END_CHIPS)
        page.evaluate("document.querySelector('#left').scrollTop=0")
        settle(page)
        got = page.evaluate(GEOM, 1)
        self.assertTrue(got["oneRow"], got)
        self.assertNotIn("pv-stack", got["cls"])
        self.assertLessEqual(got["line"]["height"], 40)
        self.assertIsNotNone(got["early"])
        self.assertIsNotNone(got["cancel"])
        self.assertTrue(  # the title is cut, its identifier ('1쪽') is not
            page.evaluate(
                """()=>{const f=document.querySelector('#doc .pv[data-page="1"] .pv-fig'),i=f.querySelector('.pv-fig-id');
                  return i.getBoundingClientRect().width>0&&f.getBoundingClientRect().width>=i.getBoundingClientRect().width-0.5;}"""
            )
        )
        self.assertAlmostEqual(got["words"][-1]["right"], got["line"]["right"], delta=1)
        # no other line stacks for this one's sake: a stacked line is one narrower than a verdict's state beside its words
        self.assertEqual(
            page.evaluate(
                """()=>[...document.querySelectorAll('#doc .pv.pv-stack')].filter(l=>l.getBoundingClientRect().width>=l.querySelector('.vd-btns').getBoundingClientRect().width+measureStateNeed(l)+24).length"""
            ),
            0,
        )

    def test_mouse_targets_answer_32px_8px_apart_and_the_confirm_word_stands_apart(self):
        """With a mouse the words, [판정 취소] and the earlier link are 32px tall and the '#N' link answers 32 x 32 px (they
        were 28, 24 and 14px); the words stand 8px apart and the confirm word 16px, with a divider in the gap (P2-8)."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        settle(page)
        got = page.evaluate(GEOM, 1)
        self.assertEqual([round(w["height"]) for w in got["words"]], [32, 32, 32])
        self.assertEqual(round(got["cancel"]["height"]), 32)
        self.assertEqual(round(got["early"]["height"]), 32)
        self.assertEqual(got["refArea"], [32.0, 32.0])
        gaps = [round(b["left"] - a["right"]) for a, b in zip(got["words"], got["words"][1:], strict=False)]
        self.assertEqual(gaps, [8, 16])
        self.assertEqual(got["divider"], 1.0)
        # the '#N' link answers 12px over and under its words
        hit = page.evaluate(
            """()=>{const r=document.querySelector('#doc .pv[data-page="1"] .pv-ref'),b=r.getBoundingClientRect(),x=b.left+b.width/2;
              return [b.top+b.height/2-14,b.top+b.height/2+14].map(y=>{const h=document.elementFromPoint(x,y); return !!h&&(h===r||r.contains(h));});}"""
        )
        self.assertEqual(hit, [True, True])

    def test_on_a_foldable_the_confirm_words_area_keeps_16px_from_its_neighbours(self):
        """882 x 1104 touch: every word answers 44px and the confirm word's 44px area stands 16px clear of the word before
        it (their areas nearly met)."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        settle(page)
        self.assertEqual(page.evaluate(MISSES_44, '#doc .pv[data-page="1"] button.vd-b'), [])
        got = page.evaluate(GEOM, 1)
        hits = [
            (w["left"] + w["width"] / 2 - max(w["width"], 44) / 2, w["left"] + w["width"] / 2 + max(w["width"], 44) / 2)
            for w in got["words"]
        ]
        self.assertGreaterEqual(round(hits[2][0] - hits[1][1]), 16)
        self.assertEqual(got["divider"], 1.0)

    def test_verdict_fills_leave_the_shared_frame_clear(self):
        """Hover, selection and delete confirmation leave two clear pixels inside the shared one-pixel frame."""
        page = self.on("fig")
        group = page.locator('#doc .pv[data-page="1"] .vd-btns')
        buttons = group.locator("button")

        def check_fill(button):
            button.hover()
            settle(page)
            paint = button.evaluate("""el => {
              const c = getComputedStyle(el);
              return [c.backgroundClip, c.borderTopColor, c.borderWidth];
            }""")
            self.assertEqual(paint, ["padding-box", "rgba(0, 0, 0, 0)", "3px"])

        for button in buttons.all():
            check_fill(button)
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        check_fill(buttons.first)
        buttons.last.click()
        group.locator(".armed").wait_for()
        check_fill(buttons.last)

    def test_the_shared_verdict_frame_reads_3_to_1_in_both_themes(self):
        """The shared outline against the group's fill and against the line's ground, light and dark: 3:1 and more (the
        --input border read 1.5:1 on white; P3-15)."""
        page = self.on("fig")
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                settle(page)
                got = page.evaluate(BORDER)
                self.assertEqual((got["frame"], got["width"], got["separate"]), ("solid", "1px", False))
                self.assertGreaterEqual(got["fill"], 3, got)
                self.assertGreaterEqual(got["ground"], 3, got)

    def test_a_line_starts_where_its_page_does_beside_what_lies_over_the_right(self):
        """1280 x 800, the panel closed: whatever lies over the PDF area's right side (measureInsetRight - the closed panel's status
        box here, put there when the test's instance shows none), the line starts at its page's left edge and ends before
        it (it started 36px left of the page, P3-11)."""
        page = self.on("fig", viewport={"width": 1280, "height": 800})
        page.evaluate("setSide(false)")
        settle(page)
        # make the room on the right narrower than the page: the line is cut on its right, not pushed left
        page.evaluate(
            "()=>{window.__ir=measureInsetRight; const L=document.querySelector('#left'),p=document.getElementById('p1').getBoundingClientRect(),lr=L.getBoundingClientRect();"
            "const edge=lr.left+L.clientWidth-parseFloat(getComputedStyle(L).paddingRight); const want=Math.round(edge-(p.right-40)); measureInsetRight=()=>want; sizePageLines(); stickReadingLine();}"
        )
        settle(page)
        got = page.evaluate(GEOM, 1)
        self.assertAlmostEqual(got["line"]["left"], got["page"]["left"], delta=1)
        self.assertAlmostEqual(got["line"]["right"], got["page"]["right"] - 40, delta=1.5)
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="1"] button[data-key="삭제"]'))
        page.evaluate("()=>{measureInsetRight=window.__ir; sizePageLines();}")

    def test_the_figure_keeps_its_identifier_and_its_title_gives_way(self):
        """The reading line names its figure by an identifier that is never cut - the page and the code that heads the map
        title ('1쪽 · PL17', a leading tag such as '[후보]' moved to the title), else the figure id - and the rest of the
        title, cut first: next to the buttons '6쪽 · …' no longer said which figure a press decides (review of #302)."""
        page = self.on("fig")
        parts = """t=>{const was=META.pages[0].title; META.pages[0].title=t; const p=pageLineName(1); META.pages[0].title=was; return [p.id,p.rest];}"""
        fig = page.evaluate("META.pages[0].figure")
        self.assertEqual(
            page.evaluate(parts, "[후보] PL17 · 다섯 비교 쌍의 월별 효과"),
            ["1쪽 · PL17", "[후보] 다섯 비교 쌍의 월별 효과"],
        )
        self.assertEqual(page.evaluate(parts, "PL5 · 비교"), ["1쪽 · PL5", "비교"])
        self.assertEqual(page.evaluate(parts, "Deployment calendar"), ["1쪽", "Deployment calendar"])
        self.assertEqual(page.evaluate(parts, ""), ["1쪽 · " + fig, ""])
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        page.evaluate(
            """()=>{META.pages[0].title='[후보] PL17 · 다섯 비교 쌍의 월별 효과 — 쌍마다 한 칸 그리고 아주 긴 설명이 이어진다';
              REASON_SESSION=null; drawPageVerdicts(); const l=document.querySelector('#doc .pv[data-page="1"]'); l.style.width='640px'; fitPageLines([l]);}"""
        )
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),id=l.querySelector('.pv-fig-id'),t=l.querySelector('.pv-fig-t'),s=l.querySelector('.pv-t');
              return {stack:l.classList.contains('pv-stack'),id:id.textContent,idWhole:id.scrollWidth<=id.clientWidth+1&&id.getBoundingClientRect().right<=s.getBoundingClientRect().left,
                cut:t.scrollWidth>t.clientWidth+1};}"""
        )
        self.assertEqual(got, {"stack": False, "id": "1쪽 · PL17", "idWhole": True, "cut": True})

    def test_the_save_chip_never_covers_the_current_verdict(self):
        """The save chip lies over its line in room no control or state word takes - never over the figure's identifier,
        the current verdict and its state, a text action or a word - folding its words, then its icon, where the room is
        short; with no room for [되돌리기] the undo is on the status line. Rows narrower and narrower (review of #302 and the
        RC review: the chip hid the current verdict, then [이유 추가] and [판정 취소])."""
        page = self.on("fig", viewport={"width": 1920, "height": 1080})
        page.evaluate("setScale(POINT_PX*2,false); ZOOMED=true")  # a line wide enough for the chip with its words
        settle(page)
        # No message's window runs: this is about the chip's place, and the hundreds of widths below outlast its 6 s on a busy
        # machine, which left no chip and no undo on the status line.
        page.evaluate("()=>{armNotice=()=>{};}")
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        geom = """w=>{const l=document.querySelector('#doc .pv[data-page="1"]'); if(w){l.style.width=w+'px'; fitPageLines([l]);}
          const c=l.querySelector(':scope>.nt-chip'),b=e=>e.getBoundingClientRect(),v=e=>!!e&&e.getClientRects().length>0;
          if(!c)return {chip:false,line:LINE.some(n=>n.undo&&!!n.act)};
          const cb=b(c),hit=[...l.querySelectorAll('button,[role=link],.pv-s,.pv-st,.pv-fig-id,.pv-arm')].filter(e=>!c.contains(e)&&v(e))
            .filter(e=>{const r=b(e); return r.left<cb.right+4&&r.right>cb.left-4&&r.top<cb.bottom&&r.bottom>cb.top;}).map(e=>e.className.toString());
          return {chip:true,covers:hit,short:l.classList.contains('pv-chip-short'),words:v(c.querySelector('.nt-t')),undo:v(c.querySelector('[data-act="notice-act"]'))};}"""
        seen = set()
        for w in [0] + list(
            range(1400, 280, -2)
        ):  # every 2px: a folded chip 8px wider than measured covered the identifier at 744-760px only
            got = page.evaluate(geom, w)
            if got["chip"]:
                self.assertEqual(got["covers"], [], (w, got))
                self.assertTrue(got["undo"], (w, got))
                seen.add("short" if got["short"] else "full")
            else:
                self.assertTrue(got["line"], (w, got))  # the undo went to the status line
                seen.add("line")
                break
        self.assertTrue({"full", "line"} <= seen, seen)

    def test_no_description_box_while_a_confirm_word_waits(self):
        """A confirm word's first press: the armed word ('삭제 확정') draws no description and the box that was up goes - it
        covered the line's figure name (P3-14); Esc gives the description back."""
        page = self.on("fig")
        btn = '#doc .pv[data-page="1"] button[data-key="삭제"]'
        page.hover(btn)
        page.wait_for_function("()=>!document.querySelector('#tip').hidden")
        page.locator(btn).click()
        nothing_follows(page, 500)
        self.assertEqual(page.locator(btn).text_content(), "삭제 확정")
        self.assertIsNone(page.get_attribute(btn, "data-tip"))
        self.assertTrue(page.evaluate("document.querySelector('#tip').hidden"))
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNotNone(page.get_attribute(btn, "data-tip"))


# Page n's line between its own page and the next, in px: the word group's frame from its page's bottom edge (own) and
# from the next page's top edge (next), the least room any other part of the line shows to the next page (rest), whether
# the line is stacked, and whether its words are the first of its parts (first).
BETWEEN = """n => {const l = document.querySelector('#doc .pv[data-page="' + n + '"]'), R = e => e.getBoundingClientRect(),
  own = R(document.getElementById('p' + n)).bottom, next = R(document.getElementById('p' + (n + 1))).top, w = R(l.querySelector(':scope>.vd-btns'));
  const parts = [...l.querySelectorAll(':scope>.pv-fig>*,:scope>.pv-t>*')].filter(e => e.getClientRects().length).map(R).filter(r => r.width);
  return {own: w.top - own, next: next - w.bottom, rest: next - Math.max(...parts.map(r => r.bottom)), stack: l.classList.contains('pv-stack'),
    first: parts.every(r => r.top >= w.bottom - 1)};}"""
# The controls of page n's line in the order Tab takes them and in the order they are seen (rows down, then across), each
# as its word or its action.
TAB_AND_EYE = """n => {const l = document.querySelector('#doc .pv[data-page="' + n + '"]'), R = e => e.getBoundingClientRect(), mid = e => (R(e).top + R(e).bottom) / 2;
  const tab = [...l.querySelectorAll('button,[tabindex="0"]')].filter(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden' && !e.closest('.nt-chip,.pv-pop'));
  const eye = [...tab].sort((a, b) => Math.abs(mid(a) - mid(b)) > 12 ? mid(a) - mid(b) : R(a).left - R(b).left), name = e => e.dataset.key || e.dataset.act;
  return [tab.map(name), eye.map(name)];}"""
# What is wrong with the rows of page n's state as drawn: a dot with nothing before it or nothing after it on its row, and more
# than 20px of nothing between two parts of a row.
STATE_FLAWS = """n => {const t = document.querySelector('#doc .pv[data-page="' + n + '"]>.pv-t'), R = e => e.getBoundingClientRect(), mid = e => (R(e).top + R(e).bottom) / 2, out = [];
  const seen = e => e.getClientRects().length > 0 && R(e).width > 0 && getComputedStyle(e).visibility === 'visible';
  const parts = [...t.children].flatMap(e => getComputedStyle(e).display === 'contents' ? [...e.children] : [e]).filter(seen);
  parts.forEach((e, i) => {const beside = o => o && Math.abs(mid(o) - mid(e)) < 12 ? o : null, before = beside(parts[i - 1]), after = beside(parts[i + 1]), own = e.matches('.pv-sep');
    if ((own || [...e.children].some(c => c.matches('.pv-sep') && seen(c))) && (!before || own && !after)) out.push('a loose dot beside ' + (before || after || e).className);
    if (after && R(after).left - R(e).right > 20) out.push(Math.round(R(after).left - R(e).right) + 'px of nothing after ' + e.className);});
  return out;}"""
# How a part of page 2's line shows over a phone's sheet bar, on another screen over the PDF area's own end: 'whole', 'cut' (in
# itself or at the line's end), 'under the bar' or 'not drawn'.
OVER_THE_BAR = """s => {const l = document.querySelector('#doc .pv[data-page="2"]'), e = l.querySelector(s), area = document.querySelector('#left'), R = x => x.getBoundingClientRect();
  if (!e || !e.getClientRects().length || getComputedStyle(e).visibility === 'hidden') return 'not drawn';
  const bar = document.body.classList.contains('band-phone') ? R(document.getElementById('right')).top : R(area).top + area.clientHeight;
  return R(e).bottom > bar + 0.5 ? 'under the bar' : e.scrollWidth > e.clientWidth + 1 || R(e).right > R(l).right + 0.5 ? 'cut' : 'whole';}"""
# What of page 2's line the save chip on it lies over: its state's parts, its words and its figure's identifier, by class; [] too
# where the line has no chip.
CHIP_COVERS = """() => {const l = document.querySelector('#doc .pv[data-page="2"]'), chip = l.querySelector(':scope>.nt-chip'), R = x => x.getBoundingClientRect(); if (!chip) return [];
  const c = R(chip), seen = e => e.getClientRects().length > 0 && R(e).width > 0 && getComputedStyle(e).visibility === 'visible';
  return [...l.querySelectorAll('.pv-t *,.vd-b,.pv-fig-id')].filter(seen).filter(e => R(e).left < c.right - 0.5 && R(e).right > c.left + 0.5 && R(e).top < c.bottom - 6 && R(e).bottom > c.top + 6)
    .map(e => e.className);}"""
# The pages zoomed toward one and a half times the PDF area's height (as far as the zoom goes), page 1 the reading page.
ZOOM_TALL = """()=>{const L = document.querySelector('#left'); setScale(1.5 * L.clientHeight / META.pages[0].pt_h, false); ZOOMED = true; L.scrollTop = 1;}"""
# Sets page 1's line to w px ('' for its page's own width) and fits it, as a zoom or a narrower window does; whether it stacks.
LINE_WIDTH = """w => {const l = document.querySelector('#doc .pv[data-page="1"]'); l.style.width = w ? w + 'px' : ''; if (!w) sizePageLines(); else fitPageLines([l]);
  return l.classList.contains('pv-stack');}"""


class LineBelongsToItsPage(VerdictBase):
    """A line's words read as their own page's: they stand by the page they decide, far from the next one, in one order for
    the eye and for Tab. On a phone they stood 95px under their figure and 16px over the next, and read as the next
    figure's (the owner, 2026-12-24)."""

    SCREENS = {
        "desktop": {},
        "phone": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
        "small phone": {"viewport": {"width": 320, "height": 720}, "is_mobile": True, "has_touch": True},
        "tablet": {"viewport": {"width": 768, "height": 1024}, "is_mobile": True, "has_touch": True},
        "folded open": {"viewport": {"width": 673, "height": 841}, "is_mobile": True, "has_touch": True},
    }

    def test_the_words_stand_by_their_own_page_and_well_away_from_the_next(self):
        """Every screen: the words' frame is within 12px of the page they decide and at least three times as far from the
        next page, and nothing of the line comes as near to the next page as the words are to their own. A stacked line
        starts with its words."""
        for name, device in self.SCREENS.items():
            with self.subTest(screen=name):
                page = self.on("fig", **device)
                got = page.evaluate(BETWEEN, 1)
                self.assertEqual(got["stack"], "phone" in name, got)
                self.assertGreaterEqual(got["own"], 0, got)
                self.assertLessEqual(got["own"], 12.5, got)
                self.assertGreaterEqual(got["next"], 3 * got["own"], got)
                self.assertGreater(got["rest"], 2 * got["own"], got)
                if got["stack"]:
                    self.assertTrue(got["first"], got)

    def test_tab_takes_a_lines_controls_in_the_order_they_are_seen(self):
        """A row says its state and then its words, a stacked line its words and then its state: Tab follows either, also
        after the line went from one to the other and back."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        for width, stacked in (("", False), (360, True), ("", False)):
            with self.subTest(width=width or "its page's"):
                self.assertEqual(page.evaluate(LINE_WIDTH, width), stacked)
                tab, eye = page.evaluate(TAB_AND_EYE, 1)
                self.assertEqual(tab, eye)
                self.assertEqual(tab[0], "채택" if stacked else "pin-ref")
                page.locator('#doc .pv[data-page="1"] ' + ('[data-key="채택"]' if stacked else ".pv-ref")).focus()
                pressed = [page.evaluate("document.activeElement.dataset.key||document.activeElement.dataset.act")]
                for _ in tab[1:]:
                    page.keyboard.press("Tab")
                    pressed.append(
                        page.evaluate("document.activeElement.dataset.key||document.activeElement.dataset.act")
                    )
                self.assertEqual(pressed, eye)

    def test_a_control_keeps_the_focus_as_its_line_stacks_and_unstacks(self):
        """A word or [판정 취소] with the focus while its line turns from a row into rows and back stays the focused element
        and is never left on the way: a focus that goes and comes closes what listens to it (a popover, a phone's folded
        name)."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        for sel in ('[data-key="채택"]', ".pv-cancel"):
            with self.subTest(control=sel):
                page.locator('#doc .pv[data-page="1"] ' + sel).focus()
                page.evaluate(
                    "()=>{window.__left=0; window.__had=document.activeElement; __had.addEventListener('blur',()=>{__left++;});}"
                )
                for width, stacked in ((360, True), ("", False)):
                    self.assertEqual(page.evaluate(LINE_WIDTH, width), stacked)
                    self.assertEqual(page.evaluate("[document.activeElement===__had,__left]"), [True, 0])

    def test_a_press_moves_no_word_of_a_line_in_its_place(self):
        """320 x 720: a word pressed, then another. The second verdict's state brings the earlier one's link, which wraps to a
        second row there; the words, over the state, stay under the finger (they went 60px down with that row)."""
        page = self.on("fig", **self.SCREENS["small phone"])
        at = """()=>{const p=document.getElementById('p1').getBoundingClientRect(),l=document.querySelector('#doc .pv[data-page="1"]');
          return [Math.round(l.querySelector('.pv-t').getBoundingClientRect().height),[...l.querySelectorAll('.vd-b')].map(b=>Math.round((b.getBoundingClientRect().top-p.bottom)*10)/10)];}"""
        rows, before = page.evaluate(at)
        for key in ("보류", "채택"):
            self.press_page(page, 1, key)
            with self.subTest(pressed=key):
                self.assertEqual(page.evaluate(at)[1], before)
        self.assertGreater(page.evaluate(at)[0], rows)  # the state did wrap

    def floating_on_a_small_phone(self, n_open=0, lang="ko", clock=None):
        """320 x 720, the pages zoomed as far as they go and page 2 in the middle of the area: its line floats over it. clock:
        the page's time, as BrowserBase.open takes it."""
        page = self.on("fig", n_open=n_open, lang=lang, clock=clock, **self.SCREENS["small phone"])
        page.evaluate("setSide(false)")
        page.evaluate(ZOOM_TALL)
        self.float_page_2(page)
        return page

    def float_page_2(self, page):
        """Page 2 to the middle of the area, where its line floats."""
        page.evaluate(SCROLL, [2, "mid"])
        settle(page)
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])

    def rest_page_2(self, page):
        """Page 2's end 400px down the area: its line is still the reading page's and stands in its place, whole."""
        page.evaluate(
            """()=>{const L=document.querySelector('#left'); L.scrollTop+=document.getElementById('p2').getBoundingClientRect().bottom-(L.getBoundingClientRect().top+400);}"""
        )
        settle(page)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
        self.assertFalse(page.evaluate(FLOAT, 2)["stuck"])

    def a_long_word(self, long="조건부로채택하는낱말입니"):
        """The figures' words from now on: `long` - its twelve characters leave [Add reason] no room in a small phone's first
        state row (English) - and 보류. Returns the long one."""
        self.word_files["fig"].write_text(
            json.dumps({**WORDS, "verdicts": [{"key": long}, {"key": "보류"}], "page": True}, ensure_ascii=False),
            encoding="utf-8",
        )
        return long

    def fold_a_draft_on_page_2(self, page):
        """A second reason begun on page 2's line, beside the saved one, and folded: its mark '초안 있음' wraps to the state's
        second row."""
        page.locator('#doc .pv[data-page="2"] .pv-note').tap()
        page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason').fill("아직 다 쓰지 않은 이유")
        page.locator('#doc .pv[data-page="2"] [data-act="pv-reason-fold"]').tap()
        settle(page)

    def test_a_floating_phone_line_keeps_its_words_still_over_a_state_that_wraps(self):
        """320 x 720, page 2's line floating: a word pressed, then another, whose state shows the earlier verdict's link too, in the
        row [판정 취소] stepped out of; then a reason saved, which sends that link to a second row. The words stay where they
        were pressed - then, and while 삭제 waits for its second press -, since that row goes under the sheet's bar, where it
        is neither seen nor focused. The first row, the wait's sentence with it, stands over the bar. In its place under the
        page the line shows the link."""
        page = self.floating_on_a_small_phone()
        at = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),bar=document.getElementById('right').getBoundingClientRect().top;
          const over=s=>{const e=l.querySelector(s); return !!e&&e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden'&&e.getBoundingClientRect().bottom<=bar;};
          return {words:[...l.querySelectorAll('.vd-b')].map(b=>Math.round(b.getBoundingClientRect().top)),state:over('.pv-s'),
            link:over('.pv-early'),wait:over('.pv-arm')};}"""
        first = page.evaluate(at)["words"]
        for key, link in (("보류", False), ("채택", True)):
            self.press_page(page, 2, key)
            page.evaluate(END_CHIPS)
            settle(page)
            with self.subTest(pressed=key):
                got = page.evaluate(at)
                self.assertEqual((got["words"], got["state"], got["link"]), (first, True, link), got)
        open_reason(page, 2, tap=True)
        page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason').fill("축 눈금을 두 시간 간격으로")
        page.locator('#doc .pv[data-page="2"] [data-act="pv-reason-save"]').tap()
        page.wait_for_function("()=>!document.querySelector('#doc .pv .pv-pop')")
        settle(page)
        got = page.evaluate(at)
        self.assertEqual((got["words"], got["state"], got["link"]), (first, True, False), got)
        self.assertEqual(page.locator('#doc .pv[data-page="2"] .pv-early').count(), 1)
        page.locator(WORD % (2, "삭제")).tap()
        got = page.evaluate(at)
        self.assertEqual((got["words"], got["wait"]), (first, True), got)
        page.keyboard.press("Escape")
        settle(page)
        self.rest_page_2(page)
        self.assertTrue(page.evaluate(at)["link"])

    def test_a_floating_phone_line_says_the_wait_and_the_undo_over_someone_elses_verdict(self):
        """320 x 720, Korean and English, page 2's line floating with Bob's verdict of 25 minutes ago, whose name and time fill its
        state's first row: while 삭제 waits for its second press the line says how long, whole, over the sheet's bar, and once a
        verdict of Alice's over it is taken back its [되돌리기] stands there, where a tap brings the verdict back, beside '처리
        대기', which is whole too - Bob's name steps out for them. Both went to a second row, under the bar. The words stay
        where they are throughout, also in English, where that state is two rows in its place and one while the line floats."""
        bobs = verdict_as(self, BOB, 2, "채택")
        # a stamp has no zone: the page reads it as its own time, and here it is 25 minutes later
        later = datetime.fromisoformat(self.pins()[bobs]["at"]).replace(tzinfo=ZoneInfo("UTC")) + timedelta(minutes=25)
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                page = self.floating_on_a_small_phone(n_open=1, lang=lang, clock=later)
                words = page.evaluate(WORDS_AT, 2)
                page.locator(WORD % (2, "삭제")).tap()
                self.assertEqual(page.evaluate(OVER_THE_BAR, ".pv-arm"), "whole")
                page.keyboard.press("Escape")
                made = self.press_page(page, 2, "보류")
                page.evaluate(END_CHIPS)
                wait_out_double_press(page)
                page.locator(WORD % (2, "보류")).tap()
                page.wait_for_selector('#doc .pv[data-page="2"] .pv-undo', state="attached")
                settle(page)
                shows = [page.evaluate(OVER_THE_BAR, part) for part in (".pv-undo", ".pv-st", ".pv-au")]
                self.assertEqual(shows, ["whole", "whole", "not drawn"])
                kept = page.locator('#doc .pv[data-page="2"]').evaluate("l=>l.style.getPropertyValue('--pv-t-h')")
                self.assertEqual(kept, {"ko": "44px", "en": "88px"}[lang])  # its state's rows in its place
                self.assertEqual([y for _, y in page.evaluate(WORDS_AT, 2)], [y for _, y in words])
                wait_out_double_press(page)
                page.locator('#doc .pv[data-page="2"] .pv-undo').tap()
                page.wait_for_function("()=>OPEN_ALL.length===2&&!document.querySelector('#doc .pv .pv-undo')")
                self.assertEqual(self.pins()[made]["state"], "open")
                self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page.context.close()

    def test_a_phones_floating_line_keeps_the_undo_beside_who_has_the_verdict_in_hand(self):
        """740 x 360 in English and 320 x 720 in Korean, page 2's line floating with Bob's verdict, its reason and an agent of a
        long name that has it in hand. Alice's verdict over it is taken back: [되돌리기] stands whole over the area's end, in the
        row that says in whose hands the verdict is, and who made it, when and why step out for the two. With them in the row it went
        to the next one, where it is not seen, or left the state 45px. On the narrow phone that name is cut in its one line, not
        the button's word: a button may be as narrow as its press area, and that is less than '되돌리기'. The words stay where they
        are."""
        theirs = verdict_as(self, BOB, 2, "채택", note="the axis ticks every two hours")
        agent = {**AGENT, "Tailscale-User-Name": "Figure Agent on the lab server"}
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % theirs, {}, agent)[0], 200)
        for upright in (False, True):
            with self.subTest(upright=upright):
                if upright:
                    page = self.floating_on_a_small_phone(n_open=1)
                else:
                    page = self.on(
                        "fig",
                        n_open=1,
                        lang="en",
                        viewport={"width": 740, "height": 360},
                        is_mobile=True,
                        has_touch=True,
                    )
                    page.evaluate("setSide(true)")
                    self.float_page_2(page)
                words = page.evaluate(WORDS_AT, 2)
                self.press_page(page, 2, "보류")
                page.evaluate(END_CHIPS)
                wait_out_double_press(page)
                page.locator(WORD % (2, "보류")).tap()
                page.wait_for_selector('#doc .pv[data-page="2"] .pv-undo', state="attached")
                settle(page)
                shows = [page.evaluate(OVER_THE_BAR, part) for part in (".pv-undo", ".pv-au", ".pv-at", ".pv-note")]
                self.assertEqual(shows, ["whole", "not drawn", "not drawn", "not drawn"])
                self.assertIn(page.evaluate(OVER_THE_BAR, ".pv-st"), ("cut",) if upright else ("whole", "cut"))
                self.assertEqual(page.evaluate(WORDS_AT, 2), words)
                page.context.close()

    def test_a_low_screens_floating_line_keeps_its_buttons_whole_beside_a_long_named_agent(self):
        """740 x 360, page 2's line floating with Alice's own verdict, which an agent of a long name has in hand. The row says
        that her next word is being saved beside [판정 취소], and once that one is taken back [되돌리기] stands beside it. The
        name is cut for the room, never a button's word (Korean '판정 취소' lost 10px); the words stay in their row."""
        mine = verdict_as(self, ALICE, 2, "채택")
        agent = {**AGENT, "Tailscale-User-Name": "Figure Agent on the lab server"}
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % mine, {}, agent)[0], 200)
        page = self.on("fig", n_open=1, viewport={"width": 740, "height": 360}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(true)")
        self.float_page_2(page)
        line, rows = '#doc .pv[data-page="2"] ', lambda: [y for _x, y in page.evaluate(WORDS_AT, 2)]
        first = rows()
        self.held = []
        page.locator(WORD % (2, "보류")).tap()
        page.wait_for_selector(line + ".pv-busy", state="attached")
        shows = [page.evaluate(OVER_THE_BAR, part) for part in (".pv-cancel", ".pv-busy", ".pv-st")]
        self.assertEqual((shows, rows()), (["whole", "whole", "cut"], first))
        self.release()
        page.wait_for_selector(line + ".pv-busy", state="detached")
        settle(page)
        page.evaluate(END_CHIPS)
        wait_out_double_press(page)
        page.locator(line + ".pv-cancel").tap()
        page.wait_for_selector(line + ".pv-undo", state="attached")
        settle(page)
        shows = [page.evaluate(OVER_THE_BAR, part) for part in (".pv-cancel", ".pv-undo", ".pv-st")]
        self.assertEqual((shows, rows()), (["whole", "whole", "cut"], first))

    def test_a_font_that_comes_late_leaves_a_floating_lines_words_in_their_place(self):
        """320 x 720, page 2's line floating with Bob's verdict, whose state takes one row. Letters of another width - a web font that
        comes after the line was drawn, stood in for by a wider spacing and the event of a font's load - make it two rows, then
        one again: each time the words stay where they are, and what is not shown of the state is its second row alone. The rows
        were read again at the next scroll only: until then the words stood a row too high, or too low, and who made the verdict
        was not shown though its row was."""
        verdict_as(self, BOB, 2, "채택")
        page = self.floating_on_a_small_phone(n_open=1)
        words = page.evaluate(WORDS_AT, 2)
        for spacing, hidden in (("4px", True), ("", False)):
            with self.subTest(spacing=spacing or "its own"):
                page.evaluate(
                    """spacing=>{document.querySelector('#doc .pv[data-page="2"]').style.letterSpacing=spacing; document.fonts.dispatchEvent(new Event('loading'));}""",
                    spacing,
                )
                settle(page)
                at = page.evaluate(WORDS_AT, 2), page.locator('#doc .pv[data-page="2"] .pv-low').count() > 0
                page.evaluate("stickReadingLine()")  # as the next scroll does
                self.assertEqual(at, (words, hidden))

    def test_a_floating_stacked_line_keeps_its_words_still_on_a_low_screen_too(self):
        """A phone on its side (740 x 360) and a low desktop window (1100 x 500, its pages 440px wide), the panel beside the pages, in
        English: page 2's stacked line floats at the area's end. A word pressed, then another, whose state shows the earlier
        verdict's link too, then a reason saved: the state takes more rows, and the words stay where they were pressed (they went
        up a row or two from under the finger). What the state says first is seen whole over the area's end - so are the sentence of
        삭제 waiting for its second press and a take-back's [되돌리기] -, its later rows are neither seen nor focused, and in its place
        under the page the line shows them all. On touch the pressed word's box, which says how to take the verdict back, stands over the
        words while [판정 취소] is in a row that went under, and only then."""
        at = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),area=document.querySelector('#left'),end=area.getBoundingClientRect().top+area.clientHeight;
          const seen=e=>e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden',box=e=>e.getBoundingClientRect();
          return {words:[...l.querySelectorAll('.vd-b')].map(b=>Math.round(box(b).top)),state:box(l.querySelector('.pv-s')).bottom<=end,rows:Math.round(box(l.querySelector('.pv-t')).height),
            past:[...l.querySelectorAll('button,.pv-ref')].filter(e=>seen(e)&&box(e).top+box(e).height/2>end).map(e=>e.className),link:seen(l.querySelector('.pv-early')||document.createElement('i'))};}"""
        says = """s=>{const e=document.querySelector('#doc .pv[data-page="2"] '+s),area=document.querySelector('#left');
          return !!e&&e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden'&&e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().bottom<=area.getBoundingClientRect().top+area.clientHeight;}"""
        # whether [판정 취소] is seen, and the pressed word's box, called for as a press calls for it
        cancel_and_box = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'); l.classList.add('pv-onshow');
          return ['.pv-cancel','.pv-onhint'].map(s=>{const e=l.querySelector(s); return !!e&&e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden';});}"""
        screens = {
            "phone on its side": ({"viewport": {"width": 740, "height": 360}, "is_mobile": True, "has_touch": True}, 0),
            "low window": ({"viewport": {"width": 1100, "height": 500}}, 440),
        }
        for name, (device, width) in screens.items():
            with self.subTest(screen=name):
                page = self.on("fig", lang="en", **device)
                page.evaluate("setSide(true)")
                if width:
                    page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true;}", width)
                self.float_page_2(page)
                self.assertIn("pv-stack", page.locator('#doc .pv[data-page="2"]').get_attribute("class"))
                first, touch, boxes = page.evaluate(at), device.get("has_touch", False), []
                for key in ("보류", "채택"):
                    self.press_page(page, 2, key)
                    page.evaluate(END_CHIPS)
                    settle(page)
                    got = page.evaluate(at)
                    self.assertEqual((got["words"], got["state"], got["past"]), (first["words"], True, []), (key, got))
                    boxes.append(page.evaluate(cancel_and_box))
                open_reason(page, 2, tap=touch)
                page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason').fill("the axis ticks every two hours")
                page.locator('#doc .pv[data-page="2"] [data-act="pv-reason-save"]').click()
                page.wait_for_function("()=>!document.querySelector('#doc .pv .pv-pop')")
                settle(page)
                got = page.evaluate(at)
                self.assertEqual((got["words"], got["state"], got["past"]), (first["words"], True, []), got)
                self.assertGreater(got["rows"], first["rows"])  # the state did take more rows
                boxes.append(page.evaluate(cancel_and_box))
                self.assertEqual(boxes, [[True, not touch], [True, not touch], [not touch, True]])
                page.locator(WORD % (2, "삭제")).click()
                got = page.evaluate(at)
                self.assertEqual(
                    (got["words"], got["past"], page.evaluate(says, ".pv-arm")), (first["words"], [], True), got
                )
                page.keyboard.press("Escape")
                wait_out_double_press(page)
                page.locator(WORD % (2, "채택")).click()
                page.wait_for_selector('#doc .pv[data-page="2"] .pv-undo', state="attached")
                settle(page)
                got = page.evaluate(at)
                self.assertEqual(
                    (got["words"], got["past"], page.evaluate(says, ".pv-undo")), (first["words"], [], True), got
                )
                wait_out_double_press(page)
                page.locator('#doc .pv[data-page="2"] .pv-undo').click()
                page.wait_for_function("()=>OPEN_ALL.length===2&&!document.querySelector('#doc .pv .pv-undo')")
                settle(page)
                page.evaluate(
                    """()=>{const box=e=>e.getBoundingClientRect(),L=document.querySelector('#left'),line=document.querySelector('#doc .pv[data-page="2"]');
                      L.scrollTop+=box(document.getElementById('p2')).bottom-(box(L).top+L.clientHeight-box(line).height-20);}"""
                )
                settle(page)
                self.assertFalse(page.evaluate(FLOAT, 2)["stuck"])
                self.assertTrue(page.evaluate(at)["link"])
                page.context.close()
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)

    def test_enter_opens_the_reason_again_where_a_floating_line_holds_its_way_to_it_back(self):
        """1100 x 700 with a keyboard, English, pages 380px wide: page 2's stacked line floats with Alice's verdict in the hands of
        an agent with a long name, and [Add reason] is in a row of its state that went under the area's end. Enter opens the
        reason, Esc closes it, and Enter opens it again: the verdict stays. The focus went from the field to the pressed word,
        where the second Enter took the verdict back."""
        mine = verdict_as(self, ALICE, 2, "채택")
        agent = {**AGENT, "Tailscale-User-Name": "Figure Agent on the lab server"}
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % mine, {}, agent)[0], 200)
        page = self.on("fig", n_open=1, lang="en", viewport={"width": 1100, "height": 700})
        page.evaluate("setSide(false)")
        page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true;}", 380)
        self.float_page_2(page)
        line = page.locator('#doc .pv[data-page="2"]')
        self.assertEqual(line.locator(".pv-add").evaluate("e=>getComputedStyle(e).visibility"), "hidden")
        page.locator("#left").focus()
        for _ in range(2):
            page.keyboard.press("Enter")
            line.locator(".pv-pop .pv-reason").wait_for()
            page.keyboard.press("Escape")
            page.wait_for_function("()=>!document.querySelector('#doc .pv .pv-pop')")
            settle(page)
        self.assertEqual(self.pins()[mine]["state"], "open")

    def test_enter_after_a_key_save_opens_the_reason_a_floating_line_holds_back(self):
        """1100 x 460 with a keyboard, pages 300px wide: 보류 on page 2's floating line has the focus as the key 1 saves the word before
        it, of twelve characters, whose [이유 추가] is in a row of the state that went under the area's end. The focus goes to the
        PDF area, and Enter opens the reason: left on 보류, Enter saved a second verdict."""
        long = self.a_long_word()
        page = self.on("fig", viewport={"width": 1100, "height": 460})
        page.evaluate("setSide(false)")
        page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true;}", 300)
        self.float_page_2(page)
        page.locator(WORD % (2, "보류")).focus()
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===1")
        settle(page)
        add = page.locator('#doc .pv[data-page="2"] [data-act="pv-reason-open"]')
        self.assertEqual(add.evaluate("e=>getComputedStyle(e).visibility"), "hidden")
        page.keyboard.press("Enter")
        until(page, "isReasonField(document.activeElement)")
        self.assertEqual([pin["verdict"] for pin in self.pins().values()], [long])

    def test_a_line_keeps_its_form_and_its_words_while_its_reason_is_written(self):
        """1024 x 768 by touch, page 2 read with Alice's 보류, its pages drawn 440 to 536px wide: its reason opened, the line
        drops its figure's name for the typing (body.pv-typing) but stays the one row or the stacked line it was, its words where
        they were across the screen, and so again once the reason is closed. Fitted without the name it no longer had, a stacked
        line became one row: the words went 190px to the right and 55px down as the field opened, and back as it closed."""
        verdict_as(self, ALICE, 2, "보류")
        look = """()=>{const line=document.querySelector('#doc .pv[data-page="2"]');
          return [line.classList.contains('pv-stack'),[...line.querySelectorAll('.vd-b')].map(b=>Math.round(b.getBoundingClientRect().left)),
            line.querySelector('.pv-fig').getClientRects().length>0];}"""
        for lang in ("ko", "en"):
            page = self.on(
                "fig", n_open=1, lang=lang, viewport={"width": 1024, "height": 768}, is_mobile=True, has_touch=True
            )
            forms = set()
            for width in range(440, 537, 24):
                with self.subTest(lang=lang, width=width):
                    page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true;}", width)
                    page.evaluate(SCROLL, [2, "top"])
                    settle(page)
                    rest = page.evaluate(look)
                    forms.add(rest[0])
                    open_reason(page, 2, tap=True)
                    settle(page)
                    written = page.evaluate(look)
                    page.keyboard.press("Escape")
                    settle(page)
                    self.assertEqual((written, page.evaluate(look)), ([*rest[:2], False], rest))
            self.assertEqual(forms, {True, False}, lang)  # the widths reach both forms
            page.context.close()

    def test_a_phone_lines_state_has_no_hole_and_no_loose_dot(self):
        """390 x 844, page 2's line floating and then in its place, with Bob's verdict and its reason, then with Alice's over it,
        then with a reason typed on hers: no row of its state has a hole in it, and no dot stands at the end or the start of a row
        with nothing beyond it. The floating line held [판정 취소] back as 58px of nothing before '이전 1건', and a dot hung after
        'Bob Park 25분 전'."""
        verdict_as(self, BOB, 2, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        page = self.on("fig", n_open=1, **self.SCREENS["phone"])
        page.evaluate("setSide(false)")
        page.evaluate(ZOOM_TALL)

        def flawless(state):
            for place in (self.float_page_2, self.rest_page_2):
                place(page)
                with self.subTest(state=state, place=place.__name__):
                    self.assertEqual(page.evaluate(STATE_FLAWS, 2), [])

        flawless("Bob's with a reason")
        self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        flawless("Alice's over an earlier one")
        open_reason(page, 2, tap=True)
        page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason').press_sequentially("색")
        settle(page)
        with self.subTest(state="a reason being typed"):
            self.assertEqual(page.evaluate(STATE_FLAWS, 2), [])

    def test_a_phone_line_that_starts_or_stops_floating_marks_its_state_anew_at_that_scroll(self):
        """320 x 720, Korean and English, Bob's verdict in a word of seven characters and Alice's over it, then hers taken back.
        One scroll that floats the line brings '이전 1건', and then [되돌리기] with its dot, up into the first row: they are seen
        over the sheet's bar at once, not from the next scroll on. One scroll that puts the line in its place sends [되돌리기] to
        a row of its own, and the dot before it hangs neither at the end of the row above nor before it."""
        verdict_as(self, BOB, 2, self.a_long_word("조건부로채택함"))
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                page = self.floating_on_a_small_phone(n_open=1, lang=lang)
                self.press_page(page, 2, "보류")
                page.evaluate(END_CHIPS)
                self.rest_page_2(page)
                self.float_page_2(page)
                self.assertEqual(page.evaluate(OVER_THE_BAR, ".pv-early"), "whole")
                wait_out_double_press(page)
                page.locator(WORD % (2, "보류")).tap()
                page.wait_for_selector('#doc .pv[data-page="2"] .pv-undo', state="attached")
                settle(page)  # the server's answer drawn: only the scroll moves the line from here on
                for place in (self.rest_page_2, self.float_page_2):
                    place(page)
                    self.assertEqual(page.evaluate(STATE_FLAWS, 2), [], place.__name__)
                self.assertEqual(page.evaluate(OVER_THE_BAR, ".pv-undo"), "whole")
                page.context.close()

    def test_a_phone_line_drawn_again_as_its_reason_is_typed_and_saved_keeps_its_rows_marked(self):
        """320 x 720, Alice's verdict with a reason over Bob's. Letters typed on the reason draw the line in its place again, and
        the dot before [판정 취소], which starts a row there, is still not seen at the end of the row above. Saved with Enter as
        the line floats, it is drawn again while the write is out, and '이전 1건', in the row under the sheet's bar, stays out of
        sight and of the focus order."""
        verdict_as(self, BOB, 2, "채택")
        verdict_as(self, ALICE, 2, "보류", note="축 눈금을 두 시간 간격으로")
        page = self.floating_on_a_small_phone(n_open=2)
        self.rest_page_2(page)
        open_reason(page, 2, tap=True)
        field = page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason')
        field.press_sequentially(" 맞춤")
        settle(page)
        self.assertEqual(page.evaluate(STATE_FLAWS, 2), [])
        self.float_page_2(page)
        out = []
        page.route("**/edit", lambda route: out.append(route))
        field.press("Enter")
        page.wait_for_function("()=>document.querySelector('#doc .pv .pv-pop-st').textContent.includes('저장 중')")
        self.assertEqual(page.evaluate(OVER_THE_BAR, ".pv-early"), "not drawn")
        page.unroute("**/edit")
        for route in out:
            self.route(route)
        page.wait_for_function("()=>!document.querySelector('#doc .pv .pv-pop')")

    def test_no_dot_of_any_state_stands_loose_as_a_line_narrows(self):
        """A stacked line narrowed from 366px to 210px and widened again, 2px at a time, Korean and English, with Bob's verdict and
        its reason on page 1 and Alice's reason and folded draft on page 2: wherever the state wraps, no dot stands alone at a
        row's end or start."""
        verdict_as(self, BOB, 1, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        verdict_as(self, ALICE, 2, "보류", note="축 눈금을 두 시간 간격으로 바꾼 뒤 다시 보기")
        for lang in ("ko", "en"):
            page = self.on("fig", n_open=2, lang=lang, **self.SCREENS["phone"])
            page.evaluate("setSide(false)")
            self.rest_page_2(page)
            self.fold_a_draft_on_page_2(page)
            for n in (1, 2):
                with self.subTest(lang=lang, page=n):
                    flaws = page.evaluate(
                        """([n,flawsOf])=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),of=eval('('+flawsOf+')'),out=[];
                          const widths=Array.from({length:79},(_,i)=>366-2*i);
                          for(const w of [...widths,...widths.reverse()]){l.style.width=w+'px'; fitPageLines([l]); const bad=of(n).filter(x=>x.startsWith('a loose')); if(bad.length)out.push([w,...bad]);}
                          return out;}""",
                        [n, STATE_FLAWS],
                    )
                    self.assertEqual(flaws, [])
            page.context.close()

    def test_a_save_on_a_phone_line_in_its_place_offers_its_undo_there(self):
        """320 x 720, page 2's line in its place, its state in two rows: a save's chip stands on the line with its [되돌리기], in the
        room after the last row, which shows there. Once the line floats that row is under the sheet's bar, and the undo is on
        the status line, never under the bar."""
        page = self.floating_on_a_small_phone()
        self.rest_page_2(page)
        for key in ("보류", "채택"):
            self.press_page(page, 2, key)
        chip = '#doc .pv[data-page="2"]>.nt-chip [data-act="notice-act"]'
        self.assertTrue(page.evaluate(ON_TOP, chip))
        self.float_page_2(page)
        self.assertEqual(page.locator(chip).count(), 0)
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.act&&n.act.label==='되돌리기')"))

    # Where the undo of the save just made can be pressed: 'line' - its chip stands whole on page 2's line, above what covers the PDF
    # area's end -, 'status' - the status line has it -, or what is wrong with it.
    UNDO_AT = """()=>{const area=document.querySelector('#left'),end=area.getBoundingClientRect().top+area.clientHeight-(parseFloat(getComputedStyle(document.body).getPropertyValue('--pv-inset'))||0);
      const chip=document.querySelector('#doc .pv[data-page="2"]>.nt-chip'),status=LINE.some(n=>n.act&&n.act.label==='되돌리기');
      if(!chip)return status?'status':'nowhere'; const box=chip.getBoundingClientRect(),undo=chip.querySelector('[data-act="notice-act"]').getBoundingClientRect();
      if(box.bottom>end+0.5)return 'on the line, '+Math.round(box.bottom-end)+'px past the end of what shows';
      const hit=document.elementFromPoint(undo.left+undo.width/2,undo.top+undo.height/2); return chip.contains(hit)?'line':'covered';}"""

    def test_a_save_on_a_phone_line_whose_state_grows_under_the_bar_keeps_its_undo_in_sight(self):
        """320 x 720, page 2's line in its place, its one-row state ending 6, 12 or 20px over the sheet's bar. A second word
        brings the earlier verdict's link in a row that goes under the bar: the save's chip stands on a row that shows, or the
        status line has the undo - it stood on that last row, neither the confirmation nor [되돌리기] to be seen. Scrolled down
        until its row is under the bar, a chip gives its undo to a row or a line that shows too."""
        for over in (6, 12, 20):
            with self.subTest(over_the_bar=over):
                page = self.floating_on_a_small_phone()
                self.press_page(page, 2, "보류")
                page.evaluate(END_CHIPS)
                self.rest_page_2(page)
                page.evaluate(
                    """over=>{const box=e=>e.getBoundingClientRect(); document.querySelector('#left').scrollTop+=
                      box(document.querySelector('#doc .pv[data-page="2"]')).bottom-(box(document.getElementById('right')).top-over);}""",
                    over,
                )
                settle(page)
                self.assertFalse(page.evaluate(FLOAT, 2)["stuck"])
                self.press_page(page, 2, "채택")
                self.assertIn(page.evaluate(self.UNDO_AT), ("line", "status"))
                page.context.close()
                for made in self.pins():
                    self.call("POST", "/api/pins/%d/drop" % made, {})
        page = self.floating_on_a_small_phone()
        self.rest_page_2(page)
        for key in ("보류", "채택"):
            self.press_page(page, 2, key)
        self.assertEqual(page.evaluate(self.UNDO_AT), "line")
        for _ in range(12):  # 20px at a time, until the line floats
            page.evaluate("document.querySelector('#left').scrollTop-=20")
            settle(page)
            self.assertIn(page.evaluate(self.UNDO_AT), ("line", "status"))
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])

    def test_a_save_at_the_lower_edge_of_a_window_leaves_its_undo_in_sight(self):
        """1100 x 1100, page 2 at 440px wide: page 1 is read, and of page 2's stacked line only the words show at the
        window's end. A word of it saves: its name, its state and the chip's rooms are under that end, so the status line says
        the save and has the undo - nothing on the screen did."""
        page = self.on("fig", viewport={"width": 1100, "height": 1100})
        page.evaluate("setSide(true)")
        page.evaluate(
            """()=>{setScale(440/META.pages[1].pt_w,false); ZOOMED=true; const area=document.querySelector('#left'),words=document.querySelector('#doc .pv[data-page="2"]>.vd-btns');
              area.scrollTop+=words.getBoundingClientRect().bottom-(area.getBoundingClientRect().top+area.clientHeight-4);}"""
        )
        settle(page)
        shown = page.evaluate(
            """()=>{const area=document.querySelector('#left'),end=area.getBoundingClientRect().top+area.clientHeight,line=document.querySelector('#doc .pv[data-page="2"]');
              return [READING_LINE_PAGE,line.classList.contains('pv-stack'),...['.vd-btns','.pv-fig','.pv-t'].map(s=>line.querySelector(':scope>'+s).getBoundingClientRect().bottom<=end)];}"""
        )
        self.assertEqual(shown, [1, True, True, False, False])
        self.press_page(page, 2, "보류")
        self.assertEqual(page.evaluate(self.UNDO_AT), "status")

    def test_a_focus_on_a_floating_phone_lines_later_row_moves_to_what_it_shows(self):
        """320 x 720, a verdict with a reason over an earlier one: the earlier verdict's link has the focus on the line in its
        place; scrolled back until the line floats, the link's row goes under the sheet's bar and the focus goes to the control
        before it, the reason, never to nothing."""
        verdict_as(self, ALICE, 2, "보류")
        verdict_as(self, ALICE, 2, "채택", note="축 눈금을 두 시간 간격으로")
        page = self.floating_on_a_small_phone(n_open=2)
        self.rest_page_2(page)
        page.locator('#doc .pv[data-page="2"] .pv-early').focus()
        self.assertEqual(page.evaluate(FOCUS_AT), [2, "pv-earlier"])
        self.float_page_2(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [2, "pv-reason-open"])

    def test_an_earlier_link_stands_right_under_its_state(self):
        """320 x 720, a line in its place: the earlier verdict's link wrapped to a row of its own stands one row (44px) under the
        state it belongs to - it hung 60px under it, on its way to the next figure - and it and the '#N' link over it each
        still answer a whole 44px."""
        verdict_as(self, ALICE, 1, "보류")
        verdict_as(self, ALICE, 1, "채택")
        page = self.on("fig", n_open=2, **self.SCREENS["small phone"])
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),mid=s=>{const r=l.querySelector(s).getBoundingClientRect(); return (r.top+r.bottom)/2;};
              return Math.round(mid('.pv-early')-mid('.pv-s'));}"""
        )
        self.assertEqual(got, 44)
        self.assertEqual(page.evaluate(MISSES_44, '#doc .pv[data-page="1"] :is(button,.pv-ref)'), [])

    def test_no_dot_stands_loose_where_a_narrow_lines_state_wraps(self):
        """390 x 844, a verdict with a reason, its line narrowed to a page's at a small zoom and widened again: where [판정 취소]
        goes to a row under the reason, the dot between the two is seen neither at the end of the row above nor before [판정
        취소], which starts at the line's edge. Where they share a row the dot stands between them, also after a narrower
        line had it out."""
        verdict_as(self, self.WHO, 1, "채택", note="축 눈금을 두 시간 간격으로 바꾼 뒤 다시 보기")
        page = self.on("fig", n_open=1, **self.SCREENS["phone"])
        rows = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),t=l.querySelector(':scope>.pv-t'),R=e=>e.getBoundingClientRect(),mid=e=>(R(e).top+R(e).bottom)/2,out=[];
              const widths=Array.from({length:79},(_,i)=>366-2*i); // to 210px
              for(const w of [...widths,...widths.reverse()]){l.style.width=w+'px'; fitPageLines([l]);
                const dot=t.querySelector(':scope>.pv-sep.pv-cn'),cancel=t.querySelector('.pv-cancel');
                const before=[...t.querySelectorAll(':scope>*,:scope>*>*')].filter(e=>e.getClientRects().length&&e.compareDocumentPosition(dot)&Node.DOCUMENT_POSITION_FOLLOWING).pop();
                out.push({w,wrapped:mid(cancel)-mid(before)>12,dot:dot.getClientRects().length>0&&getComputedStyle(dot).visibility==='visible',left:Math.round(R(cancel).left-R(t).left)});}
              return out;}"""
        )
        self.assertEqual({row["wrapped"] for row in rows}, {True, False})  # the sweep crosses the wrap
        self.assertEqual([row for row in rows if row["dot"] == row["wrapped"]], [])
        self.assertEqual([row for row in rows if row["wrapped"] and row["left"] > 0], [])

    def test_a_floating_phone_line_zoomed_with_its_page_stands_whole_in_its_place(self):
        """320 x 720, Bob's verdict and its reason on page 2, read at 160px wide with its line floating; then the pages zoomed in,
        where that state takes a row less, and scrolled until the line stands in its place, its end just over the sheet's bar. The
        reason in its second row is seen there. The line kept the height it had at the small zoom, found no room for that and
        went on as it floats, an empty row in the reason's place."""
        verdict_as(self, BOB, 2, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        page = self.on("fig", n_open=1, **self.SCREENS["small phone"])
        page.evaluate("setSide(false)")
        page.evaluate(
            """()=>{setScale(160/META.pages[1].pt_w,false); ZOOMED=true; const L=document.querySelector('#left');
              L.scrollTop+=document.getElementById('p2').getBoundingClientRect().bottom-(L.getBoundingClientRect().top+L.clientHeight-80);}"""
        )
        settle(page)
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])
        small = page.locator('#doc .pv[data-page="2"]').bounding_box()["height"]
        page.evaluate(
            """()=>{setScale(800/META.pages[1].pt_w,false); const L=document.querySelector('#left'),page=document.getElementById('p2').getBoundingClientRect();
              L.scrollTop+=page.top+page.height/2-(L.getBoundingClientRect().top+L.clientHeight/2);}"""  # page 2 read throughout
        )
        settle(page)
        self.assertTrue(page.evaluate(FLOAT, 2)["stuck"])
        self.assertGreater(small, page.locator('#doc .pv[data-page="2"]').bounding_box()["height"] + 12)
        page.evaluate(
            """()=>{const box=e=>e.getBoundingClientRect(),line=document.querySelector('#doc .pv[data-page="2"]');
              document.querySelector('#left').scrollTop+=box(document.getElementById('p2')).bottom-(box(document.getElementById('right')).top-box(line).height-10);}"""
        )
        settle(page)
        self.assertFalse(page.evaluate(FLOAT, 2)["stuck"])
        self.assertIn(page.evaluate(OVER_THE_BAR, ".pv-note"), ("whole", "cut"))

    def test_the_loose_dots_are_marked_to_an_end_whatever_the_stylesheet_hides(self):
        """The rule that takes a dot at a row's start out (.pv-dot-lead) gone from the page's stylesheet: a line narrowed until its
        state wraps is still fitted to an end, its dots read a handful of times. A dot seen where it was marked gone was read
        again for ever, and the page froze."""
        verdict_as(self, self.WHO, 1, "채택", note="축 눈금을 두 시간 간격으로 바꾼 뒤 다시 보기")
        page = self.on("fig", n_open=1, **self.SCREENS["phone"])
        got = page.evaluate(
            """()=>{const line=document.querySelector('#doc .pv[data-page="1"]'),out={dropped:0,lead:0,reads:0};
              for(const sheet of document.styleSheets)for(let i=sheet.cssRules.length-1;i>=0;i--)if((sheet.cssRules[i].selectorText||'').includes('.pv-dot-lead')){sheet.deleteRule(i); out.dropped++;}
              const real=Element.prototype.getClientRects;
              Element.prototype.getClientRects=function(){if(this.matches('.pv-sep')&&++out.reads>5000)throw new Error('the dots are read for ever'); return real.call(this);};
              try{for(let w=366;w>=210;w-=2){line.style.width=w+'px'; fitPageLines([line]); out.lead+=line.querySelectorAll('.pv-dot-lead').length;}}
              finally{Element.prototype.getClientRects=real;}
              return out;}"""
        )
        self.assertEqual(got["dropped"], 1)
        self.assertGreater(got["lead"], 0)  # the sweep has dots that start a row

    def test_a_draft_shown_from_the_status_line_stands_over_a_phones_bar(self):
        """320 x 720: a saved reason and a folded draft beside it on page 2; '초안 있음' wraps to the state's second row. Shown from
        the status line ([보기]) with page 2 read and its line floating, that row under the sheet's bar, and with page 1 in view: the
        line stands in its place whole over the bar, and the mark has the focus - never the saved reason, which opens the popover
        too."""
        verdict_as(self, ALICE, 2, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        page = self.floating_on_a_small_phone(n_open=1)
        self.rest_page_2(page)
        self.fold_a_draft_on_page_2(page)
        for read in (2, 1):
            with self.subTest(page_read=read):
                if read == 2:
                    self.float_page_2(page)
                    self.assertFalse(page.locator('#doc .pv[data-page="2"] .pv-draft').is_visible())
                else:
                    page.evaluate(SCROLL, [1, "top"])
                    settle(page)
                page.evaluate("showDraftLine(2)")
                settle(page)
                self.assertIn("pv-draft", page.evaluate("document.activeElement.className"))
                self.assertEqual(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] .pv-draft'), True)

    def test_a_draft_shown_from_the_status_line_is_whole_where_its_figure_nearly_fills_the_screen(self):
        """320 x 720, the same draft with page 2 zoomed until it and its line are 20px shorter than the PDF area, which is taller than
        what the sheet's bar leaves of it: shown from the status line, the line's end stands over the bar with the mark in the
        focus - not under it, with the two centred."""
        verdict_as(self, ALICE, 2, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        page = self.floating_on_a_small_phone(n_open=1)
        self.rest_page_2(page)
        self.fold_a_draft_on_page_2(page)
        for _ in range(2):  # the wider page's line may take fewer rows: the second zoom goes by the line it has then
            page.evaluate("""()=>{const figure=document.getElementById('p2'),line=figure.closest('.pgw').getBoundingClientRect().height-figure.getBoundingClientRect().height;
              setScale((document.querySelector('#left').clientHeight-20-line)/META.pages[1].pt_h,false);}""")
            settle(page)
        page.evaluate(SCROLL, [1, "top"])
        settle(page)
        page.evaluate("showDraftLine(2)")
        settle(page)
        at = page.evaluate("""()=>{const box=e=>e.getBoundingClientRect(),line=document.querySelector('#doc .pv[data-page="2"]');
          return {spare:document.querySelector('#left').clientHeight-box(line.closest('.pgw')).height,end:box(line).bottom,bar:box(document.getElementById('right')).top,
            focus:document.activeElement.className};}""")
        self.assertAlmostEqual(at["spare"], 20, delta=2)
        self.assertLessEqual(at["end"], at["bar"] + 0.5, at)
        self.assertIn("pv-draft", at["focus"])

    def test_a_reason_closed_on_a_floating_phone_line_leaves_the_focus_where_enter_opens_it_again(self):
        """320 x 720, English, a word of twelve characters: [Add reason] wraps to the state's second row. Its reason opened from
        the line in its place and closed by Esc once the line floats, that row is under the sheet's bar: the focus goes to the
        PDF area, where Enter opens the reason again - never to nothing, nor to the pressed word, whose Enter takes the verdict
        back."""
        long = self.a_long_word()
        page = self.floating_on_a_small_phone(lang="en")
        self.press_page(page, 2, long)
        page.evaluate(END_CHIPS)
        self.rest_page_2(page)
        self.assertTrue(page.locator('#doc .pv[data-page="2"] .pv-add').is_visible())
        open_reason(page, 2, tap=True)
        self.float_page_2(page)
        page.keyboard.press("Escape")
        settle(page)
        self.assertFalse(
            page.locator('#doc .pv[data-page="2"] .pv-add').is_visible(), "[Add reason] stands in the first row"
        )
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Enter")
        until(page, "isReasonField(document.activeElement)")
        self.assertEqual([pin["state"] for pin in self.pins().values()], ["open"])

    def test_a_save_on_a_floating_phone_line_puts_no_chip_under_the_bar(self):
        """320 x 720, English, a word of twelve characters saved on the floating line: [Add reason] wraps to the state's second row,
        under the sheet's bar. The save's chip never goes to the room on that row, where its [Undo] could not be seen: the
        status line has the undo, as on a phone whose state takes one row."""
        long = self.a_long_word()
        page = self.floating_on_a_small_phone(lang="en")
        self.press_page(page, 2, long)
        self.assertFalse(
            page.locator('#doc .pv[data-page="2"] .pv-add').is_visible(), "[Add reason] stands in the first row"
        )
        under = """()=>{const bar=document.getElementById('right').getBoundingClientRect().top;
          return [...document.querySelectorAll('#doc .pv>.nt-chip')].filter(c=>c.getBoundingClientRect().bottom>bar).length;}"""
        self.assertEqual(page.evaluate(under), 0)
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.act&&n.act.label==='되돌리기')"))

    def test_the_chip_of_a_save_on_a_floating_phone_line_covers_nothing_of_the_line_as_it_settles(self):
        """390 x 844, Korean and English: 보류 saved on page 2's floating line, which holds [판정 취소] back, then the page scrolled on
        24px at a time until the line stands in its place and [판정 취소] is there again. The save's chip never lies over a part
        of the line: in the room [판정 취소] had left, it covered it and took its press."""
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                page = self.on("fig", lang=lang, **self.SCREENS["phone"])
                page.evaluate("setSide(false)")
                page.evaluate(ZOOM_TALL)
                self.float_page_2(page)
                self.press_page(page, 2, "보류")
                self.assertEqual(page.evaluate(OVER_THE_BAR, ".pv-cancel"), "not drawn")
                for _ in range(60):
                    self.assertEqual(page.evaluate(CHIP_COVERS), [])
                    if not page.evaluate(FLOAT, 2)["stuck"]:
                        break
                    page.evaluate("document.querySelector('#left').scrollTop+=24")
                    settle(page)
                self.assertEqual(page.evaluate(OVER_THE_BAR, ".pv-cancel"), "whole")
                self.assertIn(page.evaluate(self.UNDO_AT), ("line", "status"))
                page.context.close()
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)

    def test_a_failed_save_is_said_next_to_the_words_and_moves_none_of_them(self):
        """A save that fails, on a small phone's stacked line over a state in two rows and on a tablet's row, floating and in
        its place under the page: the line says so next to the words, over the sheet's bar, and the words stay where they
        were, so a second tap at the same spot saves the word. A floating line is held by its bottom, so there it stands over
        the words - under them it lifted them by its row, and the second tap went between them and it -; in its place the line
        is held by its top, and it stands under them."""
        verdict_as(self, ALICE, 2, "보류")
        verdict_as(self, ALICE, 2, "채택")
        at = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),R=s=>l.querySelector(s).getBoundingClientRect(),w=R('.vd-btns');
          return {words:[w.left,w.top,w.right,w.bottom].map(Math.round),err:[R('.pv-err').top,R('.pv-err').bottom].map(Math.round),
            bar:Math.round(document.getElementById('right').getBoundingClientRect().top)};}"""
        for name in ("small phone", "tablet"):
            for floats in (True, False):
                with self.subTest(device=name, floats=floats):
                    page = self.on("fig", n_open=2, **self.SCREENS[name])
                    page.evaluate("setSide(false)")
                    page.evaluate(ZOOM_TALL)
                    self.float_page_2(page)
                    if not floats:
                        self.rest_page_2(page)
                    was = page.evaluate(at)["words"]
                    box = page.locator(WORD % (2, "보류")).bounding_box()
                    spot = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
                    self.fail_pin = 1
                    page.touchscreen.tap(*spot)
                    page.wait_for_selector('#doc .pv[data-page="2"] .pv-err:not([hidden])')
                    settle(page)
                    got = page.evaluate(at)
                    self.assertEqual(got["words"], was, got)
                    self.assertLessEqual(got["err"][1], got["bar"], got)
                    if floats:
                        self.assertLessEqual(got["err"][1], got["words"][1], got)
                    else:  # right under them, before the line's name and state
                        self.assertGreaterEqual(got["err"][0], got["words"][3], got)
                        self.assertLessEqual(got["err"][0], got["words"][3] + 12, got)
                    page.touchscreen.tap(*spot)
                    page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===3")
                    made = max(self.pins())
                    self.assertEqual(self.pins()[made]["verdict"], "보류")
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                    page.context.close()

    def test_a_failed_saves_row_moves_no_word_wherever_the_line_stands(self):
        """The row of a failed save stands under the words where the line has room for it, and over them where it floats or has
        less than that left under it. So the words are where they would be without it at every place of the page's end - as
        the save fails, as the pages scroll on and back with the row standing, and as it goes with the next press. In its
        place with a few px left under it the line floated because of its own row, and its words went down by up to 18px. A
        line in one row on touch is as tall as its buttons (44px) with the 36px words in the middle: over a second row they
        went up 4px, as the first was then no taller than they are."""
        tablet = {"viewport": {"width": 1024, "height": 768}, "is_mobile": True, "has_touch": True}
        screens = (
            ("desktop", {"viewport": {"width": 1100, "height": 500}}, False),
            ("small phone", self.SCREENS["small phone"], True),
            ("tablet", tablet, False),
        )
        at = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),L=document.querySelector('#left'),e=l.querySelector('.pv-err:not([hidden])'),R=x=>x.getBoundingClientRect(),
          inset=parseFloat(getComputedStyle(document.body).getPropertyValue('--pv-inset'))||0;
          return {words:Math.round(R(l.querySelector('.vd-btns')).top*2)/2, next:Math.round(R(l).bottom*2)/2, err:e&&[R(e).top,R(e).bottom], end:R(L).top+L.clientHeight-inset};}"""
        for name, device, stacks in screens:
            page = self.on("fig", **device)
            page.evaluate("setSide(false)")
            page.evaluate(ZOOM_TALL)
            settle(page)
            stacked, height = page.evaluate(
                "()=>{const l=document.querySelector('#doc .pv[data-page=\"2\"]'); return [l.classList.contains('pv-stack'),l.getBoundingClientRect().height];}"
            )
            self.assertEqual(stacked, stacks, name)
            places = range(-24, 64, 4)

            def stand(left, page=page, height=height):
                """The line's place ends `left` px over the lowest a floating line's does; what `at` reads there."""
                page.evaluate(STAND, [2, left, height])
                settle(page)
                return page.evaluate(at)

            bare = {left: stand(left)["words"] for left in places}
            self.assertGreater(len(set(bare.values())), 10, bare)  # the line floats, then goes with its page
            for fails_at in (-24, 4, 12, 20, 32, 60):
                with self.subTest(screen=name, left=fails_at):
                    stand(fails_at)
                    self.fail_pin = 1
                    page.locator(WORD % (2, "보류")).dispatch_event("click")
                    page.wait_for_selector('#doc .pv[data-page="2"] .pv-err:not([hidden])')
                    settle(page)
                    got = page.evaluate(at)
                    self.assertEqual(got["words"], bare[fails_at], got)
                    self.assertLessEqual(got["err"][1], got["end"], got)  # it is seen
                    said = {left: stand(left) for left in (*places, *reversed(places))}
                    self.assertEqual({left: row["words"] for left, row in said.items()}, bare)
                    self.assertGreater(said[60]["err"][0], said[60]["words"], said[60])  # room for it: under the words
                    self.assertLess(said[-24]["err"][1], said[-24]["words"], said[-24])
                    stand(fails_at)
                    page.evaluate("()=>{LINE_SAVE_ERROR.clear(); drawPageVerdicts();}")
                    self.assertEqual(page.evaluate(at)["words"], bare[fails_at])
            page.context.close()

    def test_a_stacked_lines_name_stands_clear_of_a_state_with_no_button_in_its_first_row(self):
        """320 x 720: Bob's verdict with a long reason over Alice's earlier one. The first row of the state holds words only and
        the link wraps under it; the row stands as low under the line's name as one with a button, never under the name's own
        words."""
        verdict_as(self, ALICE, 1, "보류")
        verdict_as(self, BOB, 1, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        page = self.on("fig", n_open=2, **self.SCREENS["small phone"])
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),R=s=>l.querySelector(s).getBoundingClientRect();
              return {name:R('.pv-fig-id').bottom,state:R('.pv-s').top,wraps:R('.pv-early').top>=R('.pv-s').bottom};}"""
        )
        self.assertTrue(got["wraps"], got)
        self.assertGreaterEqual(got["state"], got["name"], got)

    def test_a_waiting_confirm_word_moves_no_page(self):
        """320 x 720, a line in its place with a reason and an earlier verdict, its state in two rows: 삭제 waiting for its second
        press takes the reason and the links out for its sentence, and the line keeps its height - neither its words nor the
        next page move."""
        verdict_as(self, ALICE, 1, "보류")
        verdict_as(self, ALICE, 1, "채택", note="두 계통의 색을 바꾼 판으로 쓴다")
        page = self.on("fig", n_open=2, **self.SCREENS["small phone"])
        at = """()=>[...document.querySelectorAll('#doc .pv[data-page="1"] .vd-b')].map(b=>Math.round(b.getBoundingClientRect().top)).concat(Math.round(document.getElementById('p2').getBoundingClientRect().top))"""
        rest = page.evaluate(at)
        page.locator(WORD % (1, "삭제")).tap()
        self.assertEqual(page.evaluate(at), rest)
        self.assertTrue(page.evaluate("()=>!!document.querySelector('#doc .pv[data-page=\"1\"] .pv-arm')"))

    def test_every_line_names_its_figure_and_only_the_reading_one_loudly(self):
        """Desktop and tablet, a line in a row: the reading page's names its figure with its title, bold in the text colour, the
        next page's by its identifier alone in the line's muted text - a line of buttons between two figures says whose it is."""
        look = """n=>{const f=document.querySelector('#doc .pv[data-page="'+n+'"] .pv-fig-id'),c=getComputedStyle(f);
          return [f.getClientRects().length>0&&c.visibility!=='hidden',f.closest('.pv-fig').textContent,c.fontWeight,
            c.color===getComputedStyle(f.closest('.pv')).color];}"""
        for name in ("desktop", "tablet"):
            with self.subTest(screen=name):
                page = self.on("fig", **self.SCREENS[name])
                self.assertEqual(page.evaluate("READING_LINE_PAGE"), 1)
                self.assertFalse(page.evaluate(BETWEEN, 1)["stack"])
                self.assertEqual(page.evaluate(look, 1), [True, "1쪽 · Deployment calendar", "600", False])
                self.assertEqual(page.evaluate(look, 2), [True, "2쪽", "400", True])

    def test_a_page_its_line_names_wears_no_number_over_its_figure(self):
        """A page whose line names it ('1쪽 · …') shows no number badge: in the page's corner it lay over the figure's own title.
        The manuscript, which has no such lines, keeps its numbers."""
        shown = "()=>[...document.querySelectorAll('#doc .pg .no')].map(e=>e.getClientRects().length>0)"
        for name in ("desktop", "phone"):
            with self.subTest(screen=name):
                page = self.on("fig", **self.SCREENS[name])
                self.assertEqual(set(page.evaluate(shown)), {False})
                self.assertEqual(set(self.on("ms", **self.SCREENS[name]).evaluate(shown)), {True})


# In how many rows page n's words stand, on their line or in the panel, and on how many lines the one that waits for its second
# press says so ('삭제 확정').
WAITING = """n => {const l = document.querySelector('#doc .pv[data-page="' + n + '"]'), label = document.createRange(), rows = rects => new Set([...rects].map(r => Math.round(r.top))).size;
  label.selectNodeContents(l.querySelector('.vd-arm')); return [rows([...l.querySelectorAll('.vd-b')].map(b => b.getBoundingClientRect())), rows(label.getClientRects())];}"""
# How page n's words stand on their line: in how many rows, and how many px the last reaches past the line's end.
WORDS_ROW = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),b=[...l.querySelectorAll('.vd-b')].map(e=>e.getBoundingClientRect());
  return {rows:new Set(b.map(r=>Math.round(r.top))).size,past:Math.round(Math.max(...b.map(r=>r.right))-l.getBoundingClientRect().right)};}"""


class PressesLandWhereAimed(VerdictBase):
    """A press does what the word under the finger says: a hurried second one undoes nothing, a control stands in one place
    whichever page is read, and the box over the words never speaks for another word than the one it explains."""

    PHONE = LineBelongsToItsPage.SCREENS["phone"]

    def test_a_second_press_right_after_the_save_keeps_the_verdict(self):
        """채택 pressed twice by finger and by key, the second as soon as the save is in: the verdict stays (the second press took
        it back, and a hurried double tap ended at '판정 없음'). The page's clock goes on only as the test runs it, so the
        second press comes within 10 ms of the save's end however slow the machine is. Another word still saves at once,
        and a press of the pressed word past that time takes its verdict back."""
        for how, n, device in (("tap", 2, self.PHONE), ("key", 1, {})):
            with self.subTest(how=how):
                have = len(self.pins())
                page = self.on("fig", n_open=have, clock=clock_now(), **device)
                word = page.locator(WORD % (n, "채택"))
                clock_still(page)
                word.tap() if how == "tap" else page.keyboard.press("1")
                self.run_until_saved(page, have + 1)
                word.tap() if how == "tap" else page.keyboard.press("1")
                self.assertEqual(page.evaluate("[OPEN_ALL.length,SAVING_LINES.size]"), [have + 1, 0])
                self.assertEqual(page.evaluate(PRESSED, n)[0], "true")
                page.clock.resume()
                self.press_page(page, n, "보류")
                wait_out_double_press(page)
                page.locator(WORD % (n, "보류")).click()
                page.wait_for_function("n=>OPEN_ALL.length===n", arg=have + 1)
                self.assertEqual(page.evaluate(PRESSED, n)[0], "true")  # the earlier 채택 is the page's again

    def test_the_word_just_saved_waits_eight_tenths_of_a_second(self):
        """The key 1 saves 채택, on the page's stopped clock: 0.7 s after the save's end the same key still leaves the verdict, and
        0.9 s after it the key takes it back - the wait is as long as [판정 취소]'s own (CANCEL_HOLD_MS), and a press past it
        means what it says."""
        page = self.on("fig", clock=clock_now())
        clock_still(page)
        page.keyboard.press("1")
        self.run_until_saved(page, 1)
        for more, at, pressed in ((700, "0.7 s", "true"), (200, "0.9 s", "false")):
            page.clock.run_for(more)
            page.keyboard.press("1")
            with self.subTest(after=at):
                self.assertEqual(page.evaluate(PRESSED, 1)[0], pressed)

    def test_a_second_press_right_after_a_take_back_leaves_it_taken_back(self):
        """[판정 취소] pressed by finger and by key, and pressed again on the [되돌리기] the take-back brings to that place, as soon as
        it is there and 0.7 s later: the verdict stays taken back and the offer stays (the second press of a hurried double tap
        brought the verdict back, as if nothing had been pressed). 0.9 s after it came, a press brings the verdict back. The
        page's clock goes on only as the test runs it."""
        for how, n, device in (("tap", 2, self.PHONE), ("key", 1, {})):
            with self.subTest(how=how):
                have = len(self.pins())
                page = self.on("fig", n_open=have, clock=clock_now(), **device)
                self.press_page(page, n, "채택")
                page.evaluate(END_CHIPS)
                settle(page)
                cancel, undo = page.locator(CANCEL % n), page.locator('#doc .pv[data-page="%d"] .pv-undo' % n)
                clock_still(page)
                if how == "tap":
                    cancel.tap()
                else:
                    cancel.focus()
                    page.keyboard.press("Enter")
                self.run_until_saved(page, have)
                undo.wait_for()
                for more, offers in ((0, 1), (700, 1), (200, 0)):
                    page.clock.run_for(more)
                    undo.tap() if how == "tap" else page.keyboard.press("Enter")
                    self.assertEqual(page.evaluate("LINE_UNDO_OFFERS.size"), offers, more)
                page.clock.resume()
                page.wait_for_function("n=>OPEN_ALL.length===n", arg=have + 1)

    def test_a_second_press_right_after_the_undo_leaves_the_verdict_back(self):
        """채택 over an earlier 보류 of one's own, taken back, and the line's [되돌리기] tapped twice at one spot. A [판정 취소] comes to
        that spot - the earlier verdict's while the request is out, then the one's brought back - and the second tap took that
        verdict: now it waits until 0.8 s after the answer, as after a take-back. While the request is out, right after its
        answer and 0.7 s later the tap changes nothing, and 0.9 s after it the tap does what it says. The page's clock goes
        on only as the test runs it."""
        there = (
            "([x,y])=>{const b=document.elementFromPoint(x,y).closest('.pv-cancel'); return b&&Number(b.dataset.ref);}"
        )
        asked = []
        for screen in ("phone", "tablet"):
            with self.subTest(screen=screen):
                earlier = verdict_as(self, ALICE, 1, "보류")
                page = self.on("fig", n_open=1, clock=clock_now(), **LineBelongsToItsPage.SCREENS[screen])
                made = self.press_page(page, 1, "채택")
                page.evaluate(END_CHIPS)
                settle(page)
                clock_still(page)
                page.locator(CANCEL % 1).tap()
                self.run_until_saved(page, 1)
                undo = page.locator('#doc .pv[data-page="1"] .pv-undo')
                undo.wait_for()
                page.clock.run_for(900)
                box = undo.bounding_box()
                spot = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
                asked.clear()
                page.route("**/restore", lambda route: asked.append(route))
                page.touchscreen.tap(*spot)
                while not asked:
                    page.wait_for_timeout(20)
                self.assertEqual(page.evaluate(there, spot), earlier)
                page.touchscreen.tap(*spot)
                self.assertEqual(page.evaluate("OPEN_ALL.length"), 1, "while the request is out")
                self.route(asked[0])
                self.run_until_saved(page, 2)
                for more, opens in ((0, 2), (700, 2), (200, 1)):
                    page.clock.run_for(more)
                    self.assertEqual(page.evaluate(there, spot), made, more)
                    page.touchscreen.tap(*spot)
                    self.assertEqual(page.evaluate("OPEN_ALL.length"), opens, more)
                page.clock.resume()
                page.context.close()
                self.call("POST", "/api/pins/%d/drop" % earlier, {})

    def test_enter_right_after_a_key_took_the_verdict_back_brings_it_back(self):
        """The key 1 on the saved 채택 takes it back, and the focus is on the [되돌리기] the line offers: Enter at once, on the page's
        stopped clock, brings the verdict back. Only the second press of [판정 취소], which lands in its place, waits (above);
        another key is a press of its own."""
        page = self.on("fig", clock=clock_now())
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        wait_out_double_press(page)
        clock_still(page)
        page.keyboard.press("1")
        self.run_until_saved(page, 0)
        until(page, "document.activeElement.matches('.pv-undo')")
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("LINE_UNDO_OFFERS.size"), 0)
        page.clock.resume()
        page.wait_for_function("OPEN_ALL.length===1")

    def test_the_cancel_stands_in_one_place_whichever_page_is_read(self):
        """390 x 844: Alice's verdict without a reason on page 1, its line under its page while page 2 is read, then - the pages
        zoomed - while page 1 is. [이유 추가] and [판정 취소] stand at the same spots in both: held back until the page was
        read, [이유 추가] came in where [판정 취소] had stood. On the line that is not read it opens that page's reason."""
        verdict_as(self, ALICE, 1, "채택")
        page = self.on("fig", n_open=1, **self.PHONE)
        page.evaluate("setSide(false)")
        settle(page)
        at = """()=>['.pv-add','.pv-cancel'].map(s=>{const e=document.querySelector('#doc .pv[data-page="1"] '+s);
          return e&&e.getClientRects().length?Math.round(e.getBoundingClientRect().left):null;})"""
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
        unread = page.evaluate(at)
        self.assertNotIn(None, unread)
        page.locator('#doc .pv[data-page="1"] .pv-add').tap()
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.press("Escape")
        settle(page)
        page.evaluate(ZOOM_TALL)
        settle(page)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 1)
        self.assertEqual(page.evaluate(at), unread)

    def test_the_pressed_words_box_steps_aside(self):
        """'지금 채택 판정 · 다시 누르면 판정 취소' over the words: shown right after the save with a mouse. While 삭제 waits for its
        second press it goes, with the mouse over 채택 too - '다시 누르면' over '삭제 확정' read as that word's -, and is back
        when 삭제 is let go. On touch it lies over the figure's corner, so it stays away while the line offers [판정 취소]
        itself."""
        box = """n=>{const h=document.querySelector('#doc .pv[data-page="'+n+'"] .pv-onhint'); return !!h&&getComputedStyle(h).display!=='none';}"""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        self.assertTrue(page.evaluate(box, 1))
        page.locator(WORD % (1, "삭제")).click()
        self.assertFalse(page.evaluate(box, 1))
        page.locator(WORD % (1, "채택")).hover()
        self.assertFalse(page.evaluate(box, 1), "under the mouse")
        page.keyboard.press("Escape")
        self.assertTrue(page.evaluate(box, 1))
        phone = self.on("fig", n_open=1, **self.PHONE)
        self.press_page(phone, 2, "채택")
        self.assertTrue(phone.locator('#doc .pv[data-page="2"] .pv-cancel').is_visible())
        self.assertFalse(phone.evaluate(box, 2))

    def test_a_press_on_someone_elses_word_says_why_it_stays_over_that_word(self):
        """Bob's 채택 on page 1, pressed by Alice on a phone: the box over the words says it is someone else's and stays - the status
        line that says it too is folded in the sheet's bar, far from the finger."""
        verdict_as(self, BOB, 1, "채택")
        page = self.on("fig", n_open=1, **self.PHONE)
        page.locator(WORD % (1, "채택")).tap()
        settle(page)
        box = page.locator('#doc .pv[data-page="1"] .pv-onhint')
        self.assertTrue(box.is_visible())
        self.assertEqual(box.text_content(), "지금 채택 판정 · 다른 사람의 판정이라 그대로 둡니다")

    def test_a_waiting_confirm_word_leaves_its_row_to_its_sentence(self):
        """A 620px row with a reason and an earlier verdict, in Korean and English: while 삭제 waits, its line says the state and
        how long it waits, whole; the reason and the links step out of the row (cut to slivers, they ran into the sentence).
        They are back when the wait ends, and a focus on one of them is not lost."""
        verdict_as(self, ALICE, 1, "보류")
        verdict_as(self, ALICE, 1, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
        shown = """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),a=l.querySelector('.pv-arm'),v=s=>{const e=l.querySelector(s); return !!e&&e.getClientRects().length>0;};
          return {stack:l.classList.contains('pv-stack'),whole:a?a.scrollWidth<=a.clientWidth:null,note:v('.pv-note'),early:v('.pv-early'),cancel:v('.pv-cancel')};}"""
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                page = self.on("fig", n_open=2, lang=lang)
                page.evaluate("setScale(620/META.pages[0].pt_w,false); ZOOMED=true")
                settle(page)
                page.locator('#doc .pv[data-page="1"] .pv-note').focus()
                page.keyboard.press("3")
                got = page.evaluate(shown)
                self.assertEqual(got, {"stack": False, "whole": True, "note": False, "early": False, "cancel": False})
                self.assertEqual(row_overlaps(page.evaluate(ROW_PARTS, 1)), [])
                self.assertEqual(page.evaluate(FOCUS_AT)[0], 1)
                page.keyboard.press("Escape")
                settle(page)
                got = page.evaluate(shown)
                self.assertEqual((got["note"], got["early"], got["cancel"]), (True, True, True), got)
                page.context.close()

    def test_a_waiting_confirm_word_leaves_the_verdict_and_its_sentence_alone_whatever_else_there_is(self):
        """A desktop row with each thing a line can say beside its verdict - that it waits, a way to add a reason, [판정 취소], the
        earlier verdicts; a save that is out; a take-back's [되돌리기]; whose it is and since when, in an agent's hands, with a
        reason. While 삭제 waits every one of them steps out, its dot with it, and it is back after. The rule names the parts it
        takes out one by one: a part it does not name stays beside the sentence, fails here."""
        verdict_as(self, ALICE, 1, "보류")
        verdict_as(self, ALICE, 1, "채택")
        page = self.on("fig", n_open=2)

        def steps_out(when, says):
            """The row says `says`, only the verdict and the sentence once 삭제 is pressed, and `says` again after Escape."""
            seen = []
            for press in (None, page.locator(WORD % (1, "삭제")).click, lambda: page.keyboard.press("Escape")):
                if press:
                    press()
                seen.append(row_says(page.evaluate(ROW_PARTS, 1)))
            with self.subTest(when=when):
                self.assertEqual(seen, [says, "s arm", says])

        steps_out("one's own over an earlier one", "s · wait · add · cancel · early")
        self.held = []
        page.locator(WORD % (1, "보류")).click()
        page.wait_for_function("SAVING_LINES.size===1")
        steps_out("a save out", "s · wait · add busy · cancel")
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===3")
        settle(page)
        page.locator('#doc .pv[data-page="1"] .pv-cancel').click()
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-undo')
        settle(page)
        steps_out("one taken back", "s · wait · cancel · undo · early")
        bobs = verdict_as(self, BOB, 1, "채택", note="두 계통의 색을 바꾼 판")
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % bobs, {}, AGENT)[0], 200)
        page.evaluate("()=>LINE_UNDO_OFFERS.clear()")
        self.reload(page)
        steps_out("another's, in an agent's hands", "s · st · au at · note · early")

    def test_a_screen_turned_while_a_confirm_word_waits_fits_the_line_to_its_new_width(self):
        """A phone and a folded cover on their side, 삭제 pressed once, then held upright: the line stands in rows as every line
        does there, its state and the sentence that says how long 삭제 waits whole, and the word still waits. A line keeps its
        rows between the two presses, and that kept it in one row on a screen half as wide, both cut to a few letters. The
        page's clock goes on only as the test runs it."""
        at = """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),t=l.querySelector('.pv-t'),parts=[...t.children].filter(e=>e.getClientRects().length);
          return {waits:!!ARMED_VERDICT, rows:l.classList.contains('pv-stack'), says:parts.some(e=>e.matches('.pv-arm')),
            cut:[t,...parts].filter(e=>e.scrollWidth>e.clientWidth+1&&getComputedStyle(e).display!=='inline').map(e=>e.className)};}"""
        for wide, tall in ((844, 390), (882, 344)):
            with self.subTest(turned="%d x %d" % (wide, tall)):
                page = self.on(
                    "fig", clock=clock_now(), viewport={"width": wide, "height": tall}, is_mobile=True, has_touch=True
                )
                clock_still(page)
                page.locator(WORD % (1, "삭제")).tap()
                page.clock.run_for(50)
                self.assertEqual(page.evaluate(at), {"waits": True, "rows": False, "says": True, "cut": []})
                # the width is there before the event the page fits its lines at, and its frames run only on the clock
                page.evaluate("()=>addEventListener('resize',()=>{window.__turned=innerWidth;})")
                page.set_viewport_size({"width": tall, "height": wide})
                until(page, "window.__turned===%d" % tall)
                page.clock.run_for(600)
                self.assertEqual(page.evaluate(at), {"waits": True, "rows": True, "says": True, "cut": []})
                page.context.close()

    def test_no_press_turns_a_row_into_rows_where_it_just_fits(self):
        """768 x 1024 in Korean and 673 x 841 in English, on touch: a line as narrow as one row allows while it says '판정 없음'.
        A verdict, two more over it, 삭제 waiting for its second press, [판정 취소] and its [되돌리기], a reason and its draft, and
        Bob's verdict in an agent's hands leave it one row as tall as it was, with nothing of its state cut away or over another
        part, and each word under the spot it was pressed at. The third verdict made rows of it, and the next tap at the same spot
        met another word. What the row does not hold steps out whole, its dot with it: '처리 대기' first, so the earlier link can
        be a target as wide as its words, then when a verdict was made and who has it, then the reason's words and that link's,
        and last the reason's icons, beside '초안 있음', which says there is one; '처리 중' and the name of who made the verdict
        stay. What gives way last: the end of the sentence that says how long 삭제 waits - its longer label pushes the other two
        words aside then, itself staying where it is."""
        for n, screen, lang, made in (
            (1, "tablet", "ko", "s · au at · note · early"),
            (2, "folded open", "en", "s · au · note · early"),
        ):
            with self.subTest(screen=screen, lang=lang):
                have = len(self.pins())
                page = self.on("fig", n_open=have, lang=lang, **LineBelongsToItsPage.SCREENS[screen])
                page.evaluate("setSide(false)")
                bar = page.evaluate(BAR, n)
                page.evaluate(
                    """n=>{const L=document.querySelector('#left'); L.scrollTop+=document.querySelector('#doc .pv[data-page="'+n+'"]').getBoundingClientRect().top-(L.getBoundingClientRect().top+400);}""",
                    n,
                )
                settle(page)
                spots = page.evaluate(WORDS_AT, n)
                tall = page.evaluate(ROW_PARTS, n)["h"]

                def holds(
                    when, says, cut=(), aimed=("채택", "보류", "삭제"), page=page, n=n, bar=bar, spots=spots, tall=tall
                ):
                    settle(page)
                    row = page.evaluate(ROW_PARTS, n)
                    under = page.evaluate(
                        "spots=>spots.map(([x,y])=>{const b=document.elementFromPoint(x,y); return b&&b.closest('button')?b.closest('button').dataset.key:null;})",
                        spots,
                    )
                    with self.subTest(when=when, bar=bar):
                        self.assertEqual((row["stack"], row["h"]), (False, tall), row)
                        self.assertEqual(row_overlaps(row), [], row)
                        self.assertEqual([part for part in row_clipped(row) if part[0] not in cut], [], row)
                        self.assertEqual(under[-len(aimed) :], list(aimed), row)
                        self.assertEqual(row_says(row), says, row)
                    return row

                holds("no verdict", "s")
                over_one = "s · add · cancel · early"
                for key, says in (("보류", "s · wait · add · cancel"), ("채택", over_one), ("보류", over_one)):
                    self.press_page(page, n, key)
                    page.evaluate(END_CHIPS)
                    holds("saved " + key, says)
                page.locator(WORD % (n, "삭제")).tap()
                holds("삭제 waits", "s arm", cut=("pv-arm",), aimed=("삭제",))
                said = page.locator('#doc .pv[data-page="%d"] .pv-arm' % n).evaluate("e=>e.clientWidth/e.scrollWidth")
                self.assertGreater(said, 0.9)
                page.keyboard.press("Escape")
                page.locator('#doc .pv[data-page="%d"] .pv-cancel' % n).tap()
                page.wait_for_selector('#doc .pv[data-page="%d"] .pv-undo' % n)
                row = holds("taken back", "s · cancel · undo · early")
                self.assertEqual([part["cut"] for part in row["parts"] if "pv-early" in part["c"]], [False], row)
                wait_out_double_press(page)
                page.locator('#doc .pv[data-page="%d"] .pv-undo' % n).tap()
                page.wait_for_function(
                    "n=>OPEN_ALL.length===n&&!document.querySelector('#doc .pv .pv-undo')", arg=have + 3
                )
                holds("brought back", over_one)
                open_reason(page, n, tap=True)
                page.locator('#doc .pv[data-page="%d"] .pv-pop .pv-reason' % n).fill("아직 다 쓰지 않은 이유")
                page.locator('#doc .pv[data-page="%d"] [data-act="pv-reason-fold"]' % n).tap()
                holds("a draft kept", "s · draft · cancel · early")
                mine = max(self.pins())
                reason = {"note": "축 눈금을 두 시간 간격으로", "base_rev": self.pins()[mine]["rev"]}
                self.assertEqual(self.call("POST", "/api/pins/%d/edit" % mine, reason)[0], 200)
                self.assertEqual(self.call("POST", "/api/pins/%d/claim" % mine, {}, AGENT)[0], 200)
                self.reload(page)
                holds("a draft beside a reason, in an agent's hands", "s · st · draft · cancel")
                bobs = verdict_as(self, BOB, n, "채택", note="두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다")
                self.reload(page)
                holds("Bob's verdict", made)
                self.assertEqual(self.call("POST", "/api/pins/%d/claim" % bobs, {}, AGENT)[0], 200)
                self.reload(page)
                holds("in an agent's hands", "s · st · au · note · early")
                page.context.close()

    # Page n's line at every width from `from` px up to 130px more, 6px at a time: [the line's width, what is wrong with its state].
    # Wrong: rows; no reason, one whose check or pencil reaches out of it, or a stroke of a letter left of its words; a dot with
    # nothing after it; a state's word cut ('처리 …'); the earlier link gone while the name of who has the verdict stands; who
    # made it cut while the reason's words or the link's stand; a stroke of a letter left of the figure's title.
    ROW_KEEPS = """async([n,from])=>{const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))),out=[];
      const seen=e=>!!e&&e.getClientRects().length>0,box=e=>e.getBoundingClientRect();
      for(let w=from;w<=from+130;w+=6){setScale(w/META.pages[n-1].pt_w,false); ZOOMED=true; await frame(); sizePageLines();
        const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),t=l.querySelector(':scope>.pv-t'),bad=[],note=t.querySelector('.pv-note'),st=t.querySelector('.pv-st');
        if(l.classList.contains('pv-stack'))bad.push('rows');
        if(!seen(note))bad.push('no reason');
        else{const b=box(note),words=note.querySelector('.pv-note-t'),em=parseFloat(getComputedStyle(note).fontSize);
          note.querySelectorAll('.ic').forEach(i=>{const r=box(i); if(r.left<b.left-.5||r.right>b.right+.5)bad.push(i.getAttribute('class')+' out by '+Math.max(b.left-r.left,r.right-b.right).toFixed(1));});
          if(words){const r=box(words).width; if(r>.5&&r<2*em-.5&&words.scrollWidth>words.clientWidth+1)bad.push('a stroke of a letter, '+r.toFixed(1)+'px');}}
        const parts=[...t.children].flatMap(c=>getComputedStyle(c).display==='contents'?[...c.children]:[c]).filter(seen);
        parts.forEach((e,i)=>{const after=parts[i+1]; if(e.matches('.pv-sep')&&(!after||after.matches('.pv-sep')||box(after).width<1))bad.push('a dot before nothing');});
        if(seen(st)&&st.scrollWidth>st.clientWidth+1)bad.push('state cut');
        if(!seen(t.querySelector('.pv-early'))&&seen(t.querySelector('.pv-by')))bad.push('no earlier link, the name stays');
        const au=t.querySelector('.pv-au'); if(seen(au)&&au.scrollWidth>au.clientWidth&&(seen(t.querySelector('.pv-note-t'))||seen(t.querySelector('.pv-early-w'))))bad.push('who made it cut first');
        const title=l.querySelector('.pv-fig-t'); if(seen(title)&&box(title).width>.5&&box(title).width<2*parseFloat(getComputedStyle(title).fontSize)-.5&&title.scrollWidth>title.clientWidth+1)bad.push('a stroke of the title, '+box(title).width.toFixed(1)+'px');
        out.push([Math.round(box(l).width),bad]);}
      return out;}"""

    def test_a_tight_row_keeps_the_reason_and_the_earlier_link_before_the_names(self):
        """768 x 1024 on touch and 1100 x 800 with a mouse, Korean and English: a verdict with a reason over an earlier one, one's
        own on page 1 and one of somebody with a long name on page 2, waiting and in an agent's hands, at every width from the
        narrowest row on. The row says that there is a reason - its check and pencil whole, its words two letters at least or
        none -, no dot stands before nothing, the state's own word is whole, and who has the verdict ('(Agent B)') goes before
        the way to the earlier one does. The name stood whole and took both, and a short row drew the check over the state before
        it. Who made it is cut last, and the title of the figure, which takes what room is left, is two letters at least or
        none."""
        note = "두 계통의 색을 바꾸고 센서 번호를 붙인 판으로 쓴다"
        prof = {"Tailscale-User-Login": "prof@example.com", "Tailscale-User-Name": "Alexandra Hamilton-Whitmore"}
        made = []
        for who, n in ((ALICE, 1), (prof, 2)):
            verdict_as(self, who, n, "보류")
            made.append(verdict_as(self, who, n, "채택", note=note))
        pages = []
        for name, device in (
            ("touch", LineBelongsToItsPage.SCREENS["tablet"]),
            ("mouse", {"viewport": {"width": 1100, "height": 800}}),
        ):
            for lang in ("ko", "en"):
                page = self.on("fig", n_open=4, lang=lang, **device)
                page.evaluate("setSide(false)")
                pages.append((name, lang, page, [page.evaluate(BAR, n)["w"] for n in (1, 2)]))
        for state in ("waiting", "in hand"):
            if state == "in hand":
                for pin in made:
                    self.assertEqual(self.call("POST", "/api/pins/%d/claim" % pin, {}, AGENT)[0], 200)
            for name, lang, page, bars in pages:
                self.reload(page)
                for n, bar in enumerate(bars, 1):
                    with self.subTest(
                        state=state, device=name, lang=lang, whose="one's own" if n == 1 else "another's"
                    ):
                        got = page.evaluate(self.ROW_KEEPS, [n, bar])
                        self.assertEqual([at for at in got if at[1]], [])

    def test_a_notice_moves_no_word_and_covers_none_with_the_pin_panel_closed(self):
        """841 x 673 on touch and 1100 x 800 with a mouse, the pin panel closed, page 2 read with its line floating and then in its
        place near the area's foot: a message on the status line, a card over the area's bottom right corner, leaves the line's box
        and each of its words where they were and stands clear over the line. The line was cut short of the card for as long as it
        stood - seven seconds after a save -, its words 300px left and in rows, and back after. What stands there without a
        message - the unfolded foldable's 'PNG 보기', a wide window's file card - keeps its own room beside the line; it comes
        some frames after the pages, so the line is read once it is fitted beside it. The words are clear in the first frame
        that shows the message too: an observer made after the viewer's reads them in that frame, before it is painted."""
        for device in (
            {"viewport": {"width": 841, "height": 673}, "is_mobile": True, "has_touch": True},
            {"viewport": {"width": 1100, "height": 800}},
        ):
            page = self.on("fig", **device)
            page.evaluate("setSide(false)")
            page.evaluate("setScale(700/META.pages[1].pt_w,false); ZOOMED=true")
            page.evaluate("[...LINE].forEach(n=>endNotice(n,false))")  # the first visit's hint
            until(page, "cardsOverArea().length>0&&measureInsetRight()===INSET_RIGHT")  # what stands there at rest
            settle(page)
            at = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),r=l.getBoundingClientRect(),c=document.getElementById('status-wide'),b=c.getClientRects().length?c.getBoundingClientRect():null;
              const under=[...l.querySelectorAll('.vd-b')].map(e=>{const q=e.getBoundingClientRect(),h=document.elementFromPoint(q.left+q.width/2,q.top+q.height/2); return !!h&&e.contains(h);});
              return {line:[r.left,r.top,r.right,r.bottom].map(Math.round),rows:l.classList.contains('pv-stack'),stuck:l.classList.contains('stuck'),words:under,
                card:b&&{over:Math.round(r.top-b.bottom),beside:b.right<=r.left||b.left>=r.right,inside:b.top>=document.getElementById('left').getBoundingClientRect().top}};}"""
            page.evaluate(
                "()=>{const read="
                + at
                + ";window.__watch=new ResizeObserver(()=>{if(window.__shown===null) window.__shown=read();});"
                "window.__watch.observe(document.getElementById('right'));}"
            )
            for place, up in (("floating", 0), ("in its place", 60)):
                with self.subTest(screen=device["viewport"]["width"], place=place):
                    page.evaluate(
                        """up=>{const L=document.querySelector('#left'),a=L.getBoundingClientRect(),end=document.getElementById('p2').getBoundingClientRect().bottom;
                          L.scrollTop+=end-(a.top+L.clientHeight)+(up||-150);}""",
                        up,
                    )
                    settle(page)
                    rest = page.evaluate(at)
                    self.assertEqual((page.evaluate("READING_LINE_PAGE"), rest["stuck"]), (2, not up), rest)
                    self.assertTrue(rest["card"] is None or rest["card"]["beside"], rest)
                    page.evaluate(
                        "()=>{window.__shown=null;window.__said=lineNote('판정 #42 저장됨 · 채택 — 다섯 비교 쌍의 월별 효과 그림',NOTICE_KIND.OK,null,{life:NOTICE_LIFE.STICKY,literal:true});}"
                    )
                    try:
                        settle(page)
                        for frame, said in (
                            ("first", page.evaluate("window.__shown")),
                            ("last", page.evaluate(at)),
                        ):
                            self.assertEqual(
                                (said["line"], said["rows"], said["words"]),
                                (rest["line"], rest["rows"], [True] * 3),
                                (frame, said),
                            )
                            self.assertFalse(said["card"]["beside"], (frame, said))  # the two do meet across
                            self.assertGreaterEqual(said["card"]["over"], 4, (frame, said))
                            self.assertTrue(said["card"]["inside"], (frame, said))
                    finally:
                        page.evaluate("()=>endNotice(window.__said,false)")
                        settle(page)
                    self.assertEqual(page.evaluate(at), rest)
            page.context.close()

    def test_a_press_after_a_zoom_at_the_documents_top_lands_on_its_word(self):
        """320 x 720 at the document's top, the pages zoomed to 150% of the print size with nothing scrolled, and the mouse held
        on page 1's 보류 for some frames: the word stays under it and 보류 is saved. The line floats at that size, but only
        the press's own focus had it placed so: the words went 24px up from under the pointer, and the press was lost."""
        page = self.on("fig", **LineBelongsToItsPage.SCREENS["small phone"])
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), 0)
        words = page.evaluate(WORDS_AT, 1)
        page.mouse.move(*words[1])
        page.mouse.down()
        settle(page)
        self.assertEqual(page.evaluate(WORDS_AT, 1), words)
        page.mouse.up()
        until(page, "OPEN_ALL.length===1&&!SAVING_LINES.size")
        self.assertEqual([(pin["verdict"], pin["page"]) for pin in self.pins().values()], [("보류", 1)])

    def test_the_pressed_words_box_stands_over_that_word_on_a_phone(self):
        """390 x 844, Bob's verdict, and its word pressed by Alice, for the first word, the one between and the last: the box that says
        why it stays stands over that word, inside the line. At the line's end whatever the word, it stood over 보류 and 삭제 and
        read as theirs."""
        got = {}
        for n, key in ((1, "채택"), (2, "보류")):
            verdict_as(self, BOB, n, key)
        page = self.on("fig", n_open=2, **self.PHONE)
        for n, key in ((1, "채택"), (2, "보류")):
            page.locator(WORD % (n, key)).tap()
            settle(page)
            got[key] = page.evaluate(
                """([n,key])=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),R=e=>e.getBoundingClientRect(),h=R(l.querySelector('.pv-onhint')),w=R(l.querySelector('.vd-b[data-key="'+key+'"]')),x=(w.left+w.right)/2;
                  return {shown:h.width>0,over:h.left<=x&&h.right>=x,inside:h.left>=R(l).left-0.5&&h.right<=R(l).right+0.5,off:Math.round(Math.abs((h.left+h.right)/2-x))};}""",
                [n, key],
            )
        for key, box in got.items():
            with self.subTest(word=key):
                self.assertEqual((box["shown"], box["over"], box["inside"]), (True, True, True), box)

    def test_a_second_key_on_the_saved_word_lets_a_waiting_confirm_word_go(self):
        """The keys 1, 3 and 1 again, all before a hurried second press would count (JUST_SAVED): 채택 is saved, 삭제 waits for its
        second press, and the last key leaves the verdict as it is and lets 삭제 go. Left waiting - a click lets a waiting word go
        wherever it lands, a key does not -, the next 3 within its four seconds saved 삭제."""
        page = self.on("fig", clock=clock_now())
        clock_still(page)
        page.keyboard.press("1")
        self.run_until_saved(page, 1)
        page.keyboard.press("3")
        self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), 1)
        page.keyboard.press("1")
        self.assertEqual(page.evaluate("()=>[ARMED_VERDICT,OPEN_ALL.length,SAVING_LINES.size]"), [None, 1, 0])

    def test_the_focus_ring_of_a_rows_controls_is_not_cut(self):
        """A row's state is clipped at its ends: the ring of each control in it - the '#N' link, [이유 추가], and [판정 취소], which ends
        it and lost its ring's right side - stands within them, whole."""
        self.press_page(page := self.on("fig"), 1, "채택")
        page.evaluate(END_CHIPS)
        settle(page)
        for sel in (".pv-ref", ".pv-add", ".pv-cancel"):
            with self.subTest(control=sel):
                page.locator('#doc .pv[data-page="1"] ' + sel).focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                ring = page.evaluate(
                    """s=>{const a=document.activeElement,c=getComputedStyle(a),r=a.getBoundingClientRect(),row=a.closest('.pv-t').getBoundingClientRect(),
                      out=parseFloat(c.outlineOffset)+parseFloat(c.outlineWidth);
                      return {on:a.matches(s),drawn:c.outlineStyle,left:r.left-out-row.left,right:row.right-r.right-out};}""",
                    sel,
                )
                self.assertEqual((ring["on"], ring["drawn"]), (True, "solid"), ring)
                self.assertGreaterEqual(min(ring["left"], ring["right"]), -0.5, ring)

    def test_the_second_press_of_a_confirm_word_lands_on_it_where_the_words_fill_their_row(self):
        """320 x 720, the pages zoomed to be just as wide as a line's words, five in Korean and three in English: 삭제 armed
        reads '삭제 확정' ('Confirm 삭제') and is wider. The words keep their one row, so the second press at the same spot is
        삭제's (it wrapped to a row of its own, and the spot was the word before it). Five words give up side padding enough
        to stay on their line. While it waits, its label stays on one line however often the line is fitted again - by a font
        that comes, a window's new width."""
        fill = """n=>{const w=document.querySelector('#doc .pv[data-page="'+n+'"]>.vd-btns'); w.style.cssText='flex:none;width:max-content';
          const wide=Math.ceil(w.getBoundingClientRect().width); w.style.cssText=''; setScale(wide/META.pages[n-1].pt_w,false); ZOOMED=true;}"""
        under = "([x,y])=>{const b=document.elementFromPoint(x,y).closest('button'); return b&&b.dataset.key;}"
        cases = (("ko", ("채택", "조건부", "재작업", "교체안")), ("en", ("채택", "보류")))
        for n, (lang, others) in enumerate(cases, 1):
            with self.subTest(lang=lang):
                words = [{"key": k} for k in others] + [{"key": "삭제", "confirm": True}]
                self.word_files["fig"].write_text(
                    json.dumps({**WORDS, "verdicts": words, "page": True}, ensure_ascii=False), encoding="utf-8"
                )
                have = len(self.pins())
                page = self.on(
                    "fig", n_open=have, lang=lang, clock=clock_now(), **LineBelongsToItsPage.SCREENS["small phone"]
                )
                page.evaluate(fill, n)
                settle(page)
                self.assertEqual(page.evaluate(WORDS_ROW, n), {"rows": 1, "past": 0})
                spot = page.evaluate(CENTRE, WORD % (n, "삭제"))
                clock_still(page)
                page.touchscreen.tap(*spot)
                self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), n)
                self.assertEqual(page.evaluate(under, spot), "삭제")
                for _ in range(3):
                    self.assertEqual(page.evaluate(WAITING, n), [1, 1])
                    page.evaluate("sizePageLines()")
                armed = page.evaluate(WORDS_ROW, n)
                if lang == "ko":
                    self.assertLessEqual(armed["past"], 0)
                page.touchscreen.tap(*spot)
                page.clock.resume()
                page.wait_for_function("n=>SAVING_LINES.size===0&&OPEN_ALL.length===n", arg=have + 1)
                self.assertEqual(self.pins()[max(self.pins())]["verdict"], "삭제")
                page.context.close()

    def test_five_words_stay_on_a_small_phones_line_while_the_last_waits(self):
        """320 x 720, English, five words over Alice's 채택, whose check stands in the row too: 삭제 waiting for its second press reads
        'Confirm 삭제', and the five keep their one row with none past the line's end (with the gap they rest with they ran
        13px past it, off a phone's screen)."""
        words = [{"key": k} for k in ("채택", "후보", "보류", "교체")] + [{"key": "삭제", "confirm": True}]
        self.word_files["fig"].write_text(
            json.dumps({**WORDS, "verdicts": words, "page": True}, ensure_ascii=False), encoding="utf-8"
        )
        verdict_as(self, ALICE, 1, "채택")
        page = self.on("fig", n_open=1, lang="en", clock=clock_now(), **LineBelongsToItsPage.SCREENS["small phone"])
        self.assertEqual(page.evaluate(WORDS_ROW, 1), {"rows": 1, "past": 0})
        clock_still(page)
        page.locator(WORD % (1, "삭제")).tap()
        self.assertEqual(page.evaluate("()=>ARMED_VERDICT&&ARMED_VERDICT.page"), 1)
        self.assertEqual(page.evaluate(WORDS_ROW, 1), {"rows": 1, "past": 0})

    def test_a_press_lands_on_its_word_though_someones_verdict_draws_the_line_again_under_it(self):
        """390 x 844, a line whose words stand over its state: 채택 is held down when Bob's 보류 comes in and the line is drawn
        again, and let go after. The press saves 채택 - the word is still the one it went down on. A line drawn in another order
        than it stands in put new words under the finger, and the press went nowhere."""
        page = self.on("fig", **self.PHONE)
        page.mouse.move(*page.evaluate(CENTRE, WORD % (1, "채택")))
        page.mouse.down()
        verdict_as(self, BOB, 1, "보류")
        page.evaluate("loadPins()")
        page.wait_for_function("()=>!!document.querySelector('#doc .pv[data-page=\"1\"] .pv-ref')")
        page.mouse.up()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===2")
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["보류", "채택"])


class FoldablePortrait(VerdictBase):
    """882 x 1104 touch (the folded-open foldable in portrait, the tablet sheet band)."""

    def tall(self, page):
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)

    def test_the_line_floats_on_the_open_sheets_top_edge(self):
        """With the pin sheet open the reading line floats on its top edge, every
        word pressable - it went under its page and the sheet covered it (P2-9). The phone still does not float over its
        open sheet (FloatingLine)."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        self.tall(page)
        page.evaluate("setSide(true)")
        settle(page)
        self.assertIn("band-tablet-sheet", page.evaluate("document.body.className"))
        got = page.evaluate(FLOAT, 2)
        cover = page.evaluate("document.querySelector('#right').getBoundingClientRect().top")
        self.assertTrue(got["stuck"], got)
        self.assertAlmostEqual(got["line"]["bottom"], cover - TOUCH_GAP, delta=1)
        for key in ("채택", "보류", "삭제"):
            self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] button[data-key="%s"]' % key))

    def test_typing_the_reason_folds_the_name_the_chip_and_the_status_line(self):
        """A tap saves 보류 and the reason field waits; while it is typed in (body.pv-typing) the line drops its figure's
        name, its save chip shows only [되돌리기] and the status button steps aside - line, field, chip and
        sheet took the 55% the keyboard leaves (P2-9). Leaving the field brings them back."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        self.tall(page)
        page.evaluate("lineNote('a message on the status line',NOTICE_KIND.INFO)")
        settle(page)
        page.locator('#doc .pv[data-page="2"] button[data-key="보류"]').tap()
        page.wait_for_selector('#doc .pv[data-page="2"]>.nt-chip')
        shown = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),v=e=>!!e&&e.getClientRects().length>0;
          return {typing:document.body.classList.contains('pv-typing'),name:v(l.querySelector('.pv-fig')),chipWords:v(l.querySelector('.nt-chip .nt-t')),
            undo:v(l.querySelector('.nt-chip [data-act="notice-act"]')),dock:v(document.querySelector('#status-dock'))};}"""
        self.assertEqual(
            page.evaluate(shown), {"typing": False, "name": True, "chipWords": True, "undo": True, "dock": True}
        )
        open_reason(page, 2, tap=True)
        page.keyboard.type("폴더블에서 친 이유")
        settle(page)
        self.assertEqual(
            page.evaluate(shown), {"typing": True, "name": False, "chipWords": False, "undo": True, "dock": False}
        )
        page.keyboard.press("Escape")
        settle(page)
        got = page.evaluate(shown)
        self.assertEqual((got["typing"], got["name"]), (False, True))

    def test_a_reason_field_taken_away_while_typed_in_lets_the_fold_go(self):
        """The pin is deleted elsewhere while its reason is typed: the next list takes the field out of the page with no
        focus event of its own (Chromium sends no focusout for a removed element), and the line and the status line come
        back - body.pv-typing is read again after every drawing of the lines (review of #302)."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        self.tall(page)
        page.evaluate("lineNote('a message on the status line',NOTICE_KIND.INFO)")
        new = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        open_reason(page, 2, tap=True)
        page.keyboard.type("곧 사라질 이유")
        settle(page)
        self.assertTrue(page.evaluate("document.body.classList.contains('pv-typing')"))
        # whatever this browser sends when a focused element leaves the page, nothing reaches the viewer's own listeners: the
        # drawing of the lines alone has to let the fold go
        page.evaluate("window.addEventListener('focusout',e=>e.stopImmediatePropagation(),true)")
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % new, {})[0], 200)
        page.evaluate("loadPins()")
        page.wait_for_function("()=>!document.querySelector('#doc .pv .pv-reason')")
        settle(page)
        got = page.evaluate(
            """()=>({typing:document.body.classList.contains('pv-typing'),dock:document.querySelector('#status-dock').getClientRects().length>0,
              name:document.querySelector('#doc .pv[data-page="2"] .pv-fig').getClientRects().length>0})"""
        )
        self.assertEqual(got, {"typing": False, "dock": True, "name": True})

    def test_a_folded_verdict_card_shows_its_badge_and_figure_before_its_reason(self):
        """The sheet's folded card of a verdict with a reason leads with '판정 채택' and the figure's name, the reason on a
        line under them - the reason took the whole preview (P2-9)."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        settle(page)
        page.locator('#doc .pv[data-page="1"] button[data-key="채택"]').tap()
        open_reason(page, 1, tap=True)
        page.keyboard.type("범례가 막대를 가린다")
        page.keyboard.press("Enter")
        page.wait_for_function("()=>OPEN_ALL.some(p=>p.note==='범례가 막대를 가린다')")
        page.evaluate("setSide(true)")
        settle(page)
        got = page.evaluate(
            """()=>{const s=document.querySelector('#pins .pin .sum'),v=e=>!!e&&e.getClientRects().length>0,n=s.querySelector('.sum-note');
              return {badge:v(s.querySelector('.badge-verdict')),target:v(s.querySelector('.vd-target'))?s.querySelector('.vd-target').textContent:null,
                note:v(n)?n.textContent:null,below:v(n)&&n.getBoundingClientRect().top>=s.querySelector('.badge-verdict').getBoundingClientRect().bottom-1};}"""
        )
        self.assertEqual(
            got, {"badge": True, "target": "Deployment calendar", "note": "범례가 막대를 가린다", "below": True}
        )


# ---- The RC review of 0.4.34's line layout (six testers and a Codex review of the combined RC).
# A visualViewport that a test lowers (the keyboard) without the layout giving way - an iPad's Safari: window.__setKb(px).
VV_INIT = r"""(()=>{const real=window.visualViewport; if(!real)return; window.__kb=0; const f=new EventTarget();
 for(const k of ['width','offsetLeft','offsetTop','pageLeft','pageTop','scale'])Object.defineProperty(f,k,{get:()=>real[k]});
 Object.defineProperty(f,'height',{get:()=>real.height-window.__kb});
 real.addEventListener('resize',()=>f.dispatchEvent(new Event('resize'))); real.addEventListener('scroll',()=>f.dispatchEvent(new Event('scroll')));
 Object.defineProperty(window,'visualViewport',{get:()=>f,configurable:true});
 window.__setKb=px=>{window.__kb=px; f.dispatchEvent(new Event('resize'));};})();"""
# The contrast of selector sel's text and border against what is painted under it (its ancestors' backgrounds composited).
CONTRAST = r"""sel=>{const e=document.querySelector(sel); if(!e)return null;
 const P=(el,prop)=>{const c=document.createElement('canvas').getContext('2d'); c.fillStyle='#000'; c.fillStyle=getComputedStyle(el)[prop]; c.fillRect(0,0,1,1); const d=c.getImageData(0,0,1,1).data; return [d[0],d[1],d[2],d[3]/255];};
 const over=(f,g)=>[0,1,2].map(i=>f[i]*f[3]+g[i]*(1-f[3])),lum=c=>{const l=c.map(v=>{v/=255; return v<=0.04045?v/12.92:Math.pow((v+0.055)/1.055,2.4);}); return 0.2126*l[0]+0.7152*l[1]+0.0722*l[2];};
 const cr=(a,b)=>{const x=lum(a),y=lum(b); return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05);};
 let g=[255,255,255]; const up=[]; for(let x=e;x;x=x.parentElement)up.push(x); up.reverse().forEach(x=>{g=over(P(x,'backgroundColor'),g);});
 return {text:cr(over(P(e,'color'),g),g),border:cr(over(P(e,'borderTopColor'),g),g)};}"""
# How tall a column through the middle of selector sel answers it (elementFromPoint), 30px over and under its box searched.
VHIT = """sel=>{const e=document.querySelector(sel); if(!e)return null; const b=e.getBoundingClientRect(),x=b.left+b.width/2; let top=null,bot=null;
  for(let y=Math.floor(b.top)-30;y<=b.bottom+30;y++){const h=document.elementFromPoint(x,y); if(h&&(h===e||e.contains(h))){if(top===null)top=y; bot=y;}} return top===null?0:bot-top+1;}"""
# What the save chip on page n's line lies over: the line's controls and state words under its box (4px around).
CHIP_OVER = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),c=l&&l.querySelector(':scope>.nt-chip'); if(!c)return null; const cb=c.getBoundingClientRect();
  return [...l.querySelectorAll('button,[role=link],.pv-s,.pv-st,.pv-fig-id,.pv-arm,.pv-pop')].filter(e=>!c.contains(e)&&e.getClientRects().length)
    .filter(e=>{const r=e.getBoundingClientRect(); return r.left<cb.right+4&&r.right>cb.left-4&&r.top<cb.bottom&&r.bottom>cb.top;}).map(e=>e.className.toString());}"""


class RcLayoutFixes(VerdictBase):
    """The RC review's layout findings: the popover's first tap, a chip that never moves or covers anything, no page jump
    on [이유 추가], the popover's side, the armed word's contrast, the status line's hit area, a keyboard over the page, the
    pencil, the armed wait in full, the destructive actions' spacing, 44px touch hits, the field's edge, no layout read per
    scroll."""

    def tall(self, page, n=2):
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [n, "top"])
        settle(page)

    def test_the_popovers_buttons_take_the_first_tap_with_the_keyboard_up(self):
        """Fold portrait: a tap on the popover's [저장] takes the focus out of the field; the fold the field made (pv-typing:
        no status line, no figure name) holds until the tap's click has run, so [저장] is where the finger came down and the
        first tap saves (it moved 24-85px and the click fell on the popover)."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        settle(page)
        self.tall(page)
        page.evaluate("lineNote('a message on the status line',NOTICE_KIND.INFO)")
        pid = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        open_reason(page, 2, tap=True)
        page.keyboard.type("첫 탭에 저장")
        settle(page)
        page.evaluate(
            """()=>{window.__at={}; const s=()=>{const b=document.querySelector('#doc .pv [data-act="pv-reason-save"]'); return b?Math.round(b.getBoundingClientRect().top):null;};
              document.addEventListener('pointerdown',()=>{window.__at.down=s();},true); document.addEventListener('click',()=>{window.__at.click=s(); window.__at.typing=document.body.classList.contains('pv-typing');},true);}"""
        )
        box = page.locator('#doc .pv[data-page="2"] [data-act="pv-reason-save"]').bounding_box()
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='첫 탭에 저장')", arg=pid)
        at = page.evaluate("window.__at")
        self.assertEqual((at["down"], at["typing"]), (at["click"], True), at)
        settle(page)
        self.assertFalse(page.evaluate("document.body.classList.contains('pv-typing')"))  # let go after the click

    def test_the_save_chip_never_moves_the_words(self):
        """A phone's floating line and a desktop page at a small zoom: the words stand where they stood before the press and
        the chip came - the chip is laid over the line, never in its flow, and the line's height is the same with it and
        without it (it added a row, 131 -> 251px, and a tap on the old 삭제 spot hit its [되돌리기])."""
        for word, (
            device,
            zoom,
        ) in zip(  # a word per run: the pages keep the first run's verdict, and a press on it takes it back
            ("보류", "채택"),
            (({"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}, 1.5), ({}, 0.6)),
            strict=True,
        ):
            with self.subTest(device=device.get("viewport"), zoom=zoom):
                page = self.on("fig", **device)
                if device:
                    page.evaluate("setSide(false)")
                    settle(page)
                page.evaluate("z=>{setScale(POINT_PX*z,false); ZOOMED=true}", zoom)
                settle(page)
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                words = """()=>[...document.querySelectorAll('#doc .pv[data-page="2"] .vd-b')].map(b=>{const r=b.getBoundingClientRect(); return [Math.round(r.left+r.width/2),Math.round(r.top+r.height/2)];})"""
                before = page.evaluate(words)
                self.press_page(page, 2, word)
                with_chip = page.evaluate(words)
                height = page.evaluate(
                    """()=>document.querySelector('#doc .pv[data-page="2"]').getBoundingClientRect().height"""
                )
                page.evaluate(END_CHIPS)
                settle(page)
                self.assertEqual(
                    page.evaluate(
                        """()=>document.querySelector('#doc .pv[data-page="2"]').getBoundingClientRect().height"""
                    ),
                    height,
                )
                for (bx, by), (ax, ay) in zip(before, with_chip, strict=True):
                    self.assertEqual(by, ay)  # same row
                    self.assertLessEqual(abs(ax - bx), 16)  # the pressed word's check may widen it a little

    def test_the_chip_covers_no_control_and_a_hover_holds_it_4_more_seconds(self):
        """After a save the chip covers no control, state word or focus ring - [이유 추가] and [판정 취소] answer their own
        presses - on a desktop and a folded-open foldable; a mouse resting on it holds it at most 4s past its window."""
        for word, device in (
            ("보류", {}),
            ("채택", FOLD_PORTRAIT),
        ):  # a word per run: a press on the current word takes it back
            with self.subTest(device=device.get("viewport")):
                page = self.on("fig", **device)
                page.evaluate("setSide(false)")
                settle(page)
                self.press_page(page, 1, word)
                if page.evaluate("!!document.querySelector('#doc .pv[data-page=\"1\"]>.nt-chip')"):
                    self.assertEqual(page.evaluate(CHIP_OVER, 1), [])
                for sel in ('[data-act="pv-reason-open"]', ".pv-cancel"):
                    self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="1"] ' + sel), sel)
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*2,false); ZOOMED=true")
        settle(page)
        self.press_page(page, 2, "보류")
        chip = '#doc .pv[data-page="2"]>.nt-chip'
        page.hover(chip)
        page.mouse.move(
            *[v + 2 for v in (page.locator(chip).bounding_box()["x"], page.locator(chip).bounding_box()["y"])]
        )
        page.evaluate(
            "()=>NOTICES.forEach(n=>{if(n.place==='chip'){n.at=Date.now()-NOTICE_MS-4100; n.hover=true; armNotice(n);}})"
        )
        page.wait_for_function("()=>!document.querySelector('#doc .pv>.nt-chip')", timeout=2000)

    def test_opening_the_reason_from_the_line_keeps_the_page_where_it_is(self):
        """[이유 추가] pressed after a click save (the chip up): the PDF area does not scroll and the reading page stays (it
        jumped 583-1358px and a following digit saved on another page)."""
        page = self.on("fig")
        self.tall(page)
        self.press_page(page, 2, "보류")
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.locator('#doc .pv[data-page="2"] [data-act="pv-reason-open"]').click()
        page.wait_for_selector('#doc .pv[data-page="2"] .pv-pop')
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)

    def test_a_popover_near_the_top_opens_under_its_line(self):
        """An in-place line 40px under the PDF area's top: its popover opens under it, wholly inside what the area shows,
        five lines of reason in view (it opened above, under the top bar, its last line alone in view)."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(
            """()=>{const A=document.querySelector('#left'),l=document.querySelector('#doc .pv[data-page="1"]'); A.scrollTop+=l.getBoundingClientRect().top-(A.getBoundingClientRect().top+40);}"""
        )
        settle(page)
        self.press_page(page, 1, "보류")
        page.evaluate(END_CHIPS)
        field = open_reason(page, 1)
        field.type("하나")
        for k in range(4):
            field.press("Shift+Enter")
            field.type("줄 %d" % (k + 2))
        settle(page)
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),p=l.querySelector('.pv-pop'),f=p.querySelector('.pv-reason'),A=document.querySelector('#left').getBoundingClientRect();
              return {below:l.classList.contains('pv-pop-below'),inside:p.getBoundingClientRect().top>=A.top&&p.getBoundingClientRect().bottom<=A.bottom,whole:f.scrollHeight<=f.clientHeight+1};}"""
        )
        self.assertEqual(got, {"below": True, "inside": True, "whole": True})

    def test_the_armed_word_and_its_wait_read_4_5_to_1(self):
        """The armed '삭제 확정' and '4초 안에 한 번 더 누르면 저장' on the line, light and dark: 4.5:1 and more (3.6 and 4.2:1 in
        the light theme)."""
        page = self.on("fig")
        page.locator('#doc .pv[data-page="1"] button[data-key="삭제"]').click()
        settle(page)
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                page.mouse.move(1, 1)
                settle(page)
                self.assertGreaterEqual(
                    page.evaluate(CONTRAST, '#doc .pv[data-page="1"] .vd-b.vd-confirm.armed')["text"], 4.5
                )
                self.assertGreaterEqual(page.evaluate(CONTRAST, '#doc .pv[data-page="1"] .pv-arm')["text"], 4.5)

    def test_on_touch_the_status_lines_hits_stay_off_the_floating_words(self):
        """The status button stays inside the bar. The bottom of a floating word still answers that word."""
        for device in (
            {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
            FOLD_PORTRAIT,
        ):
            with self.subTest(device=device["viewport"]):
                page = self.on("fig", **device)
                page.evaluate("setSide(false)")
                settle(page)
                self.tall(page)
                page.evaluate("lineNote('a message on the status line',NOTICE_KIND.INFO)")
                settle(page)
                got = page.evaluate(
                    """()=>{const w=document.querySelector('#doc .pv[data-page="2"] .vd-b'),r=w.getBoundingClientRect(),d=document.querySelector('#right').getBoundingClientRect();
                      const h=document.elementFromPoint(r.left+r.width/2,r.bottom-1); return {gap:Math.round(d.top-document.querySelector('#doc .pv[data-page="2"]').getBoundingClientRect().bottom),own:!!h&&w.contains(h)};}"""
                )
                self.assertEqual(got, {"gap": TOUCH_GAP, "own": True})

    def test_a_keyboard_over_the_page_keeps_the_line_and_its_popover_above_it(self):
        """A keyboard laid over the page without the layout giving way (the visual viewport 45% shorter): the floating line
        and the reason popover stand above it, on the fold in portrait and in landscape (they were under it)."""
        for word, device in (  # a word per run: a press on the current word takes it back
            ("보류", FOLD_PORTRAIT),
            ("채택", {"viewport": {"width": 1104, "height": 882}, "is_mobile": True, "has_touch": True}),
        ):
            with self.subTest(device=device["viewport"]):
                page = self.on("fig", init=VV_INIT, **device)
                page.evaluate("setSide(false)")
                settle(page)
                self.tall(page)
                self.press_page(page, 2, word)
                page.evaluate(END_CHIPS)
                open_reason(page, 2, tap=True)
                kb = int(device["viewport"]["height"] * 0.45)
                page.evaluate("k=>window.__setKb(k)", kb)
                settle(page)
                top = device["viewport"]["height"] - kb
                got = page.evaluate(
                    """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'); return [l.getBoundingClientRect().bottom,l.querySelector('.pv-pop').getBoundingClientRect().bottom];}"""
                )
                self.assertLessEqual(got[0], top + 0.5, got)
                self.assertLessEqual(got[1], top + 0.5, got)

    def test_a_long_reasons_pencil_and_the_armed_wait_stay_whole(self):
        """A reason longer than its room is cut before its pencil, which stays in view; a confirm word's wait is said in
        full on a line with an earlier verdict and a reason - what does not bear on the second press gives way."""
        page = self.on("fig", viewport={"width": 1920, "height": 1080})
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        field = open_reason(page, 1)
        field.fill("아주 긴 이유를 써 둔다 " * 12)
        field.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] button.pv-note')
        settle(page)
        got = page.evaluate(
            """()=>{const b=document.querySelector('#doc .pv[data-page="1"] button.pv-note'),i=b.querySelector('.ic').getBoundingClientRect(),r=b.getBoundingClientRect(),t=b.querySelector('.pv-note-t');
              const h=document.elementFromPoint(i.left+i.width/2,i.top+i.height/2); return {pencil:i.right<=r.right+0.5&&!!h&&b.contains(h),cut:t.scrollWidth>t.clientWidth};}"""
        )
        self.assertEqual(got, {"pencil": True, "cut": True})
        page.locator('#doc .pv[data-page="1"] button[data-key="삭제"]').click()
        settle(page)
        self.assertTrue(
            page.evaluate(
                """()=>{const a=document.querySelector('#doc .pv[data-page="1"] .pv-arm'); return !!a&&a.scrollWidth<=a.clientWidth+1;}"""
            )
        )

    def test_the_destructive_actions_stand_apart(self):
        """[판정 취소] stands 16px and more from the reason's button before it; the popover's [지우기] 16px from [닫기] with a
        divider (they stood 4px apart)."""
        page = self.on("fig", viewport={"width": 1920, "height": 1080})
        self.press_page(page, 1, "보류")
        page.evaluate(END_CHIPS)
        field = open_reason(page, 1)
        field.fill("이유")
        field.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] button.pv-note')
        settle(page)
        gap = page.evaluate(
            """()=>{const n=document.querySelector('#doc .pv[data-page="1"] button.pv-note').getBoundingClientRect(),c=document.querySelector('#doc .pv[data-page="1"] .pv-cancel').getBoundingClientRect(); return Math.round(c.left-n.right);}"""
        )
        self.assertGreaterEqual(gap, 16)
        page.locator('#doc .pv[data-page="1"] button.pv-note').click()
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop [data-act="pv-reason-clear"]')
        got = page.evaluate(
            """()=>{const c=document.querySelector('#doc .pv-pop [data-act="pv-reason-clear"]'),n=c.nextElementSibling,d=getComputedStyle(c,'::before');
              return {gap:Math.round(n.getBoundingClientRect().left-c.getBoundingClientRect().right),divider:d.content!=='none'&&parseFloat(d.width)===1};}"""
        )
        self.assertEqual(got, {"gap": 16, "divider": True})

    def test_touch_hits_answer_44px_and_the_fields_edge_reads_3_to_1(self):
        """Fold portrait: the line's '#N', the status line's [되돌리기] and [x] answer 44px tall; the reason field's edge reads
        3:1 and more in both themes (1.5:1)."""
        page = self.on("fig", **FOLD_PORTRAIT)
        page.evaluate("setSide(false)")
        settle(page)
        self.tall(page)
        self.press_page(page, 2, "보류")
        page.evaluate("()=>NOTICES.forEach(n=>{if(n.place==='chip')offerToLine(n);})")  # the undo on the status line
        settle(page)
        self.assertGreaterEqual(page.evaluate(VHIT, '#doc .pv[data-page="2"] .pv-ref'), 44)
        self.assertGreaterEqual(page.evaluate(VHIT, "#status-dock .st-more"), 44)
        page.tap("#status-dock .st-more")
        self.assertGreaterEqual(page.evaluate(VHIT, "#status-list button.nt-act"), 44)
        self.assertGreaterEqual(page.evaluate(VHIT, "#status-list button.nt-x"), 44)
        page.keyboard.press("Escape")
        open_reason(page, 2, tap=True)
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                settle(page)
                self.assertGreaterEqual(
                    page.evaluate(CONTRAST, '#doc .pv[data-page="2"] .pv-pop .pv-reason')["border"], 3
                )

    def test_no_chip_check_reads_the_layout_per_scroll_event(self):
        """Fifty scroll events run the chips' bar check once in each of the two frames they ask for and never at once, and
        with no chip up it reads no layout (it read the select bar's box on every event). The frames are run by the test
        in one go, so a redraw of the page's own cannot add its check to the count."""
        page = self.on("fig")
        got = page.evaluate(
            """async()=>{while(CHIP_FRAME)await new Promise(f=>requestAnimationFrame(f));
              const check=window.chipsClearOfBar,ask=window.requestAnimationFrame,bar=document.querySelector('#sel-bar'),
                box=bar.getBoundingClientRect.bind(bar),left=document.querySelector('#left');
              let calls=0,reads=0,asked=[]; const frames=[];
              try{
                window.chipsClearOfBar=()=>{calls++; check();}; bar.getBoundingClientRect=()=>{reads++; return box();};
                window.requestAnimationFrame=f=>asked.push(f);
                for(let i=0;i<50;i++)left.dispatchEvent(new Event('scroll'));
                const atOnce=calls;
                while(asked.length&&frames.length<5){const now=asked; asked=[]; calls=0; now.forEach(f=>f(performance.now())); frames.push(calls);}
                return {atOnce,frames:frames.filter(n=>n),reads};
              }finally{window.requestAnimationFrame=ask; window.chipsClearOfBar=check; delete bar.getBoundingClientRect;}}"""
        )
        self.assertEqual(got, {"atOnce": 0, "frames": [1, 1], "reads": 0})

    def test_what_a_press_adds_gives_way_on_a_tight_row(self):
        """A tight row on the wide band (a page at 1280 x 800 with the panel open is 620px): the earlier link gives its place
        to what a press adds. A 560px line, key saves of 보류 then 채택: the state, 'Enter 이유 쓰기' (its key mark whole) and
        [판정 취소] hold one row, the earlier link out. Beside the earlier link the line stacked under the press (the RC's
        merge of its layout and logic fixes). The take-back's [되돌리기] is test_reason_add_yields_to_the_lines_undo_..."""
        page = self.on("fig")
        page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true}", 560)
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        row = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),k=l.querySelector('.pv-kbd'),e=l.querySelector('.pv-early'),v=x=>!!x&&x.getClientRects().length>0;
          return {stack:l.classList.contains('pv-stack'),h:Math.round(l.getBoundingClientRect().height),key:v(k)?k.textContent:null,early:v(e)};}"""
        for i, key in enumerate("21"):
            page.keyboard.press(key)
            page.wait_for_function("n=>OPEN_ALL.length>=n", arg=i + 1)
            settle(page)
            page.evaluate(END_CHIPS)
            settle(page)
            page.wait_for_timeout(900)
        got = page.evaluate(row, 2)
        self.assertEqual((got["stack"], got["early"], got["key"]), (False, False, "Enter"), got)
        self.assertLessEqual(got["h"], 40)

    def test_reason_add_yields_to_the_lines_undo_at_1280_with_a_three_digit_pin(self):
        """1280 x 800, panel open, a page as wide as the pl document's there (620px), pin numbers past 100. Key saves of 보류,
        채택, 보류, then 보류 again takes the third back: while the line offers its [되돌리기], [이유 추가] steps out (as for an
        armed word's wait) - one row, the earlier link kept where it still fits, and the focus the key save left on 'Enter 이유 쓰기' is on the
        [되돌리기]. When the offer ends [이유 추가] and the link are back, still one row. With [이유 추가] beside the undo the
        row was within 2px of stacking."""
        (ps.APP.C.state / "pins.seq").write_text("99\n", encoding="utf-8")
        page = self.on("fig", viewport={"width": 1280, "height": 800})
        page.evaluate("setSide(true)")
        page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true}", 620)
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        row = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),v=x=>!!x&&x.getClientRects().length>0,a=document.activeElement;
          return {stack:l.classList.contains('pv-stack'),h:Math.round(l.getBoundingClientRect().height),add:v(l.querySelector('.pv-add')),
            undo:v(l.querySelector('.pv-undo')),early:v(l.querySelector('.pv-early')),focus:a&&a.dataset?a.dataset.act||a.className:null,
            ref:l.querySelector('.pv-ref').textContent};}"""
        for i, key in enumerate("212"):
            page.keyboard.press(key)
            page.wait_for_function("n=>OPEN_ALL.length>=n", arg=i + 1)
            settle(page)
            page.evaluate(END_CHIPS)
            settle(page)
            page.wait_for_timeout(900)
        self.assertEqual(page.evaluate(row, 2)["focus"], "pv-reason-open")  # 'Enter 이유 쓰기' after the key save
        page.keyboard.press("2")  # the current word: the third verdict is taken back, the line offers [되돌리기]
        page.wait_for_function("()=>!!document.querySelector('#doc .pv[data-page=\"2\"] .pv-undo')")
        settle(page)
        got = page.evaluate(row, 2)
        self.assertGreaterEqual(int(got["ref"].lstrip("#")), 100, got)
        self.assertEqual(
            {k: got[k] for k in ("stack", "add", "undo", "focus")},
            {"stack": False, "add": False, "undo": True, "focus": "pv-undo"},
        )
        self.assertLessEqual(got["h"], 40)
        page.evaluate("()=>{NOTICES.forEach(n=>endNotice(n,false)); drawPageVerdicts();}")  # the offer ends
        settle(page)
        got = page.evaluate(row, 2)
        self.assertEqual(
            {k: got[k] for k in ("stack", "add", "undo")}, {"stack": False, "add": True, "undo": False}, got
        )
        self.assertLessEqual(got["h"], 40)


# A control's touch area along its left edge, middle and right edge: how tall a column through each answers it (elementFromPoint,
# 40px over and under its box searched), [left, middle, right].
EDGE_HITS = """sel=>{const e=document.querySelector(sel); if(!e||!e.getClientRects().length)return null; const b=e.getBoundingClientRect();
  return [b.left+1,b.left+b.width/2,b.right-1].map(x=>{let top=null,bot=null; for(let y=Math.floor(b.top)-40;y<=Math.ceil(b.bottom)+40;y++){const h=document.elementFromPoint(x,y);
    if(h&&(h===e||e.contains(h))){if(top===null)top=y; bot=y;}} return top===null?0:bot-top+1;});}"""
# Page n's words, as their centres.
WORDS_AT = """n=>[...document.querySelectorAll('#doc .pv[data-page="'+n+'"] .vd-b')].map(b=>{const r=b.getBoundingClientRect(); return [Math.round(r.left+r.width/2),Math.round(r.top+r.height/2)];})"""


class RcLayoutFixes2(VerdictBase):
    """The RC retest's layout findings: touch areas along both edges, a line's first save moving no word (a phone's line in
    its place, a narrow desktop line), a sheet's banner clear of the tool bar, the new reading page kept in place."""

    def test_touch_areas_answer_44px_along_both_edges(self):
        """Phone and fold portrait, the status line up with a save's [되돌리기] and the floating line over it: a column
        through the left edge, the middle and the right edge of [되돌리기], [x] and the line's '#N' each answers 44px and more
        ([x]'s centred area took the right 6px of [되돌리기], and the 1px borders answered only the box)."""
        for word, device in (
            ("보류", {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}),
            ("채택", FOLD_PORTRAIT),
        ):
            with self.subTest(device=device["viewport"]):
                page = self.on("fig", **device)
                page.evaluate("setSide(false)")
                settle(page)
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                settle(page)
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                self.press_page(page, 2, word)
                page.evaluate(
                    "()=>NOTICES.forEach(n=>{if(n.place==='chip')offerToLine(n);})"
                )  # the undo on the status line
                settle(page)
                for sel in (
                    "#status-dock .st-more",
                    '#doc .pv[data-page="2"] .pv-ref',
                ):
                    got = page.evaluate(EDGE_HITS, sel)
                    self.assertTrue(got and min(got) >= 44, (sel, got))
                page.tap("#status-dock .st-more")
                for sel in ("#status-list button.nt-act", "#status-list button.nt-x"):
                    got = page.evaluate(EDGE_HITS, sel)
                    self.assertTrue(got and min(got) >= 44, (sel, got))

    def test_a_first_save_moves_no_word_of_a_phones_line_in_its_place(self):
        """390x844, page 1's line in its place under the page: its state's row is as tall from the start as a text action
        makes it, so the first verdict's [이유 추가] and [판정 취소] do not push the words down (they dropped 25px)."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(false)")
        settle(page)
        page.evaluate(
            """()=>{const A=document.querySelector('#left'),l=document.querySelector('#doc .pv[data-page="1"]'),ar=A.getBoundingClientRect(); A.scrollTop+=l.getBoundingClientRect().top-(ar.top+ar.height*0.3);}"""
        )
        settle(page)
        self.assertFalse(
            page.evaluate("""document.querySelector('#doc .pv[data-page="1"]').classList.contains('stuck')""")
        )
        before = page.evaluate(WORDS_AT, 1)
        self.press_page(page, 1, "보류")
        after = page.evaluate(WORDS_AT, 1)
        self.assertEqual([y for _, y in after], [y for _, y in before])

    def test_a_narrow_desktop_line_is_stacked_before_its_first_save(self):
        """A mouse, the pages at a small zoom: a line narrower than the state a press brings beside its words is stacked
        while it still says '판정 없음', so the first save leaves every word where it was (it went from one row to three under
        the press, 91px, the words 59px down and 100-330px left)."""
        page = self.on("fig")
        for zoom in (
            0.9,
            0.8,
            0.7,
            0.6,
            0.5,
            0.45,
            0.4,
            0.35,
        ):  # the largest zoom at which page 2's line is narrower than that state
            page.evaluate("z=>{setScale(POINT_PX*z,false); ZOOMED=true}", zoom)
            settle(page)
            if page.evaluate(
                """()=>document.querySelector('#doc .pv[data-page="2"]').classList.contains('pv-stack')"""
            ):
                break
        page.evaluate(  # page 2 under the reading line, well inside it: its line names its figure before and after the press
            """()=>{const A=document.querySelector('#left'),ar=A.getBoundingClientRect(),p=document.getElementById('p2').getBoundingClientRect(); A.scrollTop+=p.top+p.height/2-(ar.top+readingDepth(A));}"""
        )
        settle(page)
        need = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'); return {w:l.getBoundingClientRect().width,stack:l.classList.contains('pv-stack'),need:measureStateNeed(l)};}"""
        )
        self.assertGreater(need["need"], 150, need)
        self.assertTrue(need["stack"], need)
        before = page.evaluate(WORDS_AT, 2)
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.mouse.click(*before[0])  # where the person's mouse is: no scroll before the press
        page.wait_for_function("()=>OPEN_ALL.length===1")
        page.evaluate(END_CHIPS)
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)
        after = page.evaluate(WORDS_AT, 2)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
        self.assertEqual([y for _, y in after], [y for _, y in before])
        for (bx, _), (ax, _) in zip(before, after, strict=True):
            self.assertLessEqual(abs(ax - bx), 16)  # the pressed word's check may widen it a little

    def test_a_sheets_banner_is_scrolled_clear_of_the_tool_bar(self):
        """390x844, the sheet open and its list scrolled: a banner put on top of the list is scrolled into view under the
        sheet's stuck tool bar, its first line readable (it stood under the bar, '핀 #1 메모를 저장하지 않았습니다' hidden)."""
        page = self.on("fig", n_open=0, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        for k in range(10):
            page.evaluate(
                "k=>{LAST_POINTER='touch'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:20,y0:20+k*8,x1:200,y1:26+k*8,frac:[0.05,0.05+k*0.02,0.4,0.015]});}",
                k,
            )
            page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
            page.fill("#note", "목록을 길게 %d" % k)
            page.evaluate("savePin()")
            page.wait_for_function("!COMPOSE.saving&&$('#composer').hidden")
        page.evaluate("setSide(true)")
        settle(page)
        page.evaluate("()=>{const r=document.querySelector('#right'); r.scrollTop=r.scrollHeight;}")
        settle(page)
        self.assertGreater(page.evaluate("document.querySelector('#right').scrollTop"), 40)
        page.evaluate(
            "()=>bannerNote(NOTICE_HOST.LIST,'핀 #1 메모를 저장하지 않았습니다 · 그사이 다른 곳에서 메모가 바뀌었습니다 — 지금 메모: 에이전트가 덧붙인 메모',NOTICE_KIND.WARN,{label:'내 메모로 덮어쓰기',fn:()=>{}})"
        )
        settle(page)
        got = page.evaluate(
            """()=>{const n=document.querySelector('#list>.nt-banner'),r=n.getBoundingClientRect(),bar=document.querySelector('#bar1').getBoundingClientRect(),h=document.elementFromPoint(r.left+r.width/2,r.top+4);
              return {below:r.top>=bar.bottom,top:!!h&&n.contains(h)};}"""
        )
        self.assertEqual(got, {"below": True, "top": True})

    def test_the_new_reading_page_stays_put_when_the_line_above_loses_its_name(self):
        """390x844: the lines are stacked and the reading line's figure name has a row of its own. The pages scroll so page 2
        becomes the reading page: page 1's line, above it, keeps that row's place (empty) - and page 2, under the reader's
        eyes, stays where it was on screen with no scroll of the area (the line lost the row, 23px, and moved page 2 up by
        as much; a two-finger zoom over page 2 then missed its anchor, ActualSize.test_each_page_keeps_its_own_line_badge_
        and_zoom_anchor failing 4 runs in 15 - and a scroll making up for it trapped a slow scroll at the page's end)."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(false)")
        page.evaluate(
            "()=>{setScale(PAGE_SCALE*2.5,false); ZOOMED=true; document.querySelector('#left').scrollTop=0;}"
        )  # page 1 taller than the reading depth
        settle(page)
        page.evaluate("stickReadingLine()")
        settle(page)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 1)
        got = page.evaluate(
            """()=>{const L=document.querySelector('#left'),p2=document.getElementById('p2'),l1=document.querySelector('#doc .pv[data-page="1"]');
              L.scrollTop+=p2.getBoundingClientRect().top-(L.getBoundingClientRect().top+20); const y=p2.getBoundingClientRect().top,h=l1.getBoundingClientRect().height;
              const st=L.scrollTop; stickReadingLine(); return {read:READING_LINE_PAGE,stack:l1.classList.contains('pv-stack'),shrank:h-l1.getBoundingClientRect().height,moved:p2.getBoundingClientRect().top-y,scrolled:L.scrollTop-st};}"""
        )
        self.assertEqual((got["read"], got["stack"]), (2, True), got)
        self.assertLess(abs(got["shrank"]), 0.5, got)  # the name's row keeps its place on the line above
        self.assertLess(abs(got["moved"]), 0.5, got)
        self.assertEqual(got["scrolled"], 0, got)


# Where page 2's save chip is: whether it stands on the line, whether it waits there unseen, whether the status line has its undo.
CHIP_AT = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'); return [!!l.querySelector(':scope>.nt-chip'),
  l.classList.contains('pv-chip-wait'), LINE.some(n=>n.undo&&!!n.act)];}"""


class LateFont(VerdictBase):
    """A web font arriving after the lines were measured (Codex review of the RC: the bundled interface font after the
    fallback face): the width of a fresh verdict's state is measured again and the lines fit themselves again."""

    def setUp(self):
        super().setUp()
        self.held_font: list | None = None  # a late face's file, held unanswered while a list
        self.faces = 0  # how many late faces the page was given

    def route(self, route):
        """Hold the late face's file (a slice of the bundled font asked for again under '?late') until release_font()."""
        rq = urlparse(route.request.url)
        if self.held_font is not None and rq.path.endswith(".woff2") and "late" in rq.query:
            self.held_font.append(route)
            return None
        return super().route(route)

    def release_font(self):
        held, self.held_font = self.held_font or [], None
        for r in held:
            super().route(r)

    def late_face(self, page):
        """Set the lines in a face whose file, held back until release_font(), has the digits and the Latin letters (slice 91 of
        the bundled font), and measure them in the fallback meanwhile: there their texts are wider. Each call is a face of its
        own, so its file is asked for anew."""
        self.held_font = []
        self.faces += 1
        page.evaluate(
            r"""n=>{const rules=[...document.styleSheets].flatMap(s=>{try{return [...s.cssRules].map(r=>[r.cssText,s.href]);}catch(e){return [];}});
              const [rule,sheet]=rules.find(([text])=>/\.91\.woff2/.test(text)),f=new URL(/url\("?([^")]+)/.exec(rule)[1],sheet).href;
              document.fonts.add(new FontFace('Late Face '+n,"url('"+f+(f.includes('?')?'&':'?')+"late="+n+"') format('woff2')"));
              const s=new CSSStyleSheet(); s.replaceSync("#doc .pv{font-family:'Late Face "+n+"',monospace}");
              document.adoptedStyleSheets=[...document.adoptedStyleSheets,s];}""",
            self.faces,
        )
        until(page, "document.fonts.status==='loading'")
        page.evaluate("()=>{STATE_NEED={key:'',w:0}; sizePageLines();}")

    def test_a_font_that_comes_late_measures_the_state_again(self):
        """The lines take a face whose file is still on its way: the fallback measures the state first; once the face is
        in, the kept width is the face's and every line is fitted to it. Kept from the fallback, a line near the threshold
        kept the fallback's rows, so the first save could still move its words."""
        page = self.on("fig")
        self.late_face(page)
        before = page.evaluate("""()=>measureStateNeed(document.querySelector('#doc .pv[data-page="1"]'))""")
        self.release_font()
        page.wait_for_function(
            "()=>document.fonts.status==='loaded'&&[...document.fonts].some(f=>f.family.includes('Late Face')&&f.status==='loaded')"
        )
        settle(page)
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),kept=STATE_NEED.w,rows=[...document.querySelectorAll('#doc .pv')].map(x=>x.className).join();
              STATE_NEED={key:'',w:0}; const fresh=measureStateNeed(l); sizePageLines(); return {kept,fresh,same:rows===[...document.querySelectorAll('#doc .pv')].map(x=>x.className).join()};}"""
        )
        self.assertNotEqual(before, got["fresh"])  # the fallback and the face set the state at different widths
        self.assertEqual((got["kept"], got["same"]), (got["fresh"], True))

    def test_a_save_that_waits_for_a_font_has_its_undo_as_soon_as_the_font_is_in(self):
        """1100 x 1100, of page 2's stacked line only the words over the window's end: a save's chip has no room there, and while a
        web font loads it waits for it unseen. The page's clock stands still, so nothing but the font's arrival can end the
        wait - its time running out cannot -: the face in, the status line has the undo. Safari's engine says that fonts begin
        to load and never that they are in, so there neither the save nor its [되돌리기] was seen for up to 3 seconds."""
        page = self.on("fig", clock=clock_now(), viewport={"width": 1100, "height": 1100})
        page.evaluate("setSide(true)")
        page.evaluate("setScale(440/META.pages[1].pt_w,false); ZOOMED=true")
        settle(page)
        self.late_face(page)
        page.evaluate(
            """()=>{const area=document.querySelector('#left'),words=document.querySelector('#doc .pv[data-page="2"]>.vd-btns');
              area.scrollTop+=words.getBoundingClientRect().bottom-(area.getBoundingClientRect().top+area.clientHeight-4);}"""
        )
        clock_still(page)
        page.locator(WORD % (2, "보류")).click()
        self.run_until_saved(page, 1)
        self.assertEqual(page.evaluate(CHIP_AT), [True, True, False])
        self.release_font()
        until(page, "LINE.some(n=>n.undo&&!!n.act)")
        self.assertEqual(page.evaluate(CHIP_AT), [False, False, True])


class LateFontWebKit(LateFont):
    """The same in Safari's engine, which has no event for a font that is in."""

    BROWSER_ENGINE = "webkit"

    # Unused objects and buffers, a pause after each lot: the engine collects its garbage, old objects too.
    GARBAGE = """async()=>{for(let lot=0;lot<20;lot++){const unused=[]; for(let i=0;i<30000;i++)unused.push({i,text:'x'+i});
      for(let i=0;i<4;i++)unused.push(new Uint8Array(2e7)); await new Promise(go=>setTimeout(go,10));}}"""

    def test_a_font_is_heard_of_after_one_that_was_long_on_its_way(self):
        """A face on its way for so long that the page's unused objects are collected meanwhile, then a second one: the lines are
        fitted to each as it comes. This engine collects the FontFaceSet object too when no script holds it, and the listeners on
        it go with it: on a slow connection or a busy phone no font after the first was heard of."""
        page = self.on("fig")
        for long_on_its_way in (True, False):
            with self.subTest(face=self.faces + 1):
                self.late_face(page)
                fallback = page.evaluate("STATE_NEED.w")
                if long_on_its_way:
                    page.evaluate(self.GARBAGE)
                self.release_font()
                until(page, "document.fonts.status==='loaded'")
                settle(page)
                self.assertLess(page.evaluate("STATE_NEED.w"), fallback)


class LateFontFirefox(LateFont):
    """The same in Firefox."""

    BROWSER_ENGINE = "firefox"


class Keys(VerdictBase):
    """1-5 press the words on the line of the page under the reading line: a confirm word twice; never in a text field, a
    dialog or while a selection is being written."""

    def reading(self, page, n):
        """The viewer showing page n's top at the PDF area's top: the reading line is on page n."""
        page.evaluate(SCROLL, [n, "top"])
        settle(page)
        self.assertEqual(page.evaluate("KEYED_PAGE"), n)

    def count(self):
        return len(self.pins())

    def test_keys_press_the_reading_pages_words_and_say_so(self):
        """Page 2 under the reading line: its buttons carry the keys (data-kn 1-3, aria-keyshortcuts, '단축키 N' in the
        tip, the confirm word's '(두 번)'), page 1's none. 2 saves 보류 about page 2's figure (B3)."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        self.reading(page, 2)
        keys = """n=>[...document.querySelectorAll('#doc .pv[data-page="'+n+'"] button.vd-b')].map(b=>[b.dataset.kn||null,b.getAttribute('aria-keyshortcuts'),b.dataset.tip])"""
        self.assertEqual([k[:2] for k in page.evaluate(keys, 2)], [["1", "1"], ["2", "2"], ["3", "3"]])
        self.assertTrue(page.evaluate(keys, 2)[0][2].endswith("단축키 1"))
        self.assertTrue(page.evaluate(keys, 2)[2][2].endswith("단축키 3 (두 번)"))
        self.assertEqual([k[:2] for k in page.evaluate(keys, 1)], [[None, None]] * 3)
        before = set(self.pins())
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        (new,) = set(self.pins()) - before
        pin = self.pins()[new]
        self.assertEqual((pin["verdict"], pin["page"], pin["el"]["path"]), ("보류", 2, ["B3"]))

    def test_a_touch_screen_neither_draws_nor_says_the_keys(self):
        """A 390x844 touch screen, page 2 under the reading line: its words still answer 1-3 (data-kn), but no key mark is
        drawn after them, no description ends in '단축키 N' and no button carries aria-keyshortcuts - a long press on a
        phone read '… · 단축키 1' for a key it has none of (#315). The test above holds the desktop's."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        self.reading(page, 2)
        got = page.evaluate(
            """()=>[...document.querySelectorAll('#doc .pv[data-page="2"] button.vd-b')].map(b=>[b.dataset.kn||null,
              b.getAttribute('aria-keyshortcuts'),b.dataset.tip||'',getComputedStyle(b,'::after').content])"""
        )
        self.assertEqual([k[0] for k in got], ["1", "2", "3"])
        self.assertEqual([k[1] for k in got], [None] * 3)
        self.assertTrue(all(k[2] for k in got))  # each has its description, only without the key
        self.assertEqual([k[2] for k in got if "단축키" in k[2]], [])
        # No key mark: the button's ::after is its 44px hit box (content ''), not the key.
        self.assertEqual([k[3] for k in got if k[0] in k[3]], [])

    def test_a_confirm_word_takes_its_key_twice(self):
        """3 (삭제, a confirm word) arms the button - '삭제 확정' - and saves nothing; 3 again saves 삭제."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        self.reading(page, 2)
        page.keyboard.press("3")
        settle(page)
        self.assertEqual(self.count(), 0)
        self.assertEqual(
            page.evaluate(
                """()=>document.querySelector('#doc .pv[data-page="2"] button[data-key="삭제"] .lbl').textContent"""
            ),
            "삭제 확정",
        )
        page.keyboard.press("3")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["삭제"])

    def test_keys_rest_in_a_text_field_a_dialog_and_while_writing(self):
        """1 typed into the page field, pressed with the help open, and pressed with a selection's composer open saves
        nothing; the key hints go while the composer is open."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        self.reading(page, 2)
        page.click("#section-page")
        page.keyboard.press("1")
        settle(page)
        self.assertEqual(page.input_value("#page-pop-in"), "1")
        page.keyboard.press("Escape")
        page.evaluate("openHelp()")
        settle(page)
        page.keyboard.press("1")
        settle(page)
        page.evaluate("document.querySelector('#help').close()")
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:2,pdf_build:META.pages_build,x0:50,y0:50,x1:300,y1:120,frac:[0.08,0.06,0.5,0.15]});}"
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        page.evaluate("document.activeElement.blur()")
        settle(page)
        self.assertEqual(page.evaluate("KEYED_PAGE"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('#doc .pv button[data-kn]').length"), 0)
        page.keyboard.press("1")
        settle(page)
        self.assertEqual(self.count(), 0)

    def test_a_key_right_after_a_scroll_acts_on_the_new_reading_page(self):
        """3 arms 삭제 on page 1; the area scrolls to page 2 and 3 comes before the next frame: nothing is saved - page 1's
        armed word is not confirmed - and the key arms page 2's 삭제."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        self.reading(page, 1)
        page.keyboard.press("3")
        settle(page)
        self.assertEqual(page.evaluate("ARMED_VERDICT&&ARMED_VERDICT.page"), 1)
        got = page.evaluate(
            """([s])=>{const L=document.querySelector('#left'), lr=L.getBoundingClientRect(), r=document.getElementById('p2').getBoundingClientRect();
              L.scrollTop += r.top - lr.top;   // no frame runs before the key
              const keysWere = KEYED_PAGE;
              document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'3',bubbles:true,cancelable:true}));
              return {armed: ARMED_VERDICT&&ARMED_VERDICT.page, keysWere};}""",
            [0],
        )
        self.assertEqual(got, {"armed": 2, "keysWere": 1})
        settle(page)
        self.assertEqual(self.count(), 0)
        label = """n=>document.querySelector('#doc .pv[data-page="'+n+'"] button[data-key="삭제"] .lbl').textContent"""
        self.assertEqual([page.evaluate(label, 1), page.evaluate(label, 2)], ["삭제", "삭제 확정"])

    def test_a_key_after_a_zoom_saves_on_the_page_the_screen_marks(self):
        """1100 x 620 at the document's top, Ctrl+- pressed six times: page 2 comes under the reading line and nothing scrolls.
        Its line is the one marked as read, the position says '2 / 2쪽', and the key 1 saves 채택 on it; [폭 맞춤], which
        scrolls nothing either, brings the marks back to page 1. They stayed on page 1 through the zoom, and the key saved
        on page 2 all the same."""
        page = self.on("fig", viewport={"width": 1100, "height": 620})
        marks = """()=>({read:[...document.querySelectorAll('#doc .pv.reading')].map(l=>Number(l.dataset.page)), keyed:KEYED_PAGE,
          position:document.querySelector('#section-page-t').textContent, scroll:document.querySelector('#left').scrollTop})"""
        first = {"read": [1], "keyed": 1, "position": "1 / 2쪽", "scroll": 0}
        self.assertEqual(page.evaluate(marks), first)
        for _ in range(6):
            page.keyboard.press("Control+-")
            settle(page)
        self.assertEqual(page.evaluate(marks), {"read": [2], "keyed": 2, "position": "2 / 2쪽", "scroll": 0})
        page.keyboard.press("1")
        until(page, "OPEN_ALL.length===1&&!SAVING_LINES.size")
        self.assertEqual([(pin["verdict"], pin["page"]) for pin in self.pins().values()], [("채택", 2)])
        page.evaluate("fitToWidth()")
        settle(page)
        self.assertEqual(page.evaluate(marks), first)

    def test_the_last_page_is_the_one_read_at_the_documents_end(self):
        """The document scrolled to its end on a phone whose browser shows its bars (390 x 664) and in a narrow window (600 x 560): the
        last figure has gone over the reading line, and what stands there is its line. The position names the last page, that
        line is the one marked as read, and the key 1 saves on it. The position fell back to page 1 there ('1/2'), no line was
        marked, and the key did nothing. With the pages not shown no page is read."""
        at = """()=>{const area=document.querySelector('#left'),r=area.getBoundingClientRect();
          return {past:document.getElementById('p2').getBoundingClientRect().bottom<=r.top+readingDepth(area),
            read:[...document.querySelectorAll('#doc .pv.reading')].map(l=>Number(l.dataset.page)), page:pageUnderReadingLine(),
            position:[document.querySelector('#btn-pos-p').textContent, document.querySelector('#section-page-t').textContent]};}"""
        for name, device in (
            ("phone", {"viewport": {"width": 390, "height": 664}, "is_mobile": True, "has_touch": True}),
            ("window", {"viewport": {"width": 600, "height": 560}}),
        ):
            with self.subTest(name=name):
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page = self.on("fig", **device)
                page.evaluate("()=>{const area=document.querySelector('#left'); area.scrollTop=area.scrollHeight;}")
                settle(page)
                self.assertEqual(
                    page.evaluate(at), {"past": True, "read": [2], "page": 2, "position": ["2/2", "2 / 2쪽"]}
                )
                until(page, "!isAutoScrolling()")
                page.keyboard.press("1")
                until(page, "OPEN_ALL.length===1&&!SAVING_LINES.size")
                saved = [(pin["verdict"], pin["page"]) for pin in self.pins().values() if pin["state"] == "open"]
                self.assertEqual(saved, [("채택", 2)])
                page.evaluate("()=>{document.querySelector('#left').style.display='none';}")
                self.assertEqual(page.evaluate("[pageUnderReadingLine(), readingSpot()]"), [0, None])
                page.context.close()

    def test_a_keys_armed_word_goes_when_the_reading_page_changes(self):
        """3 arms 삭제 on page 1; scrolling page 2 under the reading line lets it go - 3 then arms page 2, saving nothing."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        self.reading(page, 1)
        page.keyboard.press("3")
        settle(page)
        self.reading(page, 2)
        self.assertIsNone(page.evaluate("ARMED_VERDICT"))
        page.keyboard.press("3")
        settle(page)
        self.assertEqual((self.count(), page.evaluate("ARMED_VERDICT&&ARMED_VERDICT.page")), (0, 2))


class FigureTarget(VerdictBase):
    """On a figure document a verdict is about the figure, el.path[0] (ADR-0022): the composer saves it so and the page line
    counts legacy element verdicts so; a verdict card names its figure."""

    def element_verdict(self, key):
        """An element verdict pin (the July cell, el.path B2 > B2/calendar > B2/calendar/m07) as an older viewer saved it,
        made through the handler by Alice; its id."""
        meta = self.call("GET", "/api/meta?doc=fig")[1]
        w, h = meta["pages"][0]["pt_w"], meta["pages"][0]["pt_h"]
        x, y, dw, dh = helpers_figure.CELL_DRAG
        code, d = self.call(
            "POST",
            "/api/pick",
            {
                "doc": "fig",
                "page": 1,
                "x0": x * w,
                "y0": y * h,
                "x1": (x + dw) * w,
                "y1": (y + dh) * h,
                "frac": [x, y, x + dw, y + dh],
                "pdf_build": meta["pages_build"],
            },
        )
        self.assertEqual(code, 200, d)
        body = {k: d[k] for k in helpers_figure.SAVE_LINE if d.get(k) is not None}
        body.update(scope=d["default_level"], doc="fig", note="", verdict=key)
        self.assertEqual(body["el"]["path"][0], "B2")
        self.assertGreater(len(body["el"]["path"]), 1)
        code, out = self.call("POST", "/api/pin", body)
        self.assertEqual(code, 200, out)
        return out["id"]

    def test_the_composers_verdict_on_an_element_is_the_figures(self):
        """The July cell picked with a note, 채택 in the composer: the pin is about the figure - el.path ['B2'] - with the
        note, and page 1's line shows it. The row's lead names the figure ('· Deployment calendar 전체'). The save carries the
        version of the script the pick counted its lines in."""
        page = self.on("fig")
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:p[0]*META.pages[0].pt_w,y0:p[1]*META.pages[0].pt_h,"
            "x1:(p[0]+p[2])*META.pages[0].pt_w,y1:(p[1]+p[3])*META.pages[0].pt_h,frac:p});}",
            list(helpers_figure.CELL_DRAG),
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        self.assertEqual(page.evaluate("COMPOSE.current.elSel.path.length"), 3)
        # the lead names the figure whose verdict it is - the page's, whatever element of it is selected
        self.assertEqual(
            page.evaluate("document.querySelector('#c-verdict-l').textContent"),
            "판정 바로 저장 · Deployment calendar 전체",
        )
        page.fill("#note", "the July cell is off")
        counted = page.evaluate("COMPOSE.current.src_mtime")
        self.assertIsNotNone(counted)
        with page.expect_request(lambda request: urlparse(request.url).path == "/api/pin") as save:
            page.locator('#c-verdict-row button[data-key="채택"]').click()
        self.assertEqual(save.value.post_data_json.get("src_mtime"), counted)
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual(
            (pin["verdict"], pin["note"], pin["el"]["id"], pin["el"]["path"]),
            ("채택", "the July cell is off", "B2", ["B2"]),
        )
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(pin["id"]))

    def test_the_line_counts_an_element_verdict_as_its_figures(self):
        """An older element verdict on the July cell is page 1's verdict on its line; a newer 채택 from the line supersedes
        it - the line shows the new one with '이전 1건', the element verdict's card reads '이전 판정 · #N로 대체됨'."""
        old = self.element_verdict("보류")
        page = self.on("fig", n_open=1)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(old))
        self.assertTrue(page.evaluate(LINE, 1)["text"].startswith("판정 #%d 보류" % old))
        new = self.press_page(page, 1, "채택")
        line = page.evaluate(LINE, 1)
        self.assertEqual(line["pin"], str(new))
        self.assertIn("이전 1건", line["text"])
        self.assertIn(
            "#%d" % new,
            page.evaluate("id=>document.querySelector('#list .pin.card[data-id=\"'+id+'\"] .vd-old').textContent", old),
        )

    def test_a_verdict_card_names_its_figure(self):
        """A verdict about page 1's figure names 'Deployment calendar' (its map title) on its card; one about page 2's
        'Review flow'; an older element verdict names its figure too."""
        old = self.element_verdict("보류")
        page = self.on("fig", n_open=1)
        one = self.press_page(page, 1, "채택")
        two = self.press_page(page, 2, "보류")
        name = "id=>{const e=document.querySelector('#list .pin.card[data-id=\"'+id+'\"] .tags .vd-target'); return e&&e.textContent;}"
        self.assertEqual(
            [page.evaluate(name, i) for i in (one, two, old)],
            ["Deployment calendar", "Review flow", "Deployment calendar"],
        )


class LineDetails(VerdictBase):
    """One save chip at a time, a failed save said under its line, 44px words on a phone, and pages that take no verdict."""

    def test_only_the_newest_save_chip_shows(self):
        """채택 on page 1's line, then 보류 on page 2's: one chip on the pages, on page 2's line; page 1's undo went to the
        status line, still offered, and names the figure in its title ('#N 채택 판정 저장됨 · Deployment calendar')."""
        page = self.on("fig")
        page.evaluate(
            "setScale(POINT_PX*2,false); ZOOMED=true"
        )  # page 2's line wide enough to hold a chip (placeLineChips)
        settle(page)
        one = self.press_page(page, 1, "채택")
        self.press_page(page, 2, "보류")
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#doc .nt-chip')].map(c=>c.parentElement.dataset.page)"), ["2"]
        )
        self.assertTrue(page.evaluate("id=>LINE.some(n=>n.undo&&!!n.act&&n.title.includes('#'+id))", one))
        # ...naming the figure in its title, which the folded line shows ('#N 채택 판정 저장됨 · Deployment calendar +1')
        self.assertTrue(
            page.evaluate("id=>LINE.some(n=>n.title==='#'+id+' 채택 판정 저장됨 · Deployment calendar')", one),
            page.evaluate("LINE.map(n=>n.title)"),
        )

    def test_a_failed_save_is_said_under_the_line_that_was_pressed(self):
        """The network loses page 1's save: its line says '판정 저장 실패 — …' under its buttons, page 2's says nothing;
        the next press that saves takes it away."""
        page = self.on("fig")
        self.fail_pin = 1
        page.locator('#doc .pv[data-page="1"] button[data-key="채택"]').click()
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-err:not([hidden])')
        settle(page)
        self.assertTrue(
            page.evaluate(
                """()=>document.querySelector('#doc .pv[data-page="1"] .pv-err:not([hidden])').textContent"""
            ).startswith("판정 저장 실패 — ")
        )
        self.assertEqual(
            page.evaluate("""()=>document.querySelectorAll('#doc .pv[data-page="2"] .pv-err:not([hidden])').length"""),
            0,
        )
        self.press_page(page, 1, "채택")
        self.assertEqual(page.evaluate("""()=>document.querySelectorAll('#doc .pv .pv-err:not([hidden])').length"""), 0)

    def test_a_phones_verdict_words_are_44px_tall(self):
        """390x844: every word on a page line and in the composer's row is drawn 44px tall."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        heights = "sel=>[...document.querySelectorAll(sel)].map(b=>Math.round(b.getBoundingClientRect().height))"
        self.assertEqual(page.evaluate(heights, '#doc .pv[data-page="1"] button.vd-b'), [44, 44, 44])
        page.evaluate(
            "LAST_POINTER='touch'; pick({doc:'fig',page:2,pdf_build:META.pages_build,x0:50,y0:50,x1:300,y1:120,frac:[0.08,0.06,0.5,0.15]})"
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        settle(page)
        self.assertEqual(page.evaluate(heights, "#c-verdict-row button.vd-b"), [44, 44, 44])

    def test_a_page_the_map_says_takes_no_verdict_has_no_line_and_no_composer_words(self):
        """The map marks page 2 "verdict": false: meta says so, page 2 has no line while page 1 keeps its, a selection on
        page 2 offers no verdict words (one on page 1 does), and a key there saves nothing and says '이 쪽은 판정을 받지
        않습니다' on the status line."""
        fmap = helpers_figure.viewer_map()
        fmap["pages"][1]["verdict"] = False
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, fmap)
        meta = self.call("GET", "/api/meta?doc=fig")[1]
        self.assertEqual([p.get("verdict") for p in meta["pages"]], [None, False])
        self.assertEqual([p.get("title") for p in meta["pages"]], ["Deployment calendar", "Review flow"])
        page = self.on("fig")
        self.assertIsNotNone(page.evaluate(LINE, 1))
        self.assertIsNone(page.evaluate(LINE, 2))
        pick2 = "LAST_POINTER='mouse'; pick({doc:'fig',page:2,pdf_build:META.pages_build,x0:50,y0:50,x1:300,y1:120,frac:[0.08,0.06,0.5,0.15]})"
        page.evaluate(pick2)
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        settle(page)
        self.assertTrue(page.evaluate("document.querySelector('#c-verdict-row').hidden"))
        page.keyboard.press("Escape")
        page.evaluate(
            "p=>{LAST_POINTER='mouse'; pick({doc:'fig',page:1,pdf_build:META.pages_build,x0:p[0]*META.pages[0].pt_w,y0:p[1]*META.pages[0].pt_h,"
            "x1:(p[0]+p[2])*META.pages[0].pt_w,y1:(p[1]+p[3])*META.pages[0].pt_h,frac:p});}",
            list(helpers_figure.CELL_DRAG),
        )
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        settle(page)
        self.assertFalse(page.evaluate("document.querySelector('#c-verdict-row').hidden"))
        page.keyboard.press("Escape")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        self.assertEqual(page.evaluate("KEYED_PAGE"), 0)
        page.keyboard.press("1")
        settle(page)
        self.assertEqual(self.pins(), {})
        self.assertTrue(page.evaluate("LINE.some(n=>n.title==='이 쪽은 판정을 받지 않습니다')"))


REASON = """n=>{const f=document.querySelector('#doc .pv[data-page="'+n+'"] .pv-reason');
  return f?{focused: document.activeElement===f, value: f.value, placeholder: f.placeholder}:null;}"""


# The words of page n's [이유 추가] / 'Enter 이유 쓰기' button, spaces folded.
ADD_TEXT = """n=>{const b=document.querySelector('#doc .pv[data-page="'+n+'"] button.pv-add'); return b?b.textContent.replace(/\\s+/g,' ').trim():null;}"""
# Where the focus is: the page of the line that holds it (0 for none) and its control's data-act.
FOCUS_AT = """()=>{const a=document.activeElement,l=a&&a.closest&&a.closest('#doc .pv'); return [l?Number(l.dataset.page):0, a&&a.dataset?a.dataset.act||null:null];}"""


def open_reason(page, n, tap=False):
    """Press (or tap, on a touch screen) the reason of page n's line - [이유 추가], its saved reason or its kept draft - and
    wait for the popover; returns its field, which has the focus."""
    line = '#doc .pv[data-page="%d"]' % n
    opener = page.locator(line + ' [data-act="pv-reason-open"]')
    opener.tap() if tap else opener.click()
    field = page.locator(line + " .pv-pop .pv-reason")
    field.wait_for()
    return field


class Reason(VerdictBase):
    """A reason with a verdict, in place: after a page-line save a popover over that line takes an optional text; Enter
    saves it as the pin's note, Esc or moving on leaves the verdict alone. A save opens nothing by itself: its line offers
    the way to the reason, [이유 추가] after a click and 'Enter 이유 쓰기' after a key."""

    def note(self, pid):
        return self.pins()[pid]["note"]

    def test_after_a_click_the_field_waits_and_enter_saves_the_reason(self):
        """A click on 채택: the pin is saved at once (note ''), no field opens - the line offers [이유 추가]. Pressed, the
        popover opens over the line with the focus ('이유 (선택)'); typed into and Enter, the text is the pin's note, shown
        on the line (a check and its first line) and on its card; the popover goes."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        self.assertEqual(self.note(pid), "")
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertEqual(page.locator('#doc .pv[data-page="1"] button.pv-add').inner_text(), "이유 추가")
        open_reason(page, 1)
        got = page.evaluate(REASON, 1)
        self.assertEqual((got["focused"], got["placeholder"]), (True, "이유 (선택)"))
        page.keyboard.type("축 이름이 길다")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        self.assertEqual(self.note(pid), "축 이름이 길다")
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertEqual(
            page.evaluate("""()=>document.querySelector('#doc .pv[data-page="1"] .pv-note').textContent"""),
            "축 이름이 길다",
        )
        self.assertIn(
            "축 이름이 길다",
            page.evaluate("id=>document.querySelector('#list .pin.card[data-id=\"'+id+'\"] .note').textContent", pid),
        )

    def test_after_a_key_enter_opens_the_field_and_digits_typed_are_text(self):
        """2 on the reading page saves 보류 and opens nothing - the line offers 'Enter 이유 쓰기'. Enter opens the popover with
        the focus; '3번 패널 범례' typed there is text, its leading digit too, and Enter saves it as the new pin's note."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 2))
        self.assertEqual(page.evaluate(ADD_TEXT, 2), "Enter 이유 쓰기")
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="2"] .pv-pop .pv-reason')
        self.assertTrue(page.evaluate(REASON, 2)["focused"])
        page.keyboard.type("3번 패널 범례")
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.some(p=>p.note)")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual((pin["verdict"], pin["note"]), ("보류", "3번 패널 범례"))

    def test_esc_skips_the_reason(self):
        """1, Enter, then Esc: the popover goes and the focus stays on its own page - on the line's 'Enter 이유 쓰기', not the
        PDF area (from which Tab went to the first page's line) - and the pin has no note."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        self.assertTrue(page.evaluate(REASON, 1)["focused"])
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        (pin,) = self.pins().values()
        self.assertEqual(pin["note"], "")

    def test_a_confirm_word_saves_on_its_second_press_and_enter_opens_the_field(self):
        """3 arms 삭제 - nothing saved; 3 again saves, opening nothing; Enter opens the field with the focus."""
        page = self.on("fig")
        page.keyboard.press("3")
        settle(page)
        self.assertEqual(len(self.pins()), 0)
        page.keyboard.press("3")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        self.assertTrue(page.evaluate(REASON, 1)["focused"])

    def test_the_undo_takes_the_field_with_the_pin(self):
        """채택 clicked, a reason typed but not saved, then the chip's [되돌리기]: the pin is withdrawn and the popover goes
        with it - nothing is written to the dropped pin (the draft is kept for the status line's [되돌리기], ReasonDrafts)."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("나중에")
        page.locator('#doc .pv[data-page="1"]>.nt-chip [data-act="notice-act"]').click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertNotIn(pid, self.pins())
        _, trash = self.call("GET", "/api/pins/dropped")
        self.assertEqual([p.get("note") for p in trash["dropped"] if p["id"] == pid], [""])

    def test_on_a_phone_the_field_waits_for_a_tap_and_stays_above_the_keyboard(self):
        """390x844: a tap on 채택 does not raise the keyboard (no field opens); [이유 추가] tapped and the keyboard up (the
        layout 300px shorter), the field and the line's words are on screen and pressable."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(false)")
        page.evaluate("setScale(POINT_PX*1.2,false); ZOOMED=true")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        self.press_page(page, 2, "채택")
        self.assertIsNone(page.evaluate(REASON, 2))
        page.tap('#doc .pv[data-page="2"] button.pv-add')
        page.wait_for_selector('#doc .pv[data-page="2"] .pv-pop .pv-reason')
        page.set_viewport_size({"width": 390, "height": 544})
        settle(page)
        self.assertTrue(page.evaluate(REASON, 2)["focused"])
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] .pv-reason'))
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] button[data-key="보류"]'))

    def test_a_second_save_moves_the_draft_to_the_new_verdict(self):
        """'첫째 이유' typed for 채택 (no Enter), then 보류 on the same line: nothing is written to the 채택 pin - the draft
        moves to the new verdict, whose popover holds it and says where it goes ('판정 #2 보류 이유 · #1 채택에서 옮김',
        '저장 안 됨'); Enter writes it to 보류 and the status line says so, result first."""
        page = self.on("fig")
        one = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("첫째 이유")
        two = self.press_page(page, 1, "보류")
        got = page.evaluate(POP, 1)
        self.assertEqual(
            (got["value"], got["to"], got["state"]),
            ("첫째 이유", "판정 #%d 보류 이유 · #%d 채택에서 옮김" % (two, one), "저장 안 됨"),
        )
        self.assertEqual(
            page.evaluate("""()=>document.querySelector('#doc .pv[data-page="1"] .pv-reason').dataset.pin"""), str(two)
        )
        self.assertEqual(self.note(one), "")
        page.click('#doc .pv[data-page="1"] .pv-reason')
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=two)
        settle(page)
        self.assertEqual((self.note(one), self.note(two)), ("", "첫째 이유"))
        self.assertTrue(
            page.evaluate(
                "id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 보류'&&n.desc==='Deployment calendar')", two
            )
        )

    def test_reading_another_page_closes_the_field_and_keeps_its_text(self):
        """2 on page 2 and '범례' typed: no line shows key marks while the field holds text. Scrolled so page 1 is read:
        the popover closes, '범례' is page 2's pin's note ('이유 저장됨 · 판정 #1 보류 — Review flow'), the focus is on the
        PDF area and page 1's line has the keys."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="2"] .pv-pop .pv-reason')
        page.keyboard.type("범례")
        settle(page)
        self.assertEqual(page.evaluate("document.querySelectorAll('#doc .pv button[data-kn]').length"), 0)
        page.evaluate(SCROLL, [1, "top"])
        page.wait_for_function("OPEN_ALL.some(p=>p.note)")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual(pin["note"], "범례")
        self.assertIsNone(page.evaluate(REASON, 2))
        self.assertTrue(page.evaluate("LINE.some(n=>n.title==='이유 저장됨 · 판정 #1 보류'&&n.desc==='Review flow')"))
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        self.assertEqual(
            page.evaluate("document.querySelectorAll('#doc .pv[data-page=\"1\"] button[data-kn]').length"), 3
        )

    def test_another_document_closes_the_field_and_coming_back_does_not_reopen_it(self):
        """'다른 문서로' typed (no Enter), then the PDF document and back: the text is the pin's note, and the figure's
        page 1 line has no field."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("다른 문서로")
        page.evaluate("k=>switchDoc(k)", "rv")
        page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'")
        settle(page)
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
        settle(page)
        self.assertEqual(self.note(pid), "다른 문서로")
        self.assertIsNone(page.evaluate(REASON, 1))

    def test_a_rebuild_keeps_the_field_and_its_text(self):
        """A reason being typed when a new build of the figure comes: the field and its text stay; Enter saves it."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("새 빌드 전")
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, helpers_figure.viewer_map())
        page.evaluate("refreshDoc()")
        page.wait_for_function("b=>META.pages_build===b", arg=helpers_figure.BUILD2)
        settle(page)
        self.assertEqual(page.evaluate(REASON, 1)["value"], "새 빌드 전")
        page.click('#doc .pv[data-page="1"] .pv-reason')
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        self.assertEqual(self.note(pid), "새 빌드 전")

    def test_where_the_keyboard_is_measured_the_line_is_not_raised_twice(self):
        """A phone browser that measures the keyboard (visualViewport: --kb 300px, the page 300px shorter) instead of
        resizing the layout: the floating line stands 4px over the sheet's bar, which rides on the keyboard, and wholly
        above the keyboard."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(false)")
        page.evaluate(
            "()=>{const R=document.documentElement.style,h=document.documentElement.clientHeight; R.setProperty('--kb','300px'); R.setProperty('--vvh',(h-300)+'px');}"
        )
        settle(page)  # the PDF area 300px shorter re-fits the pages first; the zoom chosen after it stays (ZOOMED)
        page.evaluate("setScale(POINT_PX*1.2,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [2, "mid"])
        settle(page)
        got = page.evaluate(FLOAT, 2)
        cover = page.evaluate("document.querySelector('#right').getBoundingClientRect().top")
        self.assertTrue(got["stuck"], got)
        self.assertAlmostEqual(got["line"]["bottom"], cover - TOUCH_GAP, delta=1)
        self.assertLessEqual(got["line"]["bottom"], 844 - 300)

    def test_the_floating_edge_shows_in_the_light_theme(self):
        """The floating line's 1px separator is the strong border, not the PDF area's own grey."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        page.evaluate(SCROLL, [2, "mid"])
        settle(page)
        got = page.evaluate(
            """()=>{const l=document.querySelector('#doc .pv.stuck'), cs=getComputedStyle(document.documentElement);
              const probe=document.createElement('i'); probe.style.color='var(--border-strong)'; document.body.appendChild(probe);
              const c=getComputedStyle(probe).color; probe.remove(); return {shadow:getComputedStyle(l).boxShadow, strong:c, bg:getComputedStyle(document.body).backgroundColor};}"""
        )
        self.assertIn(got["strong"], got["shadow"])
        self.assertNotEqual(got["strong"], got["bg"])


# Page n's bottom, its line's top and its open popover's top on screen, where the next page lies in the pages' flow
# (scrollTop added), whether the line floats, and the room its block holds (#345).
ROOM_AT = """n => {const L=document.querySelector('#left'),T=L.scrollTop,lr=L.getBoundingClientRect(),pg=document.getElementById('p'+n),
  nx=document.getElementById('p'+(n+1)),l=document.querySelector('#doc .pv[data-page="'+n+'"]'),pop=l.querySelector(':scope>.pv-pop'),
  R=e=>e.getBoundingClientRect();
  const st=document.getElementById('section-strip'),sr=st&&st.getClientRects().length?R(st):null;
  return {page:R(pg).bottom, line:R(l).top, lineBottom:R(l).bottom, pop:pop?R(pop).top:null, popBottom:pop?R(pop).bottom:null,
    next:nx?R(nx).top+T:null, area:lr.top+L.clientHeight, shows:sr&&sr.top<=lr.top+1?Math.max(lr.top,sr.bottom):lr.top,
    stuck:l.classList.contains('stuck'), roomy:l.parentElement.classList.contains('pv-roomy'), top:l.style.getPropertyValue('--pv-hold')};}"""
# Scrolls so that page n's line, in its own place under the page, ends `left` px over where the end of what the PDF area shows
# leaves a floating line's: below 0 it floats. h: its height without the row of a failed save.
STAND = """([n, left, h]) => {const L=document.querySelector('#left'),l=document.querySelector('#doc .pv[data-page="'+n+'"]'),R=e=>e.getBoundingClientRect(),
  V=(e,p)=>parseFloat(getComputedStyle(e).getPropertyValue(p))||0;
  L.scrollTop+=R(document.getElementById('p'+n)).bottom+8+(h||R(l).height)-(R(L).top+L.clientHeight-V(document.body,'--pv-inset')-V(l,'--pv-gap')-left);}"""
# What page n's line shows of its state: whether it keeps to its first row (.pv-lean) and the controls that are seen.
SHOWS = """n => {const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),
  seen=[...l.querySelectorAll('.pv-t button,.pv-t .pv-ref')].filter(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden');
  return [l.classList.contains('pv-lean'),seen.map(e=>e.textContent.replace(/\\s+/g,' ').trim())];}"""
FOLD_INNER = {"viewport": {"width": 673, "height": 841}, "is_mobile": True, "has_touch": True}
# The layers of page n's line's box-shadow that lie under it (a positive y offset): [colour, y] each.
EDGE_BELOW = """n => {const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),v=getComputedStyle(l).boxShadow; if(v==='none')return [];
  return v.split(/,(?![^(]*\\))/).map(x=>x.trim()).map(x=>{const c=(x.match(/^(rgba?\\([^)]*\\)|#[0-9a-f]+|[a-z]+)/i)||[''])[0],
    n=x.slice(c.length).trim().split(/\\s+/).map(parseFloat); return [c,n[1]];}).filter(([,y])=>y>0);}"""
# The strong border token's colour as a computed box-shadow colour.
BORDER_STRONG = """()=>{const e=document.createElement('div'); e.style.boxShadow='0 1px 0 var(--border-strong)'; document.body.appendChild(e);
  const v=getComputedStyle(e).boxShadow; e.remove(); return (v.match(/^(rgba?\\([^)]*\\)|#[0-9a-f]+)/i)||[''])[0];}"""


class ReasonRoom(VerdictBase):
    """The page's end scrolls clear of an open reason popover (#345): the popover stands above its line, and at the page's
    end it covered the page's last lines - a figure's caption - however far the pages scrolled. While it is open, the
    line and the popover stay where they are as the page's end comes up from under them by what they cover; opening and
    closing move nothing, and no page moves in the flow."""

    def scroll(self, page, dy):
        page.evaluate("d=>{document.querySelector('#left').scrollTop+=d}", dy)
        settle(page)
        return page.evaluate(ROOM_AT, 1)

    def at_end(self, page, tap=False):
        """Page 1 at 150% of the print size, its end 300px above the area's bottom (the line in its place under it, clear
        of a touch screen's sheet bar), 보류 saved and the reason popover open; what ROOM_AT read just before and just
        after it opened."""
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [1, "end"])
        self.scroll(page, 200)
        self.press_page(page, 1, "보류")
        page.evaluate(END_CHIPS)  # the save chip's window over: the line at the height it keeps
        settle(page)
        before = page.evaluate(ROOM_AT, 1)
        self.assertFalse(before["stuck"], before)
        open_reason(page, 1, tap=tap)
        settle(page)
        return before, page.evaluate(ROOM_AT, 1)

    def test_at_the_pages_end_the_page_scrolls_clear_and_nothing_moves(self):
        """The line in its place under page 1: the opened popover covers the page's end, and nothing moves as it opens.
        Scrolled on by what it covers, the page's end is clear above it while the line and the popover stay - floating
        over the gap - and page 2 has not moved in the flow. Esc closes it with nothing moving; scrolled back, the line is
        in its place under the page again and the room is gone."""
        page = self.on("fig")
        before, opened = self.at_end(page)
        for k in ("page", "line", "next"):
            self.assertAlmostEqual(opened[k], before[k], delta=0.5, msg=k)
        covered = opened["page"] - opened["pop"]
        self.assertGreater(covered, 20, opened)
        clear = self.scroll(page, round(covered))
        self.assertLessEqual(clear["page"], clear["pop"] + 0.5, clear)
        self.assertAlmostEqual(clear["line"], opened["line"], delta=1, msg=clear)
        self.assertTrue(clear["stuck"], clear)
        self.assertAlmostEqual(clear["next"], opened["next"], delta=0.5)
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        closed = page.evaluate(ROOM_AT, 1)
        for k in ("page", "line", "next"):
            self.assertAlmostEqual(closed[k], clear[k], delta=0.5, msg=k)
        back = self.scroll(page, -round(covered) - 40)
        self.assertAlmostEqual(back["line"], back["page"] + 8, delta=1, msg=back)
        self.assertFalse(back["stuck"], back)
        self.assertEqual((back["roomy"], back["top"]), (False, ""), back)
        self.assertAlmostEqual(back["next"], opened["next"], delta=0.5)

    def test_a_line_held_low_goes_back_to_its_page_as_the_pages_scroll(self):
        """A reason written with the page scrolled on under it: the line is held lower than its page, over the next one.
        Closing the field - by Esc, by a save - moves nothing, so a second press at the same spot takes no word; from there
        every pixel the pages scroll, on or back, brings the line two nearer to its page, until it stands 8px under it and
        its room is gone. It went on with the page at that distance, its words over the next figure."""
        for name, device in (("desktop", {}), ("opened foldable", FOLD_INNER)):
            for how, step in (("Esc", 12), ("save", 12), ("save", -12)):
                with self.subTest(device=name, how=how, step=step):
                    for pid in [pid for pid, pin in self.pins().items() if pin["state"] == "open"]:
                        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {})[0], 200)
                    page = self.on("fig", **device)
                    _, opened = self.at_end(page, tap=bool(device))
                    held = self.scroll(page, round(opened["page"] - opened["pop"]))
                    away = held["line"] - held["page"]
                    self.assertGreater(away, 60, held)
                    if how == "Esc":
                        page.keyboard.press("Escape")
                    else:
                        page.locator('#doc .pv[data-page="1"] .pv-reason').fill("축 눈금이 겹침")
                        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-save"]').click()
                        until(page, "OPEN_ALL.some(pin=>pin.note==='축 눈금이 겹침')")
                    settle(page)
                    self.assertIsNone(page.evaluate(REASON, 1))
                    now = page.evaluate(ROOM_AT, 1)
                    for k in ("page", "line", "next"):
                        self.assertAlmostEqual(now[k], held[k], delta=0.5, msg=k)
                    while away > 8.5:
                        now = self.scroll(page, step)
                        nearer = max(8, away - 24)
                        away = now["line"] - now["page"]
                        self.assertAlmostEqual(away, nearer, delta=1, msg=now)
                    # home, without a further scroll: nothing of the floating look is left
                    self.assertEqual((now["roomy"], now["top"], now["stuck"]), (False, "", False), now)
                    page.context.close()

    def test_a_line_held_low_shows_the_same_at_every_pass(self):
        """A stacked line whose state takes two rows and more, held lower than its page by its open reason's room. Where all of
        it is in sight every row is shown, where it stands on the area's end its first row alone - and no pass changes that:
        neither the pages scrolled on nor a redraw at rest. Each pass hid the later rows and the next showed them again: the
        earlier verdict's link blinked under the scroll, and a focus on it went."""
        verdict_as(self, ALICE, 2, "보류")
        verdict_as(self, ALICE, 2, "채택", note="두 계통의 색을 바꾼 판으로 쓴다")
        screens = (
            ("desktop, a narrow page", {"viewport": {"width": 1100, "height": 800}}, 380),
            (
                "tablet, a narrow page",
                {"viewport": {"width": 1024, "height": 768}, "is_mobile": True, "has_touch": True},
                400,
            ),
            (
                "phone, its browser's bars shown",
                {"viewport": {"width": 390, "height": 664}, "is_mobile": True, "has_touch": True},
                0,
            ),
        )
        for name, device, width in screens:
            for left, whole in ((110, True), (-60, False)):
                with self.subTest(screen=name, whole=whole):
                    page = self.on("fig", n_open=2, **device)
                    page.evaluate("setSide(false)")
                    if width:
                        page.evaluate("w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true}", width)
                        settle(page)
                    page.evaluate(STAND, [2, left, 0])
                    settle(page)
                    self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
                    page.evaluate(
                        '()=>document.querySelector(\'#doc .pv[data-page="2"] [data-act="pv-reason-open"]\').click()'
                    )
                    page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason').wait_for()
                    settle(page)
                    page.evaluate("d=>{document.querySelector('#left').scrollTop+=d}", 24 - min(left, 0))
                    settle(page)
                    held = page.evaluate(
                        """()=>document.querySelector('#doc .pv[data-page="2"]').getBoundingClientRect().top-document.getElementById('p2').getBoundingClientRect().bottom"""
                    )
                    self.assertGreater(held, 20)
                    first = page.evaluate(SHOWS, 2)
                    self.assertEqual((first[0], "이전 1건" in first[1]), (not whole, whole), first)
                    for step in (12, 12, 12, 0, 0, 0):
                        page.evaluate("d=>{document.querySelector('#left').scrollTop+=d; stickReadingLine();}", step)
                        settle(page)
                        self.assertEqual(page.evaluate(SHOWS, 2), first, step)
                    page.context.close()

    def test_a_reason_opened_again_on_the_way_back_moves_nothing(self):
        """A line held low by its reason's room, the field closed and the pages scrolled on a little: the line is on its way
        back to its page. Its reason opened again there, it stays where it stands: the room it got back let it down to where
        it had first been held, 45px and more from under the hand."""
        for name, device in (("desktop", {}), ("opened foldable", FOLD_INNER)):
            with self.subTest(device=name):
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page = self.on("fig", **device)
                _, opened = self.at_end(page, tap=bool(device))
                self.scroll(page, round(opened["page"] - opened["pop"]))
                page.keyboard.press("Escape")
                settle(page)
                closed = self.scroll(page, 15)
                self.assertGreater(closed["line"], closed["page"] + 20, closed)
                open_reason(page, 1, tap=bool(device))
                settle(page)
                again = page.evaluate(ROOM_AT, 1)
                for k in ("page", "line", "next"):
                    self.assertAlmostEqual(again[k], closed[k], delta=0.5, msg=k)
                on = self.scroll(page, 10)  # and there it is held: the page's end comes up from under the field
                self.assertAlmostEqual(on["line"], again["line"], delta=1, msg=on)
                page.context.close()

    def test_a_reason_that_grows_moves_no_line_that_went_on_with_its_page(self):
        """The pages scrolled on past what the open reason covered: the line goes on with its page, as much lower than its place
        as the room is high. Lines typed then make the field taller and the room with it, and the line stays where it is."""
        page = self.on("fig")
        _, opened = self.at_end(page)
        on = self.scroll(page, round(opened["page"] - opened["pop"]) + 60)
        self.assertLess(on["line"], opened["line"] - 40, on)
        page.locator('#doc .pv[data-page="1"] .pv-reason').press_sequentially("축 눈금이 겹침")
        for _ in range(3):
            page.keyboard.press("Shift+Enter")
        settle(page)
        typed = page.evaluate(ROOM_AT, 1)
        self.assertLess(typed["pop"], on["pop"] - 30, typed)
        for k in ("page", "line", "next"):
            self.assertAlmostEqual(typed[k], on[k], delta=0.5, msg=k)

    def test_a_failed_save_on_a_line_held_low_moves_none_of_its_words(self):
        """A reason opened and closed with the page scrolled on under it: the line is held low by its top, over the next page. A
        save that fails there is said right under its words, and they stay where they were: said over them, as on a line that
        floats by its bottom, it pushed them 23px down, and the next press at the same spot met no word."""
        for name, device in (("desktop", {}), ("small phone", LineBelongsToItsPage.SCREENS["small phone"])):
            with self.subTest(screen=name):
                page = self.on("fig", **device)
                _, opened = self.at_end(page, tap=bool(device))
                self.scroll(page, round(opened["page"] - opened["pop"]))
                page.keyboard.press("Escape")
                settle(page)
                self.assertTrue(page.evaluate(ROOM_AT, 1)["roomy"])
                was = page.evaluate(WORDS_AT, 1)
                self.fail_pin = 1
                page.locator(WORD % (1, "채택")).click()
                error = page.locator('#doc .pv[data-page="1"] .pv-err')
                error.wait_for()
                settle(page)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was)
                word = page.locator(WORD % (1, "채택")).bounding_box()
                self.assertAlmostEqual(error.bounding_box()["y"], word["y"] + word["height"] + 6, delta=6)
                page.context.close()
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)

    def test_a_failed_save_on_a_line_held_at_the_areas_end_lifts_none_of_its_words(self):
        """The line floated at the area's end when its reason was opened, and the pages went on past its page's end: it is held
        by its top with no room under it. A save that fails there is said over its words, in sight, and they stay where they
        were, as the row comes and as it goes. Said under them it took the line past the area's end, and the words went up by
        the row's height."""
        for name, device in (("desktop", {}), ("small phone", LineBelongsToItsPage.SCREENS["small phone"])):
            with self.subTest(screen=name):
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page = self.on("fig", **device)
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                settle(page)
                page.evaluate(STAND, [1, -60, 0])
                settle(page)
                self.press_page(page, 1, "보류")
                page.evaluate(END_CHIPS)
                settle(page)
                self.assertTrue(page.evaluate(ROOM_AT, 1)["stuck"])
                open_reason(page, 1, tap=bool(device))
                settle(page)
                self.scroll(page, 110)
                page.keyboard.press("Escape")
                settle(page)
                held = page.evaluate(ROOM_AT, 1)
                self.assertTrue(held["roomy"], held)
                self.assertGreater(held["line"], held["page"] + 20, held)
                was = page.evaluate(WORDS_AT, 1)
                self.fail_pin = 1
                page.locator(WORD % (1, "채택")).click()
                error = page.locator('#doc .pv[data-page="1"] .pv-err')
                error.wait_for()
                settle(page)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was)
                said, word = error.bounding_box(), page.locator(WORD % (1, "채택")).bounding_box()
                self.assertLess(said["y"] + said["height"], word["y"] + 0.5, said)
                page.evaluate("()=>{LINE_SAVE_ERROR.clear(); drawPageVerdicts();}")
                settle(page)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was)
                page.context.close()

    def test_a_reason_opened_over_a_failed_saves_row_leaves_the_words_where_they_are(self):
        """A save failed on a line at the area's end, its row over the words, and the standing verdict's reason is opened then:
        the popover stands over that row, and the words stay as it opens, as the field grows, as the pages scroll on under it
        and as it closes. The line is held by where its words are: held by its top with the row counted in, it went up by
        that row as soon as the pages moved."""
        for name, device in (("desktop", {}), ("small phone", LineBelongsToItsPage.SCREENS["small phone"])):
            with self.subTest(screen=name):
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page = self.on("fig", **device)
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                settle(page)
                page.evaluate(STAND, [1, 0, 0])
                settle(page)
                self.press_page(page, 1, "보류")
                page.evaluate(END_CHIPS)
                settle(page)
                self.fail_pin = 1
                page.locator(WORD % (1, "채택")).click()
                error = page.locator('#doc .pv[data-page="1"] .pv-err')
                error.wait_for()
                settle(page)
                was = page.evaluate(WORDS_AT, 1)
                open_reason(page, 1, tap=bool(device))
                settle(page)
                said, pop = error.bounding_box(), page.locator('#doc .pv[data-page="1"]>.pv-pop').bounding_box()
                self.assertLess(said["y"] + said["height"], page.locator(WORD % (1, "채택")).bounding_box()["y"] + 0.5)
                self.assertLess(pop["y"] + pop["height"], said["y"] + 0.5)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was, "opened")
                page.locator('#doc .pv[data-page="1"] .pv-reason').press_sequentially("축 눈금이 겹침")
                for _ in range(3):
                    page.keyboard.press("Shift+Enter")
                settle(page)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was, "grown")
                self.scroll(page, 40)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was, "scrolled on")
                page.keyboard.press("Escape")
                settle(page)
                self.assertEqual(page.evaluate(WORDS_AT, 1), was, "closed")
                page.context.close()

    def test_a_line_held_over_the_next_page_has_an_edge_under_it_too(self):
        """Held lower and lying over page 2's head, the line has a 1px edge and a shadow under it as over it, in both
        themes - with an edge only above, its grey band read as page 2's head. In its place under page 1, and floating
        over its own page, it has none under it."""
        page = self.on("fig")
        _, opened = self.at_end(page)
        self.assertEqual(page.evaluate(EDGE_BELOW, 1), [], "in its place")
        clear = self.scroll(page, round(opened["page"] - opened["pop"]))
        self.assertGreater(
            clear["lineBottom"] + 8, page.evaluate("()=>document.getElementById('p2').getBoundingClientRect().top")
        )
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>{document.documentElement.dataset.theme=t}", theme)
                settle(page)
                below = page.evaluate(EDGE_BELOW, 1)
                self.assertEqual(len(below), 2, below)  # the 1px edge and the shadow
                self.assertIn(page.evaluate(BORDER_STRONG), [c for c, _ in below])
        page.keyboard.press("Escape")
        settle(page)
        self.scroll(page, -round(opened["page"] - opened["pop"]) - 40)
        self.assertEqual(page.evaluate(EDGE_BELOW, 1), [], "back in its place")
        self.scroll(page, -300)  # floating over its own page
        self.assertTrue(page.evaluate(ROOM_AT, 1)["stuck"])
        self.assertEqual(page.evaluate(EDGE_BELOW, 1), [], "floating over its own page")

    def key_save(self, page, key):
        """Key `key` on the reading page: a new verdict saved, the list read again."""
        want = len([p for p in self.pins().values() if p.get("state") == "open"]) + 1
        page.keyboard.press(key)
        page.wait_for_function("n=>OPEN_ALL.length>=n", arg=want)
        settle(page)

    def test_opening_and_closing_by_key_or_click_scroll_nothing(self):
        """The pin panel closed (the line under each page), page 2 drawn by pdf.js, 520px wide and taller than the area: a
        digit saves 보류 over an earlier 채택 on page 2 (its line stacked), its end is scrolled to 65px above the area's
        bottom, and the reason is opened - by Enter, then by a click - and closed with Esc. The pages do not scroll, and
        every line pass of those steps (fitPageLines) measures with the area's scroll anchoring held off. Each pass lays every line
        in the document out as the reading line for a moment (#doc.pv-measure) - those it does not hold too, the stacked
        lines above a figure page a row taller - and on a real figure document the anchoring kept part of that: the pages
        went 46px down on the open and again on the close at 1440x900 (also on 0.4.38). The fixture's words do not wrap
        that way, so the hold is read where the pass measures."""
        for how in ("enter", "click"):
            with self.subTest(how=how):
                page = self.on("fig", viewport={"width": 1440, "height": 700})
                page.evaluate("setSide(false)")
                page.evaluate("setScale(520/META.pages[1].pt_w,false); ZOOMED=true")
                settle(page)
                # Each page as pdf.js draws it: the PNG under the canvas hidden (.drawn, §벡터 렌더링), so nothing inside a
                # page is a scroll anchor candidate (the canvas is out of the flow) and the area anchors on a page's block.
                page.evaluate("()=>document.querySelectorAll('#doc .pg').forEach(p=>p.classList.add('drawn'))")
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                page.locator("#left").focus()
                self.key_save(page, "1")
                self.key_save(page, "2")
                page.evaluate(END_CHIPS)
                page.evaluate(
                    """()=>{const L=document.querySelector('#left'),lr=L.getBoundingClientRect(),r=document.getElementById('p2').getBoundingClientRect();
                      L.scrollTop+=r.bottom-(lr.top+L.clientHeight-65);}"""
                )
                settle(page)
                self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
                self.assertIn("pv-stack", page.evaluate("()=>document.querySelector('#doc .pv.reading').className"))
                # The area's overflow-anchor at every start of a measure from here on.
                page.evaluate(
                    """()=>{window.__anchorAtMeasure=[];const D=document.querySelector('#doc'),add=DOMTokenList.prototype.add;
                      DOMTokenList.prototype.add=function(...a){if(this===D.classList&&a.includes('pv-measure'))
                        window.__anchorAtMeasure.push(getComputedStyle(document.querySelector('#left')).overflowAnchor); return add.apply(this,a);};}"""
                )
                at = "()=>[document.querySelector('#left').scrollTop,document.getElementById('p2').getBoundingClientRect().top]"
                before = page.evaluate(at)
                if how == "enter":
                    page.keyboard.press("Enter")
                    page.locator('#doc .pv[data-page="2"] .pv-pop .pv-reason').wait_for()
                else:
                    open_reason(page, 2)
                settle(page)
                self.assertEqual(page.evaluate(at), before, "opened")
                page.keyboard.press("Escape")
                settle(page)
                self.assertIsNone(page.evaluate(REASON, 2))
                self.assertEqual(page.evaluate(at), before, "closed")
                held = page.evaluate("window.__anchorAtMeasure")
                self.assertTrue(held)
                self.assertEqual(set(held), {"none"}, held)
                page.context.close()

    def test_a_line_pass_keeps_the_reading_page_under_a_line_with_kept_rows(self):
        """A stacked line above the reading page keeps rows its state only takes as the reading line (--pv-t-h): a full line
        pass (sizePageLines) takes them off, measures, and keeps them again. The reading page stays where it was: the held
        blocks are let go only after the rows are kept again, so the hand correction is made against the final heights - let
        go before, with the area not anchoring for the pass, the reading page went down by the rows.
        The kept rows are made here by a measure-only padding on the line's state, as the fixture's words wrap otherwise."""
        page = self.on("fig", viewport={"width": 800, "height": 700})  # under the pages: no room for the panel
        page.evaluate("setSide(false)")
        add_test_style(page, "#doc.pv-measure .pv:not(.reading)>.pv-t{padding-top:23px}")
        page.evaluate("setScale(420/META.pages[0].pt_w,false); ZOOMED=true")  # page 1 420px wide: its line stacks
        settle(page)
        page.evaluate(
            """()=>{const L=document.querySelector('#left'),lr=L.getBoundingClientRect(),r=document.getElementById('p2').getBoundingClientRect();
              L.scrollTop+=r.top-(lr.top+40);}"""
        )
        settle(page)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
        one = '#doc .pv[data-page="1"]'
        kept = """s=>{const l=document.querySelector(s),t=l.querySelector(':scope>.pv-t'),has=t.getBoundingClientRect().height;
          t.style.minHeight='0px'; const own=t.getBoundingClientRect().height; t.style.removeProperty('min-height');
          return [l.classList.contains('pv-stack'),Math.round(has-own)];}"""
        self.assertEqual(page.evaluate(kept, one), [True, 23])  # stacked, 23px taller than what it shows
        self.assertGreater(page.evaluate("()=>document.querySelector('#left').scrollTop"), 0)
        at = "()=>[document.querySelector('#left').scrollTop,document.getElementById('p2').getBoundingClientRect().top]"
        before = page.evaluate(at)
        page.evaluate("sizePageLines()")
        settle(page)
        self.assertEqual(page.evaluate(at), before)

    def test_a_floating_lines_popover_clears_the_pages_end(self):
        """The line floating at the area's bottom over page 1, its end below the area: the popover opens with nothing moving, and scrolled down
        until the page's end comes up to the popover's top, the line and the popover still stand where they floated."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [1, "end"])
        self.scroll(page, -250)  # the page's end 150px under the area's bottom
        self.press_page(page, 1, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        before = page.evaluate(ROOM_AT, 1)
        self.assertTrue(before["stuck"], before)
        open_reason(page, 1)
        settle(page)
        opened = page.evaluate(ROOM_AT, 1)
        for k in ("line", "next"):
            self.assertAlmostEqual(opened[k], before[k], delta=0.5, msg=k)
        # scrolled down until the page's end stands where the popover's top is, the popover has not moved
        got = self.scroll(page, round(opened["page"] - opened["pop"]))
        self.assertLessEqual(got["page"], got["pop"] + 0.5, got)
        self.assertAlmostEqual(got["line"], before["line"], delta=1, msg=got)
        self.assertAlmostEqual(got["next"], opened["next"], delta=0.5)

    def test_the_held_line_never_stands_below_where_it_floats(self):
        """Held where it stood, the line still rises with its floating place (a keyboard laid over the page raises it): a
        sticky top would otherwise win over the floating bottom and leave the line under the keyboard. Lifted near the
        area's top, its popover turns to the side that shows it whole, in the same frame."""
        page = self.on("fig")
        _, opened = self.at_end(page)
        clear = self.scroll(page, round(opened["page"] - opened["pop"]))
        lift = clear["area"] - 8 - clear["lineBottom"] + 60  # the floating place 60px above where the line is held
        page.evaluate("v=>{document.body.style.setProperty('--pv-inset',v+'px'); stickReadingLine();}", lift)
        settle(page)
        got = page.evaluate(ROOM_AT, 1)
        self.assertAlmostEqual(got["lineBottom"], clear["lineBottom"] - 60, delta=1, msg=got)
        h = got["lineBottom"] - got["line"]
        lift = got["area"] - 8 - (got["shows"] + 40 + h)  # the line's top 40px under what the area shows: no room above
        page.evaluate("v=>{document.body.style.setProperty('--pv-inset',v+'px'); stickReadingLine();}", lift)
        got = page.evaluate(ROOM_AT, 1)
        self.assertAlmostEqual(got["line"], got["shows"] + 40, delta=1, msg=got)
        self.assertGreaterEqual(got["pop"], got["shows"] - 0.5, got)
        self.assertLessEqual(got["popBottom"], got["area"] - lift + 0.5, got)

    def test_the_room_goes_when_the_line_moves_beside_the_pages(self):
        """Held lower with its popover open, the line moves into the side panel as a wider window gives the room beside the
        pages (§판정 패널): its block keeps no room - beside the pages the blocks are grids, where the empty box would be a
        cell."""
        page = self.on("fig")
        _, opened = self.at_end(page)
        self.scroll(page, round(opened["page"] - opened["pop"]))
        self.assertTrue(page.evaluate("()=>!!document.querySelector('#doc .pgw.pv-roomy')"))
        room = page.evaluate(
            "()=>pdfAreaInnerWidth()-pageWidth(widestPagePoints(),PAGE_SCALE)"
        )  # the room beside the pages (verdict/view-panel.ts measureBesideRoom)
        size = page.viewport_size
        page.set_viewport_size({"width": int(size["width"] + 420 - room), "height": size["height"]})
        settle(page)
        self.assertTrue(page.evaluate("()=>document.body.classList.contains('pv-beside')"))
        self.assertFalse(
            page.evaluate("()=>!!document.querySelector('#doc .pgw.pv-roomy,#doc .pgw[style*=\"--pv-room\"]')")
        )

    def test_on_a_touch_screen_the_page_scrolls_clear(self):
        """The unfolded foldable (673x841, touch): a tap opens the popover at the page's end, and scrolled on by what it
        covers, the page's end is clear above it with the line where it stood."""
        page = self.on("fig", **FOLD_INNER)
        _, opened = self.at_end(page, tap=True)
        covered = opened["page"] - opened["pop"]
        self.assertGreater(covered, 20, opened)
        clear = self.scroll(page, round(covered))
        self.assertLessEqual(clear["page"], clear["pop"] + 0.5, clear)
        self.assertAlmostEqual(clear["line"], opened["line"], delta=1, msg=clear)


class ReasonAgentRole(VerdictBase):
    """A person with the agent role makes no verdict, so no reason field either."""

    WHO = AGENT

    def test_the_agent_role_has_no_words_and_no_reason_field(self):
        """Alice's verdict on page 1: the agent-role person reads it on the line, with no word and no reason field."""
        meta = self.call("GET", "/api/meta?doc=fig")[1]
        w, h = meta["pages"][0]["pt_w"], meta["pages"][0]["pt_h"]
        code, d = self.call(
            "POST",
            "/api/pick",
            {
                "doc": "fig",
                "page": 1,
                "x0": 0,
                "y0": 0,
                "x1": w,
                "y1": h,
                "frac": [0, 0, 1, 1],
                "pdf_build": meta["pages_build"],
            },
        )
        body = {k: d[k] for k in helpers_figure.SAVE_LINE if d.get(k) is not None}
        body.update(scope=d["default_level"], doc="fig", note="", verdict="채택")
        self.assertEqual(self.call("POST", "/api/pin", body)[0], 200)
        page = self.on("fig", n_open=1)
        self.assertEqual(page.evaluate(LINE, 1)["words"], [])
        self.assertIsNone(page.evaluate(REASON, 1))
        page.keyboard.press("1")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertEqual(len(self.pins()), 1)


def verdict_as(case, who, page_n, key, doc="fig", note=""):
    """A verdict pin on figure page page_n's whole figure, made by who through the API (the page line's pick and body),
    with note as its reason; its id."""
    meta = case.call("GET", "/api/meta?doc=%s" % doc)[1]
    pg = meta["pages"][page_n - 1]
    pick = {"doc": doc, "page": page_n, "x0": 0, "y0": 0, "x1": pg["pt_w"], "y1": pg["pt_h"], "frac": [0, 0, 1, 1]}
    code, d = case.call("POST", "/api/pick", {**pick, "pdf_build": meta["pages_build"]}, who)
    case.assertEqual(code, 200, d)
    body = {k: d[k] for k in helpers_figure.SAVE_LINE if d.get(k) is not None}
    body.update(scope=d["default_level"], doc=doc, note=note, kind_req="fix", assignee="agent", verdict=key)
    code, made = case.call("POST", "/api/pin", body, who)
    case.assertEqual(code, 200, made)
    return made["id"]


CANCEL = '#doc .pv[data-page="%d"] button.pv-cancel'
STATUS = """()=>LINE.map(n=>({title:n.title,desc:n.desc,act:n.act?n.act.label:null,kind:n.kind}))"""


class Cancel(VerdictBase):
    """[판정 취소] on the page line (#295): a person's own open verdict is taken back where it was pressed, the line shows the
    earlier verdict as current at once (ADR-0021 D4), and the status line's [되돌리기] brings it back. Only one's own, open;
    a double press takes back one."""

    def setUp(self):
        super().setUp()
        self.held_drop: list | None = None  # POST /api/pins/N/drop routes held unanswered while not None

    def route(self, route):
        rq = route.request
        if rq.method == "POST" and urlparse(rq.url).path.endswith("/drop") and self.held_drop is not None:
            self.held_drop.append(route)
            return None
        return super().route(route)

    def cancel_with_a_list_read(self, answer):
        """보류 then 채택 on page 1, and [판정 취소] whose answer is slow. A list read meanwhile - Bob's verdict on page 2
        came - still has the 채택 in it: the line goes on reading the 보류, and Bob's is on the list without the cancelled
        one. Then `answer` answers each held cancel. Returns the page and the three ids."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        self.held_drop = []
        page.locator(CANCEL % 1).click()
        page.wait_for_function("()=>OPEN_ALL.length===1")
        other = verdict_as(self, BOB, 2, "채택")
        page.evaluate("()=>loadPins()")
        self.assertEqual(page.evaluate("()=>OPEN_ALL.map(p=>p.id)"), [a, other])
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(a))
        held, self.held_drop = self.held_drop, None
        for route in held:
            answer(route)
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('판정'))")
        settle(page)
        return page, a, b, other

    def test_a_list_read_while_a_cancel_is_out_does_not_bring_the_verdict_back(self):
        """Mutation: applying the list as it is read -> the cancelled 채택 is the line's verdict again until the answer,
        fails."""
        page, a, _, other = self.cancel_with_a_list_read(self.forward)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(a))
        self.assertEqual(page.evaluate("()=>OPEN_ALL.map(p=>p.id)"), [a, other])

    def test_a_cancel_that_fails_after_a_list_read_brings_the_verdict_back(self):
        """Also when the list cannot be read again: the verdict is back as the newest list had it. Mutation: restoring
        it only when no list was applied meanwhile -> the 채택 stays away until the next list, fails."""

        def lose(route):
            """The cancel is lost on the network, and so is every list read after it."""
            route.request.frame.page.route("**/api/pins?all=1", lambda read: read.abort())
            route.abort()

        page, a, b, other = self.cancel_with_a_list_read(lose)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))
        self.assertEqual(sorted(page.evaluate("()=>OPEN_ALL.map(p=>p.id)")), [a, b, other])

    def test_a_verdict_somebody_restores_while_its_cancel_is_out_comes_back(self):
        """The cancel reached the server and its answer is slow; Bob takes the 채택 out of the Trash, and the light poll
        reads a list that has it. Once the answer comes the line and the list have it too, and nothing says it is deleted. Mutation: no
        second read of the list -> it stays away until something else changes, fails."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        self.held_drop = []
        page.locator(CANCEL % 1).click()
        page.wait_for_function("()=>OPEN_ALL.length===1")
        until(page, lambda: self.held_drop)
        held, self.held_drop = self.held_drop, None
        answers = [(route, self.answer(route.request)) for route in held]  # deleted, and not yet told
        self.assertEqual(self.call("POST", "/api/pins/%d/restore" % b, {}, BOB)[0], 200)
        page.evaluate("()=>pollLight()")
        self.assertEqual(page.evaluate("()=>OPEN_ALL.map(p=>p.id)"), [a])
        for route, answer in answers:
            route.fulfill(**answer)
        page.wait_for_function("()=>OPEN_ALL.length===2")
        settle(page)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))
        self.assertFalse([note for note in page.evaluate(STATUS) if "채택 취소" in note["title"]])

    def test_a_cancel_whose_answer_never_comes_is_given_up_and_the_list_says_what_stands(self):
        """The request gets as long as any other save (API_WAIT.SAVE, here 300 ms) and then counts as lost: the 채택,
        which the server still has, is back. Mutation: no wait -> it stays off the list for as long as the network holds
        the request, fails."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        page.evaluate("()=>{API_WAIT.SAVE=300;}")
        self.held_drop = []
        page.locator(CANCEL % 1).click()
        until(page, lambda: self.held_drop)  # the 채택 is off the list since, but maybe for less than a frame's time
        page.wait_for_function("()=>OPEN_ALL.length===2")
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))

    def test_cancel_brings_the_earlier_verdict_back_at_once_and_the_undo_restores_it(self):
        """보류 then 채택 on page 1: the line offers [판정 취소] on #채택. Pressed, the line reads the 보류 as current before the
        server answers, with its own [판정 취소]; the pin is in the Trash; the status line says, result first, '판정 #b 채택
        취소 · 지금 판정 #a 보류 — Deployment calendar' with [되돌리기], which brings #b back as the current verdict."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["pin"], line["cancel"]), (str(b), b))
        self.assertTrue(line["text"].startswith("판정 #%d 채택 · 처리 대기" % b), line)
        self.held_drop = []
        page.locator(CANCEL % 1).click()
        page.wait_for_function(
            "id=>document.querySelector('#doc .pv[data-page=\"1\"]').dataset.pin===String(id)", arg=a
        )
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["text"], line["cancel"]), ("판정 #%d 보류 · 처리 대기" % a, a))
        page.wait_for_function("()=>document.querySelector('#doc .pv[data-page=\"1\"] .pv-cancel')")
        held, self.held_drop = self.held_drop, None
        self.assertEqual(len(held), 1)
        for r in held:
            self.forward(r)
        settle(page)
        self.assertEqual(set(self.pins()), {a})
        _, trash = self.call("GET", "/api/pins/dropped")
        self.assertIn(b, [p["id"] for p in trash["dropped"]])
        self.assertIn(
            {
                "title": "판정 #%d 채택 취소 · 지금 판정 #%d 보류" % (b, a),
                "desc": "Deployment calendar",
                "act": "되돌리기",
                "kind": "ok",
            },
            page.evaluate(STATUS),
        )
        page.locator("#status [data-act=notice-act]").filter(has_text="되돌리기").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=b)
        settle(page)
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["pin"], line["cancel"]), (str(b), b))
        self.assertEqual(set(self.pins()), {a, b})

    def test_the_last_verdict_cancelled_leaves_no_verdict_and_says_so(self):
        """One verdict on page 2, taken back: the line reads '판정 없음' and the status line says no verdict is left."""
        page = self.on("fig")
        a = self.press_page(page, 2, "채택")
        page.locator(CANCEL % 2).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        line = page.evaluate(LINE, 2)
        self.assertEqual((line["text"], line["cancel"], line["pin"]), ("판정 없음", None, None))
        self.assertTrue(
            page.evaluate(
                "id=>LINE.some(n=>n.title==='판정 #'+id+' 채택 취소 · 남은 판정 없음'&&n.desc==='Review flow')",
                a,
            )
        )

    def test_only_ones_own_open_verdict_offers_it(self):
        """Bob's newer verdict on page 1: no [판정 취소]. On page 2 Alice's own verdict claimed by an agent still offers it,
        and taking it back says its run may have started; one the agent has closed (검토 대기) offers none."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        verdict_as(self, BOB, 1, "채택")
        self.reload(page)
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], None)
        c = self.press_page(page, 2, "채택")
        self.assertEqual(self.call("POST", "/api/pins/%d/claim" % c, {}, AGENT)[0], 200)
        self.reload(page)
        self.assertEqual(page.evaluate(LINE, 2)["cancel"], c)
        page.locator(CANCEL % 2).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=c)
        settle(page)
        self.assertTrue(page.evaluate("LINE.some(n=>n.title==='처리 중이던 판정이라 이미 실행됐을 수 있습니다')"))
        d = self.press_page(page, 2, "보류")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % d, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        line = page.evaluate(LINE, 2)
        self.assertEqual((line["text"], line["cancel"]), ("판정 #%d 보류 · 검토 대기" % d, None))

    def test_a_double_press_takes_back_one_verdict(self):
        """Two of Alice's verdicts on page 1 and a double click on [판정 취소]: only the newer goes; the earlier one's
        [판정 취소], now under the pointer, waits out the second click and takes it back only when pressed again."""
        page = self.on("fig")
        a = self.press_page(page, 1, "보류")
        b = self.press_page(page, 1, "채택")
        page.locator(CANCEL % 1).dblclick()
        settle(page)
        self.assertEqual(set(self.pins()), {a})
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["pin"], line["cancel"]), (str(a), a))
        self.assertIsNone(page.locator(CANCEL % 1).get_attribute("aria-disabled"))
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertEqual(self.pins(), {})
        self.assertEqual(page.evaluate(LINE, 1)["text"], "판정 없음")
        self.assertNotIn(b, self.pins())

    def test_a_failed_cancel_puts_the_verdict_back_on_the_line(self):
        """The drop lost on the network: the line shows the verdict again, the status line says '판정 취소 실패' with
        [다시 시도], which takes it back."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        page.route("**/api/pins/%d/drop" % a, lambda r: r.abort())
        page.locator(CANCEL % 1).click()
        page.wait_for_function("()=>LINE.some(n=>n.title==='판정 취소 실패')")
        settle(page)
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["pin"], line["cancel"]), (str(a), a))
        page.unroute("**/api/pins/%d/drop" % a)
        page.locator("#status [data-act=notice-act]").filter(has_text="다시 시도").click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertEqual(self.pins(), {})

    def test_the_card_of_a_verdict_calls_its_delete_지우기(self):
        """A verdict pin's card names its [삭제] '지우기' - the word file's '삭제' is a verdict - with a description that says
        the earlier verdict comes back; an ordinary card keeps [삭제]. In the wide panel the name keeps one line in its cell;
        in the compact one the icon carries it (the name in aria-label)."""
        page = self.on("fig")
        v = self.press_page(page, 1, "보류")
        self.open_composer(page)
        page.fill("#note", "보통 핀")
        page.locator("#btn-save").click()
        page.wait_for_function("OPEN_ALL.length===2")
        settle(page)
        (plain,) = set(self.pins()) - {v}
        drop = """id=>{const b=document.querySelector('.pin[data-id="'+id+'"] [data-act=drop]'), l=b.querySelector('.lbl'), r=l.getBoundingClientRect();
          return {label:l.textContent, name:b.getAttribute('aria-label'), tip:b.dataset.tip, fits:b.scrollWidth<=b.clientWidth+0.5,
            one:r.height<parseFloat(getComputedStyle(l).lineHeight)*1.5, shown:getComputedStyle(l).display!=='none'};}"""
        got = page.evaluate(drop, v)
        self.assertEqual(
            (got["label"], got["name"], got["shown"], got["fits"], got["one"]), ("지우기", "지우기", True, True, True)
        )
        self.assertIn("앞선 판정이 있으면 그 판정이 다시 지금 판정이 됩니다", got["tip"])
        self.assertEqual(page.evaluate(drop, plain)["label"], "삭제")
        phone = self.on("fig", n_open=2, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.evaluate("id=>{setSide(true); OPEN_CARDS.add(id); drawPins();}", v)
        settle(phone)
        got = phone.evaluate(drop, v)
        self.assertEqual((got["name"], got["shown"]), ("지우기", False))

    def test_a_phones_floating_line_holds_the_cancel_back_and_the_in_place_line_offers_it(self):
        """390x844 touch, page 2 taller than the area and Alice's verdict on it: while its line floats its [판정 취소] is not
        shown - nor pressed, focused or heard; scrolled until the line stands in its place under the page, it offers it with
        its 44px. Near that point the line does not flip between the two. At 1400 the floating line keeps it."""
        cancel_shown = """n=>{const c=document.querySelector('#doc .pv[data-page="'+n+'"] .pv-cancel'); if(!c)return null;
          const b=c.getBoundingClientRect(); return c.getClientRects().length&&getComputedStyle(c).visibility!=='hidden'?{h:b.height}:false;}"""
        phone = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.evaluate("setSide(false)")
        phone.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        phone.evaluate(SCROLL, [2, "top"])
        settle(phone)
        self.press_page(phone, 2, "채택")
        phone.evaluate(END_CHIPS)
        phone.evaluate(
            "()=>{REASON_SESSION=null; drawPageVerdicts();}"
        )  # the reason field closed: the line as it rests
        phone.evaluate(SCROLL, [2, "mid"])
        settle(phone)
        self.assertTrue(phone.evaluate(FLOAT, 2)["stuck"])
        self.assertIs(phone.evaluate(cancel_shown, 2), False)
        # in its place: page 2's end 300px under the area's top
        phone.evaluate(
            """()=>{const L=document.querySelector('#left'),r=document.getElementById('p2').getBoundingClientRect();
              L.scrollTop+=r.bottom-(L.getBoundingClientRect().top+300);}"""
        )
        settle(phone)
        self.assertFalse(phone.evaluate(FLOAT, 2)["stuck"])
        got = phone.evaluate(cancel_shown, 2)
        self.assertTrue(got and got["h"] >= 44, got)
        # Scrolled back through the page's end in 3px steps, less than the 4px between floating and standing whole: one more
        # pass settles it (no flip-flop), and whether the cancel shows never flips back at one position. It goes once the line
        # floats over 4px over its place, and on the way back it is there again only as the line comes to stand in it.
        states = phone.evaluate(
            """()=>{const L=document.querySelector('#left'),l=document.querySelector('#doc .pv[data-page="2"]'),out=[],back=[];
              const gap=()=>l.getBoundingClientRect().top-document.getElementById('p2').getBoundingClientRect().bottom, own=gap();
              const st=()=>[l.classList.contains('stuck'),l.classList.contains('pv-lean'),Math.round((own-gap())*100)/100];
              for(let i=0;i<320;i++){L.scrollTop-=3; stickReadingLine(); const a=st(); stickReadingLine(); const b=st(); stickReadingLine(); out.push([a,b,st()]);}
              for(let i=0;i<320;i++){L.scrollTop+=3; stickReadingLine(); stickReadingLine(); back.push(st());}
              return {out,back};}"""
        )
        self.assertTrue(all(b == c and a[1] == c[1] for a, b, c in states["out"]), states["out"])
        self.assertEqual(states["out"][-1][2][:2], [True, True])
        self.assertEqual(
            [s for _, _, s in states["out"] if s[1] != (s[2] > 4)], [], "going up: stuck, held back, px over"
        )
        self.assertEqual(
            [s for s in states["back"] if s[1] != (s[2] > 0)], [], "coming back: stuck, held back, px over"
        )
        self.assertEqual(states["back"][-1], [False, False, 0])
        desk = self.on("fig", n_open=1)
        desk.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        desk.evaluate(SCROLL, [2, "mid"])
        settle(desk)
        self.assertTrue(desk.evaluate(FLOAT, 2)["stuck"])
        self.assertTrue(desk.evaluate(cancel_shown, 2))

    def test_a_phones_floating_line_takes_the_verdict_back_by_its_pressed_word(self):
        """390x844 touch, page 2's line floating without [판정 취소] (#299 3): its pressed word is the way, and it says so.
        Its description is '지금 채택 판정 · 다시 누르면 판정 취소' (shown over the words for a few seconds after the press
        that made it); a long press on it shows its description box, which says a press takes it back, and presses
        nothing; a tap then takes the verdict back - '판정 없음' and [되돌리기] on the line, which brings it back. The
        floating line keeps its height throughout."""
        phone = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.evaluate("setSide(false)")
        phone.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        phone.evaluate(SCROLL, [2, "top"])
        settle(phone)
        a = self.press_page(phone, 2, "채택")
        phone.evaluate(END_CHIPS)
        phone.evaluate(
            "()=>{REASON_SESSION=null; drawPageVerdicts();}"
        )  # the reason field closed: the line as it rests
        phone.evaluate(SCROLL, [2, "mid"])
        settle(phone)
        word = WORD % (2, "채택")
        state = """s=>{const b=document.querySelector(s), l=b.closest('.pv'), d=document.getElementById(b.getAttribute('aria-describedby')||'');
          const c=l.querySelector('.pv-cancel'), u=l.querySelector('.pv-undo');
          return {stuck: l.classList.contains('stuck'), cancel: !!c&&c.getClientRects().length>0&&getComputedStyle(c).visibility!=='hidden', undo: !!u&&u.getClientRects().length>0,
            pressed: b.getAttribute('aria-pressed'), desc: d&&d.textContent, h: Math.round(l.getBoundingClientRect().height)};}"""
        rest = phone.evaluate(state, word)
        self.assertEqual(
            {k: rest[k] for k in ("stuck", "cancel", "pressed", "desc")},
            {"stuck": True, "cancel": False, "pressed": "true", "desc": "지금 채택 판정 · 다시 누르면 판정 취소"},
        )
        cdp = phone.context.new_cdp_session(phone)
        b = phone.locator(word).bounding_box()
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        phone.wait_for_function("()=>!document.getElementById('tip').hidden", timeout=5000)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        self.assertIn(
            "다시 누르면 이 판정을 거둡니다(판정 취소)", phone.evaluate("document.getElementById('tip').textContent")
        )
        settle(phone)
        self.assertEqual(set(self.pins()), {a})  # the long press pressed nothing
        phone.wait_for_timeout(1000)  # the finger's pause: past the click a long press's release swallows (900ms)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        phone.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(phone)
        self.assertEqual(self.pins(), {})
        line = phone.evaluate(LINE, 2)
        got = phone.evaluate(state, word)
        self.assertEqual((line["text"], got["undo"], got["pressed"], got["h"]), ("판정 없음", True, "false", rest["h"]))
        wait_out_double_press(phone)
        phone.locator('#doc .pv[data-page="2"] .pv-undo').tap()
        phone.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(phone)
        got = phone.evaluate(state, word)
        self.assertEqual((got["pressed"], got["h"]), ("true", rest["h"]))

    def test_the_cancel_reads_as_a_muted_destructive_action_not_a_link(self):
        """[판정 취소] is neither the blue of the '#N' link and the earlier link nor bolder than the line's text; its colour
        leans to the danger hue and holds 4.5:1 on the line in both themes; it underlines only on hover."""
        page = self.on("fig")
        self.press_page(page, 1, "보류")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        settle(page)
        look = """()=>{const l=document.querySelector('#doc .pv[data-page="1"]'),c=l.querySelector('.pv-cancel'),cs=e=>getComputedStyle(e);
          const rgb=s=>{const v=s.match(/[\\d.]+/g).slice(0,3).map(Number); return s.startsWith('color(')?v.map(x=>x*255):v;}, lum=a=>{const f=v=>{v/=255; return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);};
            const [r,g,b]=a.map(f); return 0.2126*r+0.7152*g+0.0722*b;};
          let bg=l; while(bg&&cs(bg).backgroundColor.replace(/\\s/g,'').match(/rgba\\(.*,0\\)$|transparent/))bg=bg.parentElement;
          const fg=rgb(cs(c).color),bk=rgb(cs(bg).backgroundColor),L1=lum(fg),L2=lum(bk);
          return {color:cs(c).color, ref:cs(l.querySelector('.pv-ref')).color, early:cs(l.querySelector('.pv-early')).color,
            weight:cs(c).fontWeight, text:cs(l.querySelector('.pv-st')).fontWeight, line:cs(c).textDecorationLine,
            red:fg[0]>fg[2], ratio:(Math.max(L1,L2)+0.05)/(Math.min(L1,L2)+0.05)};}"""
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("t=>setTheme(t)", theme)
                settle(page)
                got = page.evaluate(look)
                self.assertNotEqual(got["color"], got["ref"])
                self.assertNotEqual(got["color"], got["early"])
                self.assertEqual(got["weight"], got["text"])
                self.assertTrue(got["red"], got)
                self.assertGreaterEqual(got["ratio"], 4.5, got)
                self.assertEqual(got["line"], "none")
        page.hover('#doc .pv[data-page="1"] .pv-cancel')
        self.assertEqual(
            page.evaluate(
                "getComputedStyle(document.querySelector('#doc .pv[data-page=\"1\"] .pv-cancel')).textDecorationLine"
            ),
            "underline",
        )

    def test_the_cancels_description_waits_for_the_save_chip_too(self):
        """Right after a save the line's [판정 취소] has no description either (its box stood over the chip); it has one
        again once the chip goes."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        tip = "()=>document.querySelector('#doc .pv[data-page=\"1\"] .pv-cancel').getAttribute('data-tip')"
        self.assertIsNone(page.evaluate(tip))
        page.evaluate(END_CHIPS)
        settle(page)
        self.assertTrue(page.evaluate(tip))


class CancelAgentRole(VerdictBase):
    """A person whose role is now agent has no [판정 취소], even on a verdict they made before (D16: the server refuses an
    agent's drop of a verdict pin)."""

    def test_the_agent_role_is_offered_no_cancel_on_its_own_old_verdict(self):
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], a)
        member_set_role(ps.APP.C.state, ALICE["Tailscale-User-Login"], "agent")
        page = self.on("fig", n_open=1)
        line = page.evaluate(LINE, 1)
        self.assertEqual((line["pin"], line["cancel"], line["words"]), (str(a), None, []))
        self.assertEqual(page.evaluate("document.querySelectorAll('#doc .pv-cancel').length"), 0)


class TipAfterSave(VerdictBase):
    """No description box over a line's save chip (#295): while the chip stands the line's words hold their descriptions
    back, so neither the press's own focus, a resting hand's slight move nor anything that hides the box meanwhile brings
    one over the chip; the descriptions come back with the chip's leaving."""

    def test_no_box_over_the_save_chip_and_the_descriptions_come_back_after_it(self):
        page = self.on("fig")
        btn = '#doc .pv[data-page="1"] button[data-key="채택"]'
        page.hover(btn)
        page.wait_for_function("()=>!document.querySelector('#tip').hidden")  # the box shows on hover before the press
        self.press_page(page, 1, "채택")
        nothing_follows(page, 500)  # the click's focus armed the box for 300ms
        self.assertTrue(page.evaluate("document.querySelector('#tip').hidden"))
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="1"]>.nt-chip [data-act="notice-act"]'))
        self.assertEqual(page.evaluate(LINE, 1)["tips"], [None, None, None])
        box = page.locator(btn).bounding_box()
        page.mouse.move(
            box["x"] + box["width"] / 2 + 3, box["y"] + box["height"] / 2 + 1
        )  # a rest on the button moves a little
        nothing_follows(page, 500)
        self.assertTrue(page.evaluate("document.querySelector('#tip').hidden"))
        # Whatever hides the box meanwhile (a scroll anywhere, a redraw) does not let the next small move bring it back,
        # nor does a move to the next word, whose box would stand over the chip too.
        page.evaluate("()=>{document.querySelector('#left').dispatchEvent(new Event('scroll')); drawPageVerdicts();}")
        page.mouse.move(box["x"] + 6, box["y"] + box["height"] / 2)
        page.hover('#doc .pv[data-page="1"] button[data-key="보류"]')
        nothing_follows(page, 500)
        self.assertTrue(page.evaluate("document.querySelector('#tip').hidden"))
        page.evaluate(END_CHIPS)
        settle(page)
        self.assertTrue(
            all(
                t and (t.startswith("누르면 이 쪽의 판정으로 저장합니다") or t.startswith("지금 판정입니다"))
                for t in page.evaluate(LINE, 1)["tips"]
            )
        )
        page.mouse.move(box["x"] - 200, box["y"] - 200)
        page.hover(btn)
        page.wait_for_function("()=>!document.querySelector('#tip').hidden")


class _Swallowed:
    """A route whose answer the browser never gets: forward() writes through the handler, then the test aborts it."""

    def __init__(self, route):
        self.request = route.request

    def fulfill(self, **_):
        return None


class _Late:
    """A request whose answer the browser has given up on (its route aborted) that reaches the server only later, when the
    test forwards it: what it asks is copied while the route is live."""

    def __init__(self, route):
        rq = route.request
        self.request = SimpleNamespace(
            url=rq.url, method=rq.method, post_data_buffer=rq.post_data_buffer, headers=dict(rq.headers)
        )

    def fulfill(self, **_):
        return None


class ReasonRaces(VerdictBase):
    """The reason field's rare orders (#294, and the review of PR #298): a document with no page lines, moving on while
    Enter's write is out, a write that fails on moving on, an answer lost after the server wrote it, a corrected draft
    after a failed Enter, and a cancel while the reason is unsent or on its way."""

    def setUp(self):
        super().setUp()
        self.edits: list = []  # every POST /api/pins/N/edit body the viewer sent
        self.held_edit: list | None = None  # those held unanswered while not None
        self.lose_edit = 0  # how many to lose on the network before the server sees them
        self.lose_answer = 0  # how many the server writes whose answer is lost on the way back
        self.refuse_edit = 0  # how many to answer 400
        self.lose_drop = 0  # how many POST /api/pins/N/drop to lose on the network
        self.held_drop: list | None = None  # POST /api/pins/N/drop routes held unanswered while not None
        self.pin_500 = 0  # how many POST /api/pin the server writes and then answers 500
        self.lose_read = 0  # a pin whose next read (GET /api/pins/N) is lost on the network
        self.lose_edit_on = 0  # a pin whose next edit is lost on the network
        self.late_edit = 0  # how many edits lose their answer at once and reach the server only when forwarded (late)
        self.late: list = []  # those edits (_Late), in the order sent

    def route(self, route):
        rq = route.request
        path = urlparse(rq.url).path
        if rq.method == "GET" and self.lose_read and path == "/api/pins/%d" % self.lose_read:
            self.lose_read = 0
            return route.abort()
        if rq.method == "POST" and path == "/api/pin" and self.pin_500:
            self.pin_500 -= 1
            self.forward(_Swallowed(route))
            return route.fulfill(
                status=500, headers={"content-type": "application/json"}, body='{"error": "서버 오류"}'
            )
        if rq.method == "POST" and path.startswith("/api/pins/") and path.endswith("/drop") and self.lose_drop:
            self.lose_drop -= 1
            return route.abort()
        if rq.method == "POST" and path.endswith("/drop") and self.held_drop is not None:
            self.held_drop.append(route)
            return None
        if rq.method == "POST" and path.startswith("/api/pins/") and path.endswith("/edit"):
            self.edits.append(json.loads(rq.post_data or "{}"))
            if self.lose_edit_on and path == "/api/pins/%d/edit" % self.lose_edit_on:
                self.lose_edit_on = 0
                return route.abort()
            if self.late_edit:
                self.late_edit -= 1
                self.late.append(_Late(route))
                return route.abort()
            if self.lose_edit:
                self.lose_edit -= 1
                return route.abort()
            if self.lose_answer:
                self.lose_answer -= 1
                self.forward(_Swallowed(route))
                return route.abort()
            if self.refuse_edit:
                self.refuse_edit -= 1
                return route.fulfill(
                    status=400, headers={"content-type": "application/json"}, body='{"error": "안 됩니다"}'
                )
            if self.held_edit is not None:
                self.held_edit.append(route)
                return None
        return super().route(route)

    def note(self, pid):
        return self.pins()[pid]["note"]

    def typed(self, page, n, text):
        """The page's verdict saved by a click on 채택 and text typed into its reason field; the pin's id."""
        pid = self.press_page(page, n, "채택")
        open_reason(page, n)
        page.keyboard.type(text)
        return pid

    def test_a_document_without_page_lines_closes_the_field_and_keeps_its_text(self):
        """'원고로 간다' typed (no Enter), then the LaTeX manuscript, which has no page lines: the text is the pin's note,
        said on the status line, and coming back the field is gone."""
        page = self.on("fig")
        pid = self.typed(page, 1, "원고로 간다")
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
        settle(page)
        self.assertEqual(self.note(pid), "원고로 간다")
        self.assertIsNone(page.evaluate("REASON_SESSION"))
        self.assertTrue(page.evaluate("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", pid))
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))

    def test_moving_on_while_enter_is_out_writes_the_reason_once(self):
        """Enter, and before its answer the person moves on - another document, another verdict on the line, the reading
        page leaving: one edit is sent, and the note is the reason once."""
        for case in ("another document", "another verdict", "another page"):
            with self.subTest(case=case):
                self.edits = []
                page = self.on("fig")
                if case == "another page":
                    page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                    page.evaluate(SCROLL, [2, "top"])
                    settle(page)
                n = 2 if case == "another page" else 1
                pid = self.typed(page, n, "한 번만")
                self.held_edit = []
                page.keyboard.press("Enter")
                page.wait_for_function(
                    "()=>window.__limnIdle&&document.querySelector('#doc .pv-reason')&&document.querySelector('#doc .pv-reason').readOnly"
                )
                if case == "another document":
                    page.evaluate("k=>switchDoc(k)", "rv")
                    page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'")
                elif case == "another verdict":
                    page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                    page.wait_for_function("id=>OPEN_ALL.some(p=>p.id>id)", arg=pid, timeout=10000)
                else:
                    page.evaluate(SCROLL, [1, "top"])
                    page.wait_for_function("()=>REASON_SESSION===null")
                page.wait_for_timeout(200)  # anything the move-on would send has been sent (held)
                held, self.held_edit = self.held_edit, None
                self.assertEqual(len(held), 1, self.edits)
                for r in held:
                    self.forward(r)
                settle(page)
                self.assertEqual(len(self.edits), 1, self.edits)
                self.assertEqual(self.note(pid), "한 번만")
                for p in list(self.pins()):
                    self.call("POST", "/api/pins/%d/drop" % p, {})

    def test_a_reason_opened_again_while_its_write_is_out_is_written_once(self):
        """'한 번만' typed and the person scrolls on, which writes it; before the answer they come back and open the reason
        again. It is that same write's field: it waits, and closes with the reason saved - or, the write refused, holds
        the text to go on with. The kept draft was opened as a new reason, and moving on once more put it under itself
        in the note."""
        for refused in (False, True):
            with self.subTest(refused=refused):
                self.edits = []
                page = self.on("fig")
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                pid = self.typed(page, 2, "한 번만")
                self.held_edit = []
                page.evaluate(SCROLL, [1, "top"])
                until(page, "REASON_SESSION===null")
                until(page, lambda page=page: (page.evaluate("0"), self.held_edit)[1])
                page.evaluate(SCROLL, [2, "top"])
                until(page, "READING_LINE_PAGE===2")
                open_reason(page, 2)
                waits = page.evaluate("document.querySelector('#doc .pv-reason').readOnly")
                (held,), self.held_edit = self.held_edit, None
                if refused:
                    held.fulfill(
                        status=400, headers={"content-type": "application/json"}, body='{"error": "안 됩니다"}'
                    )
                    settle(page)
                    page.locator("#doc .pv-reason").focus()
                    page.keyboard.press("End")
                    page.keyboard.type(" 더")
                else:
                    self.forward(held)
                    settle(page)
                left_open = page.evaluate("!!REASON_SESSION")
                page.evaluate(SCROLL, [1, "top"])
                until(page, "REASON_SESSION===null&&!REASON_WRITES.size")  # the pin is read, then written
                settle(page)
                self.assertEqual(self.note(pid), "한 번만 더" if refused else "한 번만")
                self.assertEqual(len(self.edits), 2 if refused else 1, self.edits)
                self.assertEqual((waits, left_open), (True, refused))
                self.call("POST", "/api/pins/%d/drop" % pid, {})
                page.context.close()

    def test_a_reason_begun_while_another_pages_save_is_out_stays_open(self):
        """보류 pressed on page 1 and, its save still out, the reason of page 2's verdict opened and half typed. Page 1's
        save answers: the field stays, and what is typed on is text. The popover was closed as if the person had just
        moved on: half a sentence was saved, and the 2 typed next was a verdict key."""
        page = self.on("fig")
        one = self.press_page(page, 1, "채택")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        two = self.press_page(page, 2, "채택")
        self.held = []
        page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
        held = self.take_held(page)
        page.evaluate(SCROLL, [2, "top"])
        until(page, "READING_LINE_PAGE===2")
        open_reason(page, 2)
        page.keyboard.type("값이 ")
        for route in held:
            self.forward(route)
        until(page, "OPEN_ALL.length===3")
        settle(page)
        page.keyboard.type("2배")
        settle(page)
        self.assertEqual(sorted(self.pins()), [one, two, two + 1])
        self.assertEqual(self.note(two), "")
        self.assertEqual(page.locator("#doc .pv-reason").input_value(), "값이 2배")

    def test_a_failed_save_on_moving_on_keeps_the_text_for_a_retry(self):
        """The edit lost on the network as the person moves on (another document): the note stays empty, and the status
        line says '이유 저장 실패 · 서버에 닿지 않습니다 — <문서>' with [다시 시도]; pressed with the network back, the reason is the
        note and the status line says it was saved. A refusal (400) says so without [다시 시도]."""
        page = self.on("fig")
        fig = page.evaluate("docInfo('fig').name")
        pid = self.typed(page, 1, "다시 보낼 이유")
        self.lose_edit = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
        settle(page)
        self.assertEqual(self.note(pid), "")
        self.assertIn(
            {"title": "이유 저장 실패 · 서버에 닿지 않습니다", "desc": fig, "act": "다시 시도", "kind": "err"},
            page.evaluate(STATUS),
        )
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "다시 보낼 이유"})  # kept in this tab meanwhile
        page.locator("#status [data-act=notice-act]").filter(has_text="다시 시도").click()
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=pid)
        settle(page)
        self.assertEqual(self.note(pid), "다시 보낼 이유")
        self.assertFalse(page.evaluate("LINE.some(n=>n.title.startsWith('이유 저장 실패'))"))
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
        settle(page)
        self.typed(page, 2, "거절될 이유")
        self.refuse_edit = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
        settle(page)
        self.assertIn(
            {"title": "이유 저장 실패 · 안 됩니다", "desc": fig, "act": None, "kind": "err"},
            page.evaluate(STATUS),
        )

    def test_a_failed_enter_keeps_the_text_in_the_field(self):
        """Enter lost on the network: the field is open again with the text and the focus, the status line says the
        failure; Enter again saves it once."""
        page = self.on("fig")
        pid = self.typed(page, 1, "엔터 실패")
        self.lose_edit = 1
        page.keyboard.press("Enter")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        got = page.evaluate(REASON, 1)
        self.assertEqual((got["value"], got["focused"]), ("엔터 실패", True))
        self.assertFalse(page.evaluate("document.querySelector('#doc .pv-reason').readOnly"))
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        self.assertEqual(self.note(pid), "엔터 실패")
        self.assertIsNone(page.evaluate(REASON, 1))

    def retry(self, page):
        """Press the status line's [다시 시도]."""
        page.locator("#status [data-act=notice-act]").filter(has_text="다시 시도").click()

    def test_an_answer_lost_after_the_server_wrote_the_reason_is_not_written_twice(self):
        """The reason written on moving on, its answer lost: the status line offers [다시 시도]; pressed, the pin is read
        again, holds the reason already, and nothing is sent - the note is the reason once, and it is said as saved."""
        page = self.on("fig")
        pid = self.typed(page, 1, "한 번 쓴 이유")
        self.lose_answer = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        self.assertEqual(self.note(pid), "한 번 쓴 이유")  # the server has it
        self.retry(page)
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=pid)
        settle(page)
        self.assertEqual(len(self.edits), 1, self.edits)
        self.assertEqual(self.note(pid), "한 번 쓴 이유")

    def test_a_lost_answer_under_someones_note_and_a_rev_conflict_append_nothing_twice(self):
        """Bob's note on the pin first, then the reason appended on moving on with its answer lost, then Bob edits again (a
        new rev): [다시 시도] finds '(추가 HH:MM) 이유' already there and sends nothing."""
        page = self.on("fig")
        pid = self.typed(page, 1, "덧붙인 이유")
        rev = self.pins()[pid]["rev"]
        self.assertEqual(
            self.call("POST", "/api/pins/%d/edit" % pid, {"note": "밥의 메모", "base_rev": rev}, BOB)[0], 200
        )
        self.reload(page)  # the viewer knows Bob's note: the reason goes under it (note_append)
        self.lose_answer = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/edit" % pid, {"note_append": "밥이 또"}, BOB)[0], 200)
        self.retry(page)
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=pid)
        settle(page)
        note = self.note(pid)
        self.assertEqual(note.count("덧붙인 이유"), 1, note)
        self.assertEqual(len(self.edits), 1, self.edits)

    def test_after_a_failed_enter_the_retry_saves_the_corrected_draft(self):
        """Enter lost on the network; the field stays, and the person corrects it. The status line's [다시 시도] writes the
        draft as it is now - the field waits (read-only) while it does - and the field closes with that text saved."""
        page = self.on("fig")
        pid = self.typed(page, 1, "첫 글")
        self.lose_edit = 1
        page.keyboard.press("Enter")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        page.fill('#doc .pv[data-page="1"] .pv-reason', "고친 글")
        self.held_edit = []
        self.retry(page)
        page.wait_for_function(
            "()=>document.querySelector('#doc .pv-reason')&&document.querySelector('#doc .pv-reason').readOnly"
        )
        page.wait_for_timeout(200)
        held, self.held_edit = self.held_edit, None
        for r in held:
            self.forward(r)
        settle(page)
        self.assertEqual(self.note(pid), "고친 글")
        self.assertIsNone(page.evaluate(REASON, 1))

    def test_the_retry_of_a_failure_said_again_writes_what_was_tried_last(self):
        """'옛 글' lost on the network and folded, opened again, changed to '고친 글' and lost in the same way: the status
        line's message stays as it was, and its [다시 시도] writes '고친 글', not the text that failed first."""
        page = self.on("fig")
        pid = self.typed(page, 1, "옛 글")
        for text in ("옛 글", "고친 글"):
            self.lose_edit = 1
            page.fill('#doc .pv[data-page="1"] .pv-reason', text)
            page.keyboard.press("Enter")
            until(page, lambda: page.evaluate("true") and not self.lose_edit)
            settle(page)
            self.assertEqual(
                page.evaluate("LINE.filter(n=>n.title.startsWith('이유 저장 실패')).map(n=>n.act&&n.act.label)"),
                ["다시 시도"],
            )
            page.locator('#doc .pv-pop [data-act="pv-reason-fold"]').click()
            if text == "옛 글":
                page.locator(REASON_OPEN % 1).click()
        self.retry(page)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        self.assertEqual(self.note(pid), "고친 글")
        self.assertEqual(page.evaluate(DRAFTS), {})

    def test_a_corrected_draft_replaces_the_first_one_whose_answer_was_lost(self):
        """Enter written but its answer lost; the field stays and is corrected; Enter again: the pin is read, its note is
        the first draft from this session, and the corrected one takes its place - one reason, not two."""
        page = self.on("fig")
        pid = self.typed(page, 1, "오타 있는 글")
        self.lose_answer = 1
        page.keyboard.press("Enter")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        self.assertEqual(self.note(pid), "오타 있는 글")
        page.fill('#doc .pv[data-page="1"] .pv-reason', "고친 글")
        page.keyboard.press("Enter")
        page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
        settle(page)
        self.assertEqual(self.note(pid), "고친 글")

    def test_a_reason_the_note_holds_already_is_added_again_when_its_lost_write_never_landed(self):
        """Bob's note on the verdict reads '같은 이유' and Alice's new reason is the same text; her Enter is lost on the network
        before the server sees it (#299 1). Enter again - with nothing else changed meanwhile, or after an agent's claim (a
        new rev, the note as it was): the lost write never landed - the pin's rev is the one it was sent against, or the
        note is not what it would have made - so her reason goes under Bob's: the note holds it twice and two edits were
        sent. The same text in the note is no sign of the lost write (before, it was taken for it and nothing was sent)."""
        for case in ("nothing else", "a claim"):
            with self.subTest(case=case):
                for p in list(self.pins()):
                    self.call("POST", "/api/pins/%d/drop" % p, {})
                self.edits = []
                page = self.on("fig")
                pid = self.typed(page, 1, "같은 이유")
                rev = self.pins()[pid]["rev"]
                code, _ = self.call("POST", "/api/pins/%d/edit" % pid, {"note": "같은 이유", "base_rev": rev}, BOB)
                self.assertEqual(code, 200)
                self.lose_edit = 1
                page.keyboard.press("Enter")
                page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                settle(page)
                self.assertEqual(self.note(pid), "같은 이유")
                if case == "a claim":
                    self.assertEqual(self.call("POST", "/api/pins/%d/claim" % pid, {}, AGENT)[0], 200)
                page.keyboard.press("Enter")  # the field keeps the focus after a failed Enter
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                self.assertRegex(self.note(pid), r"^같은 이유\n\(추가 \d{1,2}:\d{2}\) 같은 이유$")
                self.assertEqual(len(self.edits), 2, self.edits)

    def test_a_corrected_draft_never_takes_the_place_of_someones_same_text(self):
        """Alice's new reason '첫 글' is lost on the network before the server sees it, and Bob then writes the note '첫 글'.
        She corrects her draft to '고친 글' and presses Enter: the one change since the rev her lost write was sent against
        is Bob's (edited_by), so the note is not hers - Bob's note stays and her reason goes under it (#299 1; before, his
        note was taken for her first draft and replaced)."""
        page = self.on("fig")
        pid = self.typed(page, 1, "첫 글")
        self.lose_edit = 1
        page.keyboard.press("Enter")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        rev = self.pins()[pid]["rev"]
        self.assertEqual(self.call("POST", "/api/pins/%d/edit" % pid, {"note": "첫 글", "base_rev": rev}, BOB)[0], 200)
        page.fill('#doc .pv[data-page="1"] .pv-reason', "고친 글")
        page.keyboard.press("Enter")
        page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
        settle(page)
        self.assertRegex(self.note(pid), r"^첫 글\n\(추가 \d{1,2}:\d{2}\) 고친 글$")

    def test_a_failed_cancel_keeps_the_reason_where_its_line_offers_it(self):
        """'옛 이유' typed for verdict a (no Enter), then [판정 취소], whose request the network loses only after the person
        went on (#299 2):
        - to another page's verdict, typing its reason: a is back as its line's verdict and the text waits as its draft
          there ('초안 있음');
        - to a new verdict b on the same line, typing its reason or not: a is back but earlier than b - no line marks its
          draft - so the text becomes the page's draft, which the line marks; no popover opens for a over b's line.
        A newer popover keeps its text and the focus. The status line says where the reason is with [보기] (after the
        take-back's own failure), and [보기], then the line's '초안 있음', open it with the text."""
        status = "()=>LINE.filter(n=>n.title.includes('이유는')).map(n=>({title:n.title,desc:n.desc,act:n.act?n.act.label:null,kind:n.kind}))"
        mark = '#doc .pv[data-page="1"] .pv-ra [data-act="pv-reason-open"]'
        for case in ("another page", "a new verdict and its reason", "a new verdict"):
            with self.subTest(case=case):
                for p in list(self.pins()):
                    self.call("POST", "/api/pins/%d/drop" % p, {})
                page = self.on("fig")
                a = self.typed(page, 1, "옛 이유")
                self.held_drop = []
                page.locator(CANCEL % 1).click()
                page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
                # The newer verdict, pressed while the take-back is out (the page never settles meanwhile: no press_page).
                newer = 2 if case == "another page" else 1
                word = "채택" if newer == 2 else "보류"
                page.locator('#doc .pv[data-page="%d"] button[data-key="%s"]' % (newer, word)).click()
                b = page.wait_for_function(
                    "([id,k])=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict===k); return p&&p.id;}", arg=[a, word]
                ).json_value()
                if case != "a new verdict":
                    open_reason(page, newer)
                    page.keyboard.type("새 이유")
                held, self.held_drop = self.held_drop, None
                self.assertEqual(len(held), 1)
                for r in held:
                    r.abort()
                page.wait_for_function("()=>LINE.some(n=>n.title==='판정 취소 실패')")
                settle(page)
                drafts = page.evaluate(DRAFTS)
                if case == "another page":
                    self.assertEqual(page.evaluate(LINE, 1)["pin"], str(a))
                    self.assertEqual(drafts.get("fig:%d" % a), "옛 이유", drafts)
                    title, to = "판정 #%d 이유는 초안으로 남겼습니다 · 줄의 [초안 있음]이 엽니다" % a, a
                else:
                    self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))
                    self.assertEqual((drafts.get("fig:p1"), drafts.get("fig:%d" % a)), ("옛 이유", None), drafts)
                    title, to = "판정 #%d 이유는 이 쪽의 초안으로 남겼습니다 · 줄의 [초안 있음]이 엽니다" % a, b
                self.assertEqual(
                    page.evaluate(status),
                    [{"title": title, "desc": "Deployment calendar", "act": "보기", "kind": "warn"}],
                )
                if case == "a new verdict":
                    self.assertIsNone(page.evaluate(REASON, 1))
                else:
                    got = page.evaluate(REASON, newer)
                    self.assertEqual((got["value"], got["focused"]), ("새 이유", True))
                    page.keyboard.press("Enter")  # the newer reason saved: its popover closes
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                    settle(page)
                self.assertTrue(page.locator(mark).is_visible())
                # The take-back's failure stands first on the status line (its [다시 시도]); its [x], and this one is there.
                page.locator("#status", has_text="판정 취소 실패").locator("[data-act=notice-x]").click()
                page.locator("#status", has_text=title).locator("[data-act=notice-act]").click()
                page.wait_for_function("s=>document.activeElement===document.querySelector(s)", arg=mark)
                page.keyboard.press("Enter")
                page.wait_for_function("()=>document.querySelector('#doc .pv[data-page=\"1\"] .pv-reason')")
                settle(page)
                self.assertEqual(page.evaluate(REASON, 1)["value"], "옛 이유")
                self.assertTrue(page.evaluate(POP, 1)["to"].startswith("판정 #%d " % to), page.evaluate(POP, 1))

    def drop_all(self):
        for p in list(self.pins()):
            self.call("POST", "/api/pins/%d/drop" % p, {})

    def test_a_folded_or_reloaded_draft_still_knows_its_lost_write(self):
        """Enter written by the server but its answer lost; then the draft is folded ([접기]) and opened again, or the page
        is reloaded and the line's reason opened: Enter finds the lost write landed - the draft kept it, with the rev it
        was sent against - and sends nothing; the note is the reason once (review of #313: the lost write lived only in
        the session, so the reopened draft appended it again)."""
        for case in ("fold", "reload"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                page.on("dialog", lambda d: d.accept())
                pid = self.typed(page, 1, "접어도 아는 이유")
                self.lose_answer = 1
                page.keyboard.press("Enter")
                page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                settle(page)
                self.assertEqual(self.note(pid), "접어도 아는 이유")  # the server has it
                if case == "fold":
                    page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
                else:
                    page.reload()
                    page.wait_for_function(booted(1), timeout=20000)
                    page.evaluate("k=>switchDoc(k)", "fig")
                    page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
                settle(page)
                open_reason(page, 1)
                self.assertEqual(page.evaluate(REASON, 1)["value"], "접어도 아는 이유")
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                self.assertEqual(self.note(pid), "접어도 아는 이유")
                self.assertEqual(len(self.edits), 1, self.edits)

    def test_a_landed_reason_with_a_crlf_line_under_it_is_not_written_again(self):
        """The reason written into an empty note, its answer lost; then Bob adds a line under it after a CRLF line break (as
        an agent's client may): [다시 시도] reads the note as the lost write's with a line under it - landed - and sends
        nothing (review of #313: only an LF was taken, so it was appended again)."""
        page = self.on("fig")
        pid = self.typed(page, 1, "한 번 쓴 이유")
        self.lose_answer = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        rev = self.pins()[pid]["rev"]
        body = {"note": "한 번 쓴 이유\r\n밥이 덧붙인 줄", "base_rev": rev}
        self.assertEqual(self.call("POST", "/api/pins/%d/edit" % pid, body, BOB)[0], 200)
        self.retry(page)
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=pid)
        settle(page)
        self.assertEqual(self.note(pid), "한 번 쓴 이유\r\n밥이 덧붙인 줄")
        self.assertEqual(len(self.edits), 1, self.edits)

    def test_a_failed_cancel_waits_for_the_newer_save_on_its_line(self):
        """'옛 이유' typed for verdict a, [판정 취소] held; then 2 and Enter on the line - a newer verdict's save held, its
        popover waiting for the number, '새 이유' typed - and the take-back fails before that save answers. Released, the
        newer verdict is the line's: a's draft becomes the page's draft (said with [보기]), not left on a, which no line
        marks any more (review of #313); the newer popover has its own text."""
        page = self.on("fig")
        a = self.typed(page, 1, "옛 이유")
        self.held_drop = []
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        self.held = []
        page.evaluate("searchToPage()")
        page.keyboard.press("2")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("새 이유")
        self.assertEqual(page.evaluate(POP, 1)["to"], "보류 판정 이유 · 판정 저장 중")
        held, self.held_drop = self.held_drop, None
        for r in held:
            r.abort()
        page.wait_for_function("()=>LINE.some(n=>n.title==='판정 취소 실패')")
        self.release()
        b = page.wait_for_function(
            "id=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict==='보류'); return p&&p.id;}", arg=a
        ).json_value()
        settle(page)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))
        drafts = page.evaluate(DRAFTS)
        self.assertEqual(
            (drafts.get("fig:p1"), drafts.get("fig:%d" % a), drafts.get("fig:%d" % b)),
            ("옛 이유", None, "새 이유"),
            drafts,
        )
        title = "판정 #%d 이유는 이 쪽의 초안으로 남겼습니다 · 줄의 [초안 있음]이 엽니다" % a
        self.assertTrue(page.evaluate("t=>LINE.some(n=>n.title===t&&n.act&&n.act.label==='보기')", title))
        self.assertEqual(page.evaluate(POP, 1)["value"], "새 이유")

    def test_a_failed_cancel_lets_the_reasons_own_write_settle_first(self):
        """'옛 이유' and Enter, its write held; [판정 취소] held too; a newer verdict b on the line; the take-back fails. Then:
        - the write lands: the reason is a's note and nothing is kept - no page's draft holding text already written,
          which would be written on b (review of #313: the draft had moved to the page before the write answered);
        - the write is lost: the draft becomes the page's draft only, not a's again; the status line's [다시 시도] of the
          reason then writes it on a, and the page's copy goes with it."""
        for case in ("lands", "lost"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                a = self.typed(page, 1, "옛 이유")
                self.held_edit = []
                page.keyboard.press("Enter")
                page.wait_for_function(
                    "()=>document.querySelector('#doc .pv-reason')&&document.querySelector('#doc .pv-reason').readOnly"
                )
                for _ in range(500):  # the edit is out (held), not just the pin read before it
                    if self.held_edit:
                        break
                    page.wait_for_timeout(20)
                self.assertEqual(len(self.held_edit), 1)
                self.held_drop = []
                page.locator(CANCEL % 1).click()
                page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
                page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                b = page.wait_for_function(
                    "id=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict==='보류'); return p&&p.id;}", arg=a
                ).json_value()
                held, self.held_drop = self.held_drop, None
                for r in held:
                    r.abort()
                page.wait_for_function("()=>LINE.some(n=>n.title==='판정 취소 실패')")
                page.wait_for_timeout(200)  # anything the failure would move has moved
                held, self.held_edit = self.held_edit, None
                self.assertEqual(len(held), 1, self.edits)
                for r in held:
                    self.forward(r) if case == "lands" else r.abort()
                settle(page)
                self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))
                drafts = page.evaluate(DRAFTS)
                if case == "lands":
                    self.assertEqual(self.note(a), "옛 이유")
                    self.assertEqual((drafts.get("fig:p1"), drafts.get("fig:%d" % a)), (None, None), drafts)
                    continue
                self.assertEqual(self.note(a), "")
                self.assertEqual((drafts.get("fig:p1"), drafts.get("fig:%d" % a)), ("옛 이유", None), drafts)
                # The reason's own failure offers [다시 시도] (pressed as its status-line action).
                page.evaluate(
                    "()=>{const n=[...NOTICES.values()].find(n=>n.title.startsWith('이유 저장 실패')); noticeAct(n.n);}"
                )
                page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
                settle(page)
                self.assertEqual(self.note(a), "옛 이유")
                self.assertEqual(page.evaluate(DRAFTS).get("fig:p1"), None)

    def wait_held_edit(self, page):
        """Wait until one POST /api/pins/N/edit is held (the pin read before it is not)."""
        for _ in range(500):
            if self.held_edit:
                break
            page.wait_for_timeout(20)
        self.assertEqual(len(self.held_edit or []), 1, self.edits)

    def test_a_reason_whose_write_was_out_when_the_verdict_changed_ends_on_one_verdict(self):
        """'한 판정에만' with Enter on verdict a, its write held; 보류 pressed on the line (verdict b) before it answers. The
        reason ends on exactly one verdict (RC failure test, s11):
        - written by the server but its answer lost: it stays a's, the status line says so ('이유는 이전 판정 #a 채택에
          저장됨 · 지금 판정은 #b 보류'), nothing is kept for b and no [다시 시도] is left;
        - lost before the server, or answered 500 without being written: the draft moves to b, a's failure and its
          [다시 시도] go, the status line says where it went; written from b's '초안 있음', it is b's note and not a's."""
        text = "한 판정에만"
        for case in ("landed", "lost", "500"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                a = self.typed(page, 1, text)
                self.held_edit = []
                page.keyboard.press("Enter")
                self.wait_held_edit(page)
                page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                b = page.wait_for_function(
                    "id=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict==='보류'); return p&&p.id;}", arg=a
                ).json_value()
                page.wait_for_timeout(200)  # the save's end has run (the line's verdict is b)
                held, self.held_edit = self.held_edit, None
                for r in held:
                    if case == "landed":
                        self.forward(_Swallowed(r))
                        r.abort()
                    elif case == "lost":
                        r.abort()
                    else:
                        r.fulfill(status=500, headers={"content-type": "application/json"}, body='{"error": "x"}')
                settle(page)
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                self.assertFalse([t for t in titles if t.startswith("이유 저장 실패")], titles)
                drafts = page.evaluate(DRAFTS)
                if case == "landed":
                    self.assertEqual((self.note(a), self.note(b)), (text, ""))
                    self.assertEqual(drafts, {}, drafts)
                    self.assertIn("이유는 이전 판정 #%d 채택에 저장됨 · 지금 판정은 #%d 보류" % (a, b), titles)
                    continue
                self.assertEqual(self.note(a), "")
                self.assertEqual(drafts, {"fig:%d" % b: text}, drafts)
                self.assertIn(
                    "판정 #%d 이유는 저장되지 않아 지금 판정의 초안으로 옮겼습니다 · 줄의 [초안 있음]이 엽니다" % a,
                    titles,
                )
                open_reason(page, 1)
                self.assertEqual(page.evaluate(REASON, 1)["value"], text)
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), ("", text))

    def test_a_restored_verdict_under_a_newer_one_gives_its_draft_to_the_line(self):
        """'되살린 초안' typed for verdict a, [판정 취소], then 보류 (verdict b) on the line, then the take-back's [되돌리기]:
        a is back but earlier than b, so no popover opens - and its draft becomes the page's draft, which the line marks,
        the status line names with [보기], and leaving the page asks about (RC failure test, s9: it stayed a's, reachable
        nowhere). A reload with such a draft kept for a verdict that is not current does the same, so its '줄의 [초안 있음]이
        엽니다' is true."""
        text = "되살린 초안"
        mark = '#doc .pv[data-page="1"] .pv-draft'
        page = self.on("fig")
        a = self.typed(page, 1, text)
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        b = self.press_page(page, 1, "보류")
        page.evaluate(
            """()=>{const n=[...NOTICES.values()].find(n=>n.title.includes('채택 취소')&&n.act&&n.act.label==='되돌리기'); noticeAct(n.n);}"""
        )
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(b))
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": text})
        self.assertTrue(page.locator(mark).is_visible())
        self.assertTrue(page.evaluate("hasUnsavedDrafts()"))
        self.assertTrue(
            page.evaluate(
                "t=>LINE.some(n=>n.title===t&&n.act&&n.act.label==='보기')",
                "판정 #%d 이유는 이 쪽의 초안으로 남겼습니다 · 줄의 [초안 있음]이 엽니다" % a,
            )
        )
        # A draft left on a verdict that is not current (an older viewer's), then a reload.
        page.evaluate("([a,t])=>{dropDraft(DOC,'p1'); putDraft(DOC,a,t,'',-1,{mode:'add'});}", [a, text])
        page.on("dialog", lambda d: d.accept())
        page.reload()
        page.wait_for_function(booted(2), timeout=20000)
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
        settle(page)
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": text})
        self.assertTrue(page.locator(mark).is_visible())
        self.assertTrue(
            page.evaluate("()=>LINE.some(n=>n.title==='저장 안 된 이유 초안 1건 · 줄의 [초안 있음]이 엽니다')")
        )

    def test_a_change_whose_lost_write_landed_is_not_a_conflict(self):
        """A saved reason changed to '고친 이유 1' and Enter, written by the server but its answer lost; then - with the field
        still open, or folded and opened again - changed to '고친 이유 2' and Enter: the note was its own write, so no
        '그사이 다른 곳에서 메모가 바뀌었습니다' shows its own text back and the change is written at once (RC failure test,
        s8 F2)."""
        field = '#doc .pv[data-page="1"] .pv-reason'
        for case in ("open", "reopened"):
            with self.subTest(case=case):
                self.drop_all()
                page = self.on("fig")
                pid = self.typed(page, 1, "원래 이유")
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                open_reason(page, 1)
                page.fill(field, "고친 이유 1")
                self.lose_answer = 1
                page.keyboard.press("Enter")
                page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                settle(page)
                self.assertEqual(self.note(pid), "고친 이유 1")
                if case == "reopened":
                    page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
                    self.reload(page)
                    open_reason(page, 1)
                    self.assertFalse(page.evaluate("()=>!!document.querySelector('#doc .pv-pop-cf')"))
                page.fill(field, "고친 이유 2")
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual(self.note(pid), "고친 이유 2")
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                self.assertFalse([t for t in titles if "메모가 바뀌었습니다" in t], titles)

    def test_a_verdict_written_before_a_500_is_the_lines_verdict(self):
        """The server writes 채택's pin and then answers 500: the list is read and the verdict found, so it is the line's
        verdict and no failure is said - a second press would have made a second verdict (RC failure test, s13)."""
        page = self.on("fig")
        self.pin_500 = 1
        pid = self.press_page(page, 1, "채택")
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(pid))
        titles = page.evaluate("()=>LINE.map(n=>n.title)")
        self.assertFalse([t for t in titles if t.startswith("판정 저장 실패")], titles)
        self.assertEqual(list(self.pins()), [pid])

    def test_a_changed_saved_reason_moves_only_the_persons_own_text(self):
        """'내 이유' saved, Bob adds '밥의 덧붙임' under it; the saved reason opened and its own line changed to '내 이유 고침',
        then - with the popover open, or folded ([접기]) - 보류 pressed on the line: the new verdict's draft is '내 이유 고침'
        only - Bob's line stays on the old verdict and is not copied as the person's reason (decision on the RC failure
        test; the folded draft carried it until the 0.4.36 RC failure test) - and Enter writes that on the new verdict."""
        field = '#doc .pv[data-page="1"] .pv-reason'
        for case in ("open", "folded"):
            with self.subTest(case=case):
                self.drop_all()
                page = self.on("fig")
                a = self.typed(page, 1, "내 이유")
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                self.assertEqual(
                    self.call("POST", "/api/pins/%d/edit" % a, {"note_append": "밥의 덧붙임"}, BOB)[0], 200
                )
                self.reload(page)
                before = open_reason(page, 1).input_value()
                self.assertRegex(before, r"^내 이유\n\(추가 \d{1,2}:\d{2}\) 밥의 덧붙임$")
                page.fill(field, before.replace("내 이유", "내 이유 고침", 1))
                if case == "folded":
                    page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
                page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                b = page.wait_for_function(
                    "id=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict==='보류'); return p&&p.id;}", arg=a
                ).json_value()
                settle(page)
                self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % b: "내 이유 고침"})
                if case == "open":
                    self.assertEqual(page.evaluate(POP, 1)["value"], "내 이유 고침")
                    page.locator(field).focus()
                else:
                    open_reason(page, 1)
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                self.assertEqual(self.note(b), "내 이유 고침")
                self.assertEqual(self.note(a), before)

    def test_a_failed_cancel_brings_back_the_unsent_reason(self):
        """'보내지 않은 이유' typed (no Enter), then [판정 취소] lost on the network: the verdict is back on the line and so is
        its field, with the text."""
        page = self.on("fig")
        pid = self.typed(page, 1, "보내지 않은 이유")
        self.lose_drop = 1
        page.locator(CANCEL % 1).click()
        page.wait_for_function("()=>LINE.some(n=>n.title==='판정 취소 실패')")
        settle(page)
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(pid))
        self.assertEqual(page.evaluate(REASON, 1)["value"], "보내지 않은 이유")
        self.assertEqual(self.edits, [])

    def test_cancelling_while_the_reason_is_on_its_way_says_nothing_of_it(self):
        """Enter, and [판정 취소] before the edit reaches the server: the edit then finds the pin gone, and the status line
        says the cancel only - no '이유 저장 실패'."""
        page = self.on("fig")
        pid = self.typed(page, 1, "가는 중")
        self.held_edit = []
        page.keyboard.press("Enter")
        page.wait_for_function(
            "()=>document.querySelector('#doc .pv-reason')&&document.querySelector('#doc .pv-reason').readOnly"
        )
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=pid)
        page.wait_for_timeout(200)
        held, self.held_edit = self.held_edit, None
        for r in held:
            self.forward(r)
        settle(page)
        titles = [n["title"] for n in page.evaluate(STATUS)]
        self.assertFalse([t for t in titles if t.startswith("이유 저장 실패") or "지워졌습니다" in t], titles)
        self.assertIn("판정 #%d 채택 취소 · 남은 판정 없음" % pid, titles)

    def lost_and_folded(self, page, text):
        """Verdict a on page 1 with text typed as its reason and Enter lost on the network before the server saw it - the
        status line offers a's [다시 시도] - then the popover folded ([접기]): the draft waits on a. Returns a."""
        a = self.typed(page, 1, text)
        self.lose_edit = 1
        page.keyboard.press("Enter")
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
        settle(page)
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
        page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
        return a

    def typed_value(self, page):
        """The text of page 1's open reason field."""
        return page.evaluate(REASON, 1)["value"]

    def retry_reason(self, page, pid=0):
        """Press the [다시 시도] of the reason's failure - of pin pid's, when given - (as its status-line action: the line may
        show another first)."""
        page.evaluate(
            "id=>{const n=[...NOTICES.values()].find(n=>n.title.startsWith('이유 저장 실패')&&"
            "(!id||n.source==='POST /api/pins/'+id+'/edit reason')); noticeAct(n.n);}",
            pid,
        )

    def test_a_draft_moved_twice_goes_when_the_old_verdicts_write_lands(self):
        """'두 번 옮긴 이유' for verdict a, its Enter lost and folded, then moved twice before a's [다시 시도] is pressed (#317 1):
        - a → b → c: 보류 (b), then 채택 (c) on the line, each save moving it to the new verdict;
        - a → 쪽 → c: [판정 취소] of a fails after 보류 (b) was saved meanwhile - it is the page's draft -, then 채택 (c).
        a's [다시 시도] writes it on a, and the copy on c goes with it: nothing is kept and the line marks no draft. (It
        remembered only the key it was last moved off, b's or the page's, so it stayed to be written on c too.)"""
        text = "두 번 옮긴 이유"
        for case in ("a → b → c", "a → 쪽 → c"):
            with self.subTest(case=case):
                self.drop_all()
                page = self.on("fig")
                a = self.lost_and_folded(page, text)
                if case == "a → b → c":
                    self.press_page(page, 1, "보류")
                else:
                    self.held_drop = []
                    page.locator(CANCEL % 1).click()
                    page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
                    page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                    page.wait_for_function("id=>OPEN_ALL.some(p=>p.id>id&&p.verdict==='보류')", arg=a)
                    held, self.held_drop = self.held_drop, None
                    for r in held:
                        r.abort()
                    page.wait_for_function("()=>LINE.some(n=>n.title==='판정 취소 실패')")
                    settle(page)
                    self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": text})
                c = self.press_page(page, 1, "채택")
                self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % c: text})
                self.retry_reason(page)
                page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
                settle(page)
                self.assertEqual((self.note(a), self.note(c)), (text, ""))
                self.assertEqual(page.evaluate(DRAFTS), {})
                self.assertEqual(page.locator('#doc .pv[data-page="1"] .pv-draft').count(), 0)

    def test_a_moved_draft_open_when_the_old_verdicts_write_lands_lets_it_go(self):
        """'옮긴 이유' for verdict a, its Enter lost and folded, then 보류 (b) on the line - the draft moves to b - and b's
        '초안 있음' opened before a's [다시 시도] is pressed (#317 2). That write lands:
        - the popover untouched: it closes - the reason is a's, and the status line says so ('이유는 이전 판정 #a 채택에
          저장됨 · 지금 판정은 #b 보류') -, the focus is on the line's reason control, a digit typed on makes no verdict, and
          moving on writes nothing on b (the popover kept the text, and its Enter or moving on wrote it on b too);
        - a line typed under it: the popover keeps that line only and says the rest went; Enter writes it on b;
        - Enter pressed in it while a's write is out: it waits - no second edit goes out - then closes the same way."""
        text = "옮긴 이유"
        for case in ("untouched", "typed on", "enter first"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                a = self.lost_and_folded(page, text)
                b = self.press_page(page, 1, "보류")
                self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % b: text})
                open_reason(page, 1)
                if case == "typed on":
                    page.keyboard.press("Shift+Enter")
                    page.keyboard.type("더 쓴 줄")
                if case == "enter first":
                    self.held_edit = []
                self.retry_reason(page)
                if case == "enter first":
                    self.wait_held_edit(page)
                    page.keyboard.press("Enter")  # the focus stayed in the field
                    page.wait_for_timeout(300)  # anything it would send has been sent (held)
                    held, self.held_edit = self.held_edit, None
                    self.assertEqual(len(held), 1, self.edits)
                    for r in held:
                        self.forward(r)
                page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
                settle(page)
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                if case == "typed on":
                    got = page.evaluate(REASON, 1)
                    self.assertEqual((got["value"], got["focused"]), ("더 쓴 줄", True))
                    self.assertIn("이유 일부는 이전 판정 #%d 채택에 저장됨 · 초안에는 나머지를 남겼습니다" % a, titles)
                    page.keyboard.press("Enter")
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                    settle(page)
                    self.assertEqual((self.note(a), self.note(b)), (text, "더 쓴 줄"))
                    continue
                self.assertIsNone(page.evaluate(POP, 1))
                self.assertEqual(page.evaluate(DRAFTS), {})
                self.assertIn("이유는 이전 판정 #%d 채택에 저장됨 · 지금 판정은 #%d 보류" % (a, b), titles)
                self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
                # A digit typed on makes no verdict - also after an Enter that waited, whose field was disabled (review
                # of #323: only a field typed in guarded the keys, and 2 took b back).
                page.keyboard.press("2")
                settle(page)
                self.assertEqual(sorted(self.pins()), [a, b])
                page.evaluate("k=>switchDoc(k)", "ms")
                page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), (text, ""))
                self.assertEqual(len(self.edits), 2, self.edits)  # the lost Enter and a's [다시 시도]

    def test_a_copys_write_waits_out_an_old_write_whose_answer_is_lost(self):
        """'답을 잃은 이유' for verdict a, its Enter lost and folded, then 보류 (b): the draft moves to b, b's '초안 있음' is
        opened, a's [다시 시도] is pressed and held, and Enter is pressed in the copy, which waits for it. a's write lands
        but its answer is lost (review of #323, 1: the copy went on after that failure and the reason landed on both):
        - a is read: the reason is on a, so nothing is written on b - the popover closes, nothing is kept, and a's failure
          goes;
        - that read is lost too: whether it landed is not known, so nothing is written either - the text stays in the
          field and as b's draft, and the status line says the save failed; Enter again reads a and closes."""
        text = "답을 잃은 이유"
        for case in ("read", "read lost"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                a = self.lost_and_folded(page, text)
                b = self.press_page(page, 1, "보류")
                open_reason(page, 1)
                self.held_edit = []
                self.retry_reason(page)
                self.wait_held_edit(page)
                page.keyboard.press("Enter")  # the focus stayed in the field: it waits for a's write
                page.wait_for_timeout(300)  # anything it would send has been sent (held)
                held, self.held_edit = self.held_edit, None
                self.assertEqual(len(held), 1, self.edits)
                if case == "read lost":
                    self.lose_read = a
                for r in held:
                    self.forward(_Swallowed(r))
                    r.abort()
                if case == "read lost":
                    page.wait_for_function(
                        "id=>LINE.some(n=>n.source==='POST /api/pins/'+id+'/edit reason')", arg=b, timeout=10000
                    )
                    settle(page)
                    self.assertEqual((self.note(a), self.note(b)), (text, ""))
                    got = page.evaluate(REASON, 1)
                    self.assertEqual((got["value"], got["focused"]), (text, True))
                    self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % b: text})
                    page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), (text, ""))
                self.assertEqual(page.evaluate(DRAFTS), {})
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                self.assertFalse([t for t in titles if t.startswith("이유 저장 실패")], titles)
                self.assertIn("이유는 이전 판정 #%d 채택에 저장됨 · 지금 판정은 #%d 보류" % (a, b), titles)
                self.assertEqual(len(self.edits), 2, self.edits)  # the lost Enter and a's [다시 시도]

    def test_a_moved_part_leaves_by_its_place_not_by_its_words(self):
        """'같은 문장' for verdict a, its Enter lost and folded, then 보류 (b); b's '초안 있음' opened, a line typed above it and
        two under it, the last one '같은 문장' again, typed on purpose. a's [다시 시도] lands: the moved sentence leaves -
        the one typed again stays (review of #323, 2: the text was matched by its words, and the last one went)."""
        page = self.on("fig")
        a = self.lost_and_folded(page, "같은 문장")
        self.press_page(page, 1, "보류")
        open_reason(page, 1)
        caret_to_start(page)
        page.keyboard.type("다른 줄")
        page.keyboard.press("Shift+Enter")
        caret_to_end(page)
        page.keyboard.press("Shift+Enter")
        page.keyboard.type("새 줄")
        page.keyboard.press("Shift+Enter")
        page.keyboard.type("같은 문장")
        self.assertEqual(page.evaluate(REASON, 1)["value"], "다른 줄\n같은 문장\n새 줄\n같은 문장")
        self.retry_reason(page)
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
        settle(page)
        self.assertEqual(self.note(a), "같은 문장")
        self.assertEqual(page.evaluate(REASON, 1)["value"], "다른 줄\n새 줄\n같은 문장")

    def test_text_typed_next_to_a_moved_sentence_moves_the_sentence_whole(self):
        """'문장 끝' for verdict a, its Enter written by the server but its answer lost; the field stays open and 보류 (b) is
        pressed - the popover follows to b. Typed on the same line next to the moved sentence, then Enter (RC failure test
        of 0.4.36: the sentence was taken out as a's, and only the fragment was written on b, without a word):
        - ' 더함' at its end, or '앞말 ' at its start: the edited sentence is a new one, written whole on b;
        - only spaces at its end: it is still a's sentence, so nothing is written on b."""
        text = "문장 끝"
        field = '#doc .pv[data-page="1"] .pv-reason'
        for case, caret, more, want in (
            ("end", caret_to_end, " 더함", "문장 끝 더함"),
            ("start", caret_to_start, "앞말 ", "앞말 문장 끝"),
            ("spaces", caret_to_end, "   ", ""),
        ):
            with self.subTest(case=case):
                self.drop_all()
                page = self.on("fig")
                a = self.typed(page, 1, text)
                self.lose_answer = 1
                page.keyboard.press("Enter")
                page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                settle(page)
                page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                b = page.wait_for_function(
                    "id=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict==='보류'); return p&&p.id;}", arg=a
                ).json_value()
                settle(page)
                self.assertEqual(page.evaluate(POP, 1)["value"], text)
                page.locator(field).focus()
                caret(page)
                page.keyboard.type(more)
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), (text, want))
                self.assertEqual(page.evaluate(DRAFTS), {})

    def test_a_moved_part_with_spaces_after_it_leaves_too(self):
        """'공백 뒤 이유' typed with two spaces after it for verdict a - its write sends it trimmed -, its Enter lost and
        folded, then 보류 (b); b's '초안 있음' opened and a line typed under it. a's [다시 시도] lands: the moved line leaves,
        spaces and all, and the typed line stays (review of #323, 3: the spaces, or a CRLF, kept it from being found, and
        it was written on b too). A part followed by a CRLF leaves with it."""
        page = self.on("fig")
        a = self.lost_and_folded(page, "공백 뒤 이유  ")
        self.press_page(page, 1, "보류")
        open_reason(page, 1)
        caret_to_end(page)
        page.keyboard.press("Shift+Enter")
        page.keyboard.type("더 쓴 줄")
        self.retry_reason(page)
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
        settle(page)
        self.assertEqual(self.note(a), "공백 뒤 이유")
        self.assertEqual(page.evaluate(REASON, 1)["value"], "더 쓴 줄")
        cut = page.evaluate(
            "()=>cutWrittenParts('옛 이유\\r\\n새 이유',[{k:'fig:9',s:0,e:4,tried:[]}],'fig:9','옛 이유')"
        )
        self.assertEqual(cut, {"text": "새 이유", "from": []})

    def test_a_draft_whose_write_may_have_landed_is_checked_before_it_is_written_elsewhere(self):
        """'들어갔을 이유' for verdict a, its Enter written by the server but its answer lost, and folded; then a newer verdict
        b on the line - saved here (the draft moves to b), or in another tab and then a reload (the draft, on a verdict that
        is not current, becomes the page's draft). Opened on b and Enter: a is read first - the reason is on a - so nothing
        is written on b, the popover closes and says where the reason is (review of #323, 4: the lost write was let go with
        the move, and the reason was written on b too)."""
        text = "들어갔을 이유"
        for case in ("here", "another tab and a reload"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                page.on("dialog", lambda d: d.accept())
                a = self.typed(page, 1, text)
                self.lose_answer = 1
                page.keyboard.press("Enter")
                page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                settle(page)
                self.assertEqual(self.note(a), text)  # the server has it
                page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
                page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
                if case == "here":
                    b = self.press_page(page, 1, "보류")
                else:
                    b = self.press_page(self.on("fig"), 1, "보류")
                    page.reload()
                    page.wait_for_function(booted(2), timeout=20000)
                    page.evaluate("k=>switchDoc(k)", "fig")
                    page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
                    settle(page)
                    self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": text})
                open_reason(page, 1)
                self.assertEqual(page.evaluate(REASON, 1)["value"], text)
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), (text, ""))
                self.assertEqual(page.evaluate(DRAFTS), {})
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                self.assertIn("이유는 이전 판정 #%d 채택에 저장됨 · 지금 판정은 #%d 보류" % (a, b), titles)
                self.assertEqual(len(self.edits), 1, self.edits)  # a's, whose answer was lost

    def test_a_moved_draft_written_on_its_new_verdict_takes_the_old_retry_away(self):
        """'옮겨 쓴 이유' for verdict a, its Enter lost and folded, then 보류 (b) on the line - the draft moves to b - and written
        there from b's '초안 있음' (#317, the other order):
        - a's failure and its [다시 시도] go once b has the reason (pressed, it wrote the reason on a too);
        - a's [다시 시도] pressed while b's write is out waits for it, and sends nothing once b has the reason.
        The reason is b's only. Before it is written on b, a's lost write - it may still be on its way - is fenced off: a's
        note written back as it is, against the rev that write was sent against (#327); that is the edit held here."""
        text = "옮겨 쓴 이유"
        for case in ("after", "while out"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits = []
                page = self.on("fig")
                a = self.lost_and_folded(page, text)
                b = self.press_page(page, 1, "보류")
                open_reason(page, 1)
                if case == "while out":
                    self.held_edit = []
                page.keyboard.press("Enter")
                if case == "while out":
                    self.wait_held_edit(page)
                    self.retry_reason(page)
                    page.wait_for_timeout(300)  # anything it would send has been sent (held)
                    held, self.held_edit = self.held_edit, None
                    self.assertEqual(len(held), 1, self.edits)
                    for r in held:
                        self.forward(r)
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')")
                settle(page)
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                self.assertFalse([t for t in titles if t.startswith("이유 저장 실패")], titles)
                self.assertEqual((self.note(a), self.note(b)), ("", text))
                # the lost Enter, the fence on a and b's
                self.assertEqual(
                    self.edits,
                    [{"note": text, "base_rev": 0}, {"note": "", "base_rev": 0}, {"note": text, "base_rev": 0}],
                )

    def test_an_old_write_still_on_its_way_is_fenced_off_before_the_copy_is_written(self):
        """'아직 오는 이유' for verdict a: its Enter loses its answer at once, but the request reaches the server only later -
        it was still on its way -, and the draft moves to 보류 (b) and is written there from b's '초안 있음' (#327 1: a read of
        a found its rev unchanged, so the copy was written on b, and the old request landed on a after it). Before b is
        written, a's note is written back as it is against the rev that request was sent against - a fence:
        - the fence first: b has the reason, and the old request, arriving, is refused (409): a has none;
        - the old request first, between the read and the fence: the fence is refused, and its answer shows the reason on
          a, so nothing is written on b - the popover closes and the status line says where the reason is;
        - Enter's write out when the verdict changed (보류 before its answer), then its answer lost: the draft moved to b
          keeps a's request as one that may still land, and its write on b is fenced the same way;
        - the fence's own answer lost (it landed): nothing is known, so nothing is written on b - the draft stays and b's
          failure offers [다시 시도]; the old request is refused, and the retry finds a's one change since its rev was the
          fence (the note is not exactly what the old request made), so it writes b."""
        text = "아직 오는 이유"
        fence = {"note": "", "base_rev": 0}
        for case in ("fence first", "old first", "out at the change", "fence lost"):
            with self.subTest(case=case):
                self.drop_all()
                self.edits, self.late = [], []
                page = self.on("fig")
                a = self.typed(page, 1, text)
                if case == "out at the change":
                    self.held_edit = []
                    page.keyboard.press("Enter")
                    self.wait_held_edit(page)
                    page.locator('#doc .pv[data-page="1"] button[data-key="보류"]').click()
                    b = page.wait_for_function(
                        "id=>{const p=OPEN_ALL.find(p=>p.id>id&&p.verdict==='보류'); return p&&p.id;}", arg=a
                    ).json_value()
                    page.wait_for_timeout(200)  # the save's end has run (the line's verdict is b)
                    (held,), self.held_edit = self.held_edit, None
                    self.late.append(_Late(held))
                    held.abort()
                    page.wait_for_function("()=>LINE.some(n=>n.source==='reason-onto')")
                    settle(page)
                    self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % b: text})
                else:
                    self.late_edit = 1
                    page.keyboard.press("Enter")
                    page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                    settle(page)
                    page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
                    b = self.press_page(page, 1, "보류")
                self.assertEqual((self.note(a), len(self.late)), ("", 1))  # the old request has not arrived
                open_reason(page, 1)
                if case == "old first":
                    self.held_edit = []
                if case == "fence lost":
                    self.lose_answer = 1
                page.keyboard.press("Enter")
                if case == "old first":
                    self.wait_held_edit(page)
                    self.assertEqual(self.edits[-1], fence)
                    self.forward(self.late.pop())  # the old request lands
                    held, self.held_edit = self.held_edit, None
                    for r in held:
                        self.forward(r)  # the fence, refused
                if case == "fence lost":
                    page.wait_for_function("id=>LINE.some(n=>n.source==='POST /api/pins/'+id+'/edit reason')", arg=b)
                    settle(page)
                    self.assertEqual((self.note(b), page.evaluate(DRAFTS)), ("", {"fig:%d" % b: text}))
                    self.forward(self.late.pop())  # the old request arrives: refused, the fence has landed
                    pin = self.pins()[a]
                    self.assertEqual((pin["note"], pin["rev"]), ("", 1))
                    # one change since a's rev: it was a's write only when the note is exactly what that write made
                    landed = (
                        "([p,note,rev])=>hasLanded({text:'옛 줄',rev:0,pre:'',stamp:false,post:''},{...p,note,rev})"
                    )
                    self.assertFalse(page.evaluate(landed, [pin, "옛 줄\n다음 줄", 1]))
                    self.assertTrue(page.evaluate(landed, [pin, "옛 줄\n다음 줄", 2]))
                    self.assertTrue(page.evaluate(landed, [pin, "옛 줄", 1]))
                    self.retry_reason(page, b)
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual(page.evaluate(DRAFTS), {})
                self.assertIn(fence, self.edits)
                if case == "old first":
                    self.assertEqual((self.note(a), self.note(b)), (text, ""))
                    titles = page.evaluate("()=>LINE.map(n=>n.title)")
                    self.assertIn("이유는 이전 판정 #%d 채택에 저장됨 · 지금 판정은 #%d 보류" % (a, b), titles)
                    continue
                self.assertEqual((self.note(a), self.note(b)), ("", text))
                for r in self.late:
                    self.forward(r)  # the old request arrives now
                self.assertEqual((self.note(a), self.pins()[a]["rev"]), ("", 1))  # refused: the fence moved the rev

    def test_a_copys_lost_write_takes_the_old_verdicts_retry_away(self):
        """'넘겨준 이유' for verdict a, its Enter lost and folded, then 보류 (b) and the copy written there from b's '초안 있음',
        a's lost write fenced off first - and b's write loses its answer on the network. It may have landed on b, so a's
        failure and its [다시 시도] go (#327, the other order: pressed, it wrote the reason on a, and b's request could land
        as well); b's stays, and its [다시 시도] writes the reason on b."""
        text = "넘겨준 이유"
        page = self.on("fig")
        a = self.lost_and_folded(page, text)
        b = self.press_page(page, 1, "보류")
        open_reason(page, 1)
        self.lose_edit_on = b
        page.keyboard.press("Enter")
        failed = "()=>[...NOTICES.values()].filter(n=>n.title.startsWith('이유 저장 실패')).map(n=>n.source)"
        page.wait_for_function("id=>LINE.some(n=>n.source==='POST /api/pins/'+id+'/edit reason')", arg=b)
        settle(page)
        self.assertEqual(page.evaluate(failed), ["POST /api/pins/%d/edit reason" % b])
        self.retry_reason(page)
        page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 보류')", arg=b, timeout=10000)
        settle(page)
        self.assertEqual((self.note(a), self.note(b)), ("", text))
        self.assertEqual(page.evaluate(failed), [])
        self.assertEqual(page.evaluate(DRAFTS), {})

    def test_a_moved_part_brought_back_after_its_old_verdict_has_it_leaves(self):
        """'숨은 이유' for verdict a: its Enter fails before anything is sent (the pin's read is lost, so no write of it may
        land), and is folded; then 보류 (b), b's '초안 있음' opened and a letter typed inside the moved sentence - the part
        goes with it - and a's [다시 시도] writes the sentence on a. Ctrl+Z then brings the sentence back with its part, and
        the part leaves at once, as it would have had it been there (review of #327's fix: it came back as it was, and Enter
        wrote the sentence on b too):
        - alone in the field: the popover closes and says where the reason is; nothing is written on b;
        - with a line typed under it: the field keeps that line and says the rest went; Enter writes it on b;
        - not while an input method composes (Codex confirmation): its last letter replaced by a composition that passes
          through '유' again on its way to '율' leaves the popover open, and the committed '숨은 이율' is written on b."""
        text = "숨은 이유"
        for case in ("alone", "with a line", "composing"):
            with self.subTest(case=case):
                self.drop_all()
                page = self.on("fig")
                a = self.typed(page, 1, text)
                self.lose_read = a
                page.keyboard.press("Enter")
                page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))")
                settle(page)
                page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
                page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
                b = self.press_page(page, 1, "보류")
                open_reason(page, 1)
                if case == "with a line":
                    caret_to_end(page)
                    page.keyboard.press("Shift+Enter")
                    page.keyboard.type("더 쓴 줄")
                if case == "composing":
                    ime = page.context.new_cdp_session(page)
                    caret_to_end(page)
                    page.keyboard.press("Shift+ArrowLeft")
                    ime.send("Input.imeSetComposition", {"text": "ㅇ", "selectionStart": 1, "selectionEnd": 1})
                    self.assertEqual(self.typed_value(page), "숨은 이ㅇ")
                else:
                    caret_to_start(page)
                    page.keyboard.press("ArrowRight")
                    page.keyboard.type("X")  # inside the moved sentence: it is a new one now
                self.retry_reason(page, a)
                page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
                settle(page)
                self.assertEqual(self.note(a), text)
                self.assertEqual(page.evaluate(REASON, 1)["focused"], True)
                if case == "composing":
                    ime.send("Input.imeSetComposition", {"text": "유", "selectionStart": 1, "selectionEnd": 1})
                    settle(page)
                    self.assertEqual(self.typed_value(page), text)  # composing still: the popover stays
                    ime.send("Input.imeSetComposition", {"text": "율", "selectionStart": 1, "selectionEnd": 1})
                    ime.send("Input.insertText", {"text": "율"})
                    settle(page)
                    self.assertEqual(self.typed_value(page), "숨은 이율")
                    page.keyboard.press("Enter")
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                    settle(page)
                    self.assertEqual((self.note(a), self.note(b)), (text, "숨은 이율"))
                    continue
                undo_edit(page)
                settle(page)
                titles = page.evaluate("()=>LINE.map(n=>n.title)")
                if case == "alone":
                    self.assertIsNone(page.evaluate(REASON, 1))
                    self.assertIn("이유는 이전 판정 #%d 채택에 저장됨 · 지금 판정은 #%d 보류" % (a, b), titles)
                    self.assertEqual((self.note(a), self.note(b)), (text, ""))
                    self.assertEqual(page.evaluate(DRAFTS), {})
                    continue
                self.assertEqual(self.typed_value(page), "더 쓴 줄")
                self.assertIn("이유 일부는 이전 판정 #%d 채택에 저장됨 · 초안에는 나머지를 남겼습니다" % a, titles)
                page.locator('#doc .pv[data-page="1"] .pv-reason').focus()
                page.keyboard.press("Enter")
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), (text, "더 쓴 줄"))

    def test_the_undo_record_keeps_every_text_with_a_part(self):
        """The undo record on its own (placeParts): '옮긴 이유' all a part moved off pin 9, a letter typed inside it, then
        many more inputs - 250 letters, more than a count of records would keep -, then the field back at '옮긴 이유' at
        once (one undo of grouped typing): the part comes back (review of #327's fix: a record of the newest 200 let it
        go). Past its budget of characters the record lets the texts without a part go, oldest first, and keeps those
        with one."""
        page = self.on("fig")
        got = page.evaluate(
            """()=>{const r={text:'옮긴 이유',via:[{k:'fig:9',s:0,e:5,tried:[]}]};
              const step=(t,c)=>{const was=r.text; r.text=t; r.via=placeParts(r,was,c);};
              step('옮X긴 이유',2); const lost=r.via.length; let t='옮X긴 이유';
              for(let i=0;i<250;i++){t+='x'; step(t,t.length);}
              step('옮긴 이유',1); const back=r.via;
              for(let i=0;i<600;i++)step('y'.repeat(500)+i,501);   // 300,000 characters without a part
              const kept=r.hist.seen.has('옮긴 이유'),size=r.hist.size; step('옮긴 이유',1);
              return {lost,back,kept,size,again:r.via};}"""
        )
        part = [{"k": "fig:9", "s": 0, "e": 5, "tried": []}]
        self.assertEqual((got["lost"], got["back"], got["again"]), (0, part, part))
        self.assertTrue(got["kept"])
        self.assertLessEqual(got["size"], 200000)

    def test_an_edit_inside_a_moved_part_taken_back_keeps_where_it_came_from(self):
        """'되돌린 이유' for verdict a, its Enter lost and folded, then 보류 (b) and b's '초안 있음' opened. Inside the moved
        sentence something is changed and taken back: the part goes with the change and comes back with the text (#327 2:
        the undo brought the text back without it, so a's [다시 시도] landing left the copy, to be written on b too):
        - a letter typed, then undone (Ctrl+Z);
        - that, redone (the change again, without the part) and undone again;
        - a paste, then undone;
        - an input method's composition given up;
        - a composition committed, then undone.
        a's [다시 시도] lands: the copy goes - the popover closes and nothing is kept. A letter typed and left there makes
        a new sentence, which stays and is written on b."""
        text = "되돌린 이유"
        for case in ("undo", "redo", "paste", "composition given up", "composition undone", "kept"):
            with self.subTest(case=case):
                self.drop_all()
                page = self.on("fig")
                a = self.lost_and_folded(page, text)
                b = self.press_page(page, 1, "보류")
                open_reason(page, 1)
                caret_to_start(page)
                page.keyboard.press("ArrowRight")  # inside the moved sentence, after its first letter
                if case in ("undo", "redo", "kept"):
                    page.keyboard.type("X")
                    self.assertEqual(self.typed_value(page), "되X돌린 이유")
                    if case != "kept":
                        undo_edit(page)
                    if case == "redo":
                        redo_edit(page)
                        self.assertEqual(self.typed_value(page), "되X돌린 이유")
                        undo_edit(page)
                elif case == "paste":  # its last word copied, and pasted inside it
                    caret_to_end(page)
                    page.keyboard.press("Shift+ArrowLeft")
                    page.keyboard.press("Shift+ArrowLeft")
                    copy_selection(page)
                    caret_to_start(page)
                    page.keyboard.press("ArrowRight")
                    paste_clipboard(page)
                    self.assertEqual(self.typed_value(page), "되이유돌린 이유")
                    undo_edit(page)
                else:
                    cdp = page.context.new_cdp_session(page)
                    cdp.send("Input.imeSetComposition", {"text": "가", "selectionStart": 1, "selectionEnd": 1})
                    self.assertEqual(self.typed_value(page), "되가돌린 이유")
                    if case == "composition given up":
                        cdp.send("Input.imeSetComposition", {"text": "", "selectionStart": 0, "selectionEnd": 0})
                    else:
                        cdp.send("Input.insertText", {"text": "가"})
                        self.assertEqual(self.typed_value(page), "되가돌린 이유")
                        undo_edit(page)
                if case == "kept":
                    self.retry_reason(page)
                    page.wait_for_function("id=>LINE.some(n=>n.title==='이유 저장됨 · 판정 #'+id+' 채택')", arg=a)
                    settle(page)
                    self.assertEqual(self.typed_value(page), "되X돌린 이유")
                    page.keyboard.press("Enter")
                    page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                    settle(page)
                    self.assertEqual((self.note(a), self.note(b)), (text, "되X돌린 이유"))
                    continue
                self.assertEqual(self.typed_value(page), text)
                self.retry_reason(page)
                page.wait_for_function("()=>!document.querySelector('#doc .pv-reason')", timeout=10000)
                settle(page)
                self.assertEqual((self.note(a), self.note(b)), (text, ""))
                self.assertEqual(page.evaluate(DRAFTS), {})


# The open reason popover of page n's line: its field's text and focus, what it says of the draft (pv-pop-st) and of the keys
# (pv-pop-h), whom it is for (pv-pop-to), and its box against the line's - or null when none is open.
POP = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'), p=l&&l.querySelector('.pv-pop'); if(!p) return null;
  const f=p.querySelector('.pv-reason'), t=s=>{const e=p.querySelector(s); return e?e.textContent.replace(/\\s+/g,' ').trim():null;};
  const b=p.getBoundingClientRect(), lb=l.getBoundingClientRect();
  return {value: f.value, focused: document.activeElement===f, state: t('.pv-pop-st'), hint: t('.pv-pop-h'), to: t('.pv-pop-to'),
    clear: !!p.querySelector('[data-act="pv-reason-clear"]'), top: b.top, bottom: b.bottom, line: {top: lb.top, bottom: lb.bottom}};}"""
# The reason drafts this tab keeps (sessionStorage), by '<doc>:<pin id>': their text.
DRAFTS = """()=>{const o={}; for(let i=0;i<sessionStorage.length;i++){const k=sessionStorage.key(i); if(!k.startsWith('limnReason:'))continue;
  const d=JSON.parse(sessionStorage.getItem(k)).d||{}; Object.keys(d).forEach(x=>{o[x]=d[x].text;});} return o;}"""
# The way to page n's reason on its line, which reads '초안 있음' while a draft waits there; and whether the status line has
# said that a verdict was taken back elsewhere.
REASON_OPEN = '#doc .pv[data-page="%d"] [data-act="pv-reason-open"]'
TAKEN_BACK = "()=>LINE.some(n=>n.title.includes('다른 곳에서 거둬졌습니다'))"
# The messages on the status line, shown or behind another, that say a verdict's save failed.
FAILED_SAVES = "()=>LINE.map(n=>n.title).filter(t=>t.startsWith('판정 저장 실패'))"
KEY_MARKS = "n=>document.querySelectorAll('#doc .pv[data-page=\"'+n+'\"] button[data-kn]').length"


class ReasonKeys(VerdictBase):
    """The keys and the reason (the 0.4.34 RC's rule): no save opens the popover. Before it opens, 1-5 are the line's verdict
    keys (1 then 2 saves 보류); the line offers 'Enter 이유 쓰기' and Enter opens it with the focus; once open, every digit
    typed is text ('12월 값이 튐'), also one an input method composes."""

    def test_digits_before_enter_change_the_verdict_and_after_it_are_text(self):
        """1 saves 채택 and opens nothing; 2 saves 보류 (the 채택 pin keeps no note); Enter opens 보류's popover with the focus,
        the line's words carrying no key marks; '12월 값이 튐' is typed whole - no verdict is made - and Enter saves it."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        self.assertEqual(page.evaluate(ADD_TEXT, 1), "Enter 이유 쓰기")
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length>=2")
        settle(page)
        pins = sorted(self.pins().values(), key=lambda p: p["id"])
        self.assertEqual([(p["verdict"], p["note"]) for p in pins], [("채택", ""), ("보류", "")])
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        self.assertTrue(page.evaluate(REASON, 1)["focused"])
        self.assertEqual(page.evaluate(KEY_MARKS, 1), 0)
        page.keyboard.type("12월 값이 튐")
        settle(page)
        self.assertEqual(len(self.pins()), 2)
        self.assertEqual(page.evaluate(REASON, 1)["value"], "12월 값이 튐")
        self.assertNotIn("숫자", page.evaluate(POP, 1)["hint"])
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pins[1]["id"])
        settle(page)
        self.assertEqual({p["verdict"]: p["note"] for p in self.pins().values()}, {"채택": "", "보류": "12월 값이 튐"})

    def test_esc_then_a_digit_changes_the_verdict_and_the_draft_follows(self):
        """1, Enter and '옮길 이유' typed; Esc lets the focus go (the draft stays) and 2 then saves 보류: the 채택 pin gets
        nothing and the popover, now for 보류, holds the draft and says where it came from."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.type("옮길 이유")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate(KEY_MARKS, 1), 3)
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length>=2")
        settle(page)
        one, two = sorted(self.pins())
        got = page.evaluate(POP, 1)
        self.assertEqual(
            (got["value"], got["to"]), ("옮길 이유", "판정 #%d 보류 이유 · #%d 채택에서 옮김" % (two, one))
        )
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % two: "옮길 이유"})
        self.assertEqual(self.pins()[one]["note"], "")

    def test_a_digit_in_an_empty_field_is_text_and_one_composed_too(self):
        """1 and Enter: in the empty field 2 is text (no verdict is made), and a keydown of 3 an input method is composing
        changes nothing either."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.press("2")
        page.evaluate(
            """()=>document.querySelector('#doc .pv-reason').dispatchEvent(new KeyboardEvent('keydown',{key:'3',bubbles:true,cancelable:true,isComposing:true}))"""
        )
        settle(page)
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["채택"])
        self.assertEqual(page.evaluate(REASON, 1), {"focused": True, "value": "2", "placeholder": "이유 (선택)"})


# Marks the open reason field (FIELD) and records the end of a composition in it (ENDED: the text it committed).
MARK_FIELD = """()=>{const f=document.querySelector('#doc .pv-pop .pv-reason'); window.FIELD=f; window.ENDED=null;
  f.addEventListener('compositionend',e=>{window.ENDED=e.data;});}"""
# The open reason field now: whether it is the one marked, its text and focus, and what a composition in it committed.
FIELD_NOW = """()=>{const f=document.querySelector('#doc .pv-pop .pv-reason');
  return f&&{same: f===window.FIELD, value: f.value, focused: document.activeElement===f, ended: window.ENDED};}"""
# Whether the pages were built again with the page more (n before it) and whether the marked field still has the focus.
REBUILT = "n=>[META.pages.length===n+1, document.activeElement===window.FIELD]"


# In the focused field: a composition ended by an Esc whose code is 'Unidentified', that Esc and its repeat, then a
# Shift+Enter and three repeats with the same code - all the page's own events, in one task. Whether each keydown went
# uncanceled (dispatchEvent).
UNIDENTIFIED_KEYS = """()=>{const f=document.activeElement,
  k=o=>f.dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,cancelable:true,composed:true,code:'Unidentified',...o}));
  f.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true,data:''}));
  k({key:'Process',keyCode:229,isComposing:true});
  f.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true,data:'글'}));
  const out=[k({key:'Escape',keyCode:27}),k({key:'Escape',keyCode:27,repeat:true}),k({key:'Enter',keyCode:13,shiftKey:true})];
  for(let i=0;i<3;i++)out.push(k({key:'Enter',keyCode:13,shiftKey:true,repeat:true}));
  return out;}"""

# A handler of the next composition's end that takes ms (the page's own, after the viewer's, busy all that time), and the
# time from that end to the next input after it, in COMMIT_GAP (the events' own times).
SLOW_END = """ms=>{window.COMMIT_GAP=null; let end=null;
  addEventListener('compositionend',e=>{end=e.timeStamp; const t=performance.now(); while(performance.now()-t<ms);},{once:true});
  addEventListener('input',e=>{if(end!==null&&window.COMMIT_GAP===null)window.COMMIT_GAP=e.timeStamp-end;});}"""
# What the input method composes, one preedit after another: '글', and '문자' (two syllables showing at once).
GEUL = ("ㄱ", "그", "글")
MUNJA = ("ㅁ", "무", "문", "문ㅈ", "문자")
# A new build with a page more (the last one twice): the pages are to be built again.
GROW = "()=>{refreshDoc({...META,pages:META.pages.concat(META.pages.slice(-1))});}"


class ReasonComposition(VerdictBase):
    """A reason typed with an input method (Hangul): the syllable still composing is part of the text, also when the line
    is drawn again under it (#352)."""

    def test_a_save_landing_mid_syllable_keeps_the_field_its_text_and_composition(self):
        """2 (its save held), Enter, '묶이는 이' typed and '유' left composing; the save lands and binds the popover, and
        the line gains the pressed word's context before it. The field is the same element with '묶이는 이유' and the
        focus, its composition going on; committed and Enter, the note is the whole text. Drawn again by place, the field
        was replaced and came back empty: the committed '유' was the note."""
        page = self.on("fig")
        cdp = page.context.new_cdp_session(page)
        self.held = []
        page.keyboard.press("2")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("묶이는 이")
        page.evaluate(MARK_FIELD)
        ime_compose(cdp, "ㅇ", "유")
        self.release()
        page.wait_for_function("()=>OPEN_ALL.length===1&&!!REASON_SESSION&&REASON_SESSION.id>0", timeout=10000)
        settle(page)
        want = {"same": True, "value": "묶이는 이유", "focused": True, "ended": None}
        self.assertEqual(page.evaluate(FIELD_NOW), want)
        ime_commit(cdp, "유")  # the input method commits the syllable
        self.assertEqual(page.evaluate(FIELD_NOW), {**want, "ended": "유"})
        page.keyboard.press("Enter")
        (pid,) = self.pins()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid, timeout=10000)
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "묶이는 이유")

    def test_a_composition_cut_off_by_a_switch_leaves_the_focus_rule_to_the_next_note(self):
        """채택's reason open and a composition begun in it, then another document opened (switchDoc): the field is taken
        out of the document with no compositionend. That composition is over: a note picked there and closed with Esc
        puts the focus on its page (focusPlace), not on <body>."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.evaluate(
            "()=>{const f=document.querySelector('#doc .pv-pop .pv-reason'); f.focus();"
            "f.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true,data:''}));}"
        )
        page.evaluate("switchDoc('ms')")
        until(
            page,
            "DOC==='ms'&&!!META&&META.doc==='ms'&&!!document.querySelector('#p1')&&!document.querySelector('.pv-reason')",
        )
        settle(page)
        self.open_composer(page)
        page.focus("#note")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "p1")

    def test_a_rebuild_mid_syllable_waits_for_it_and_keeps_the_text_and_the_focus(self):
        """채택's reason open, '마지막 이' typed and '유' left composing when a new build with a page more arrives: the pages
        are not built again while the syllable composes - the field is the same, still composing. Committed, the pages are
        built again and the new field holds '마지막 이유' with the focus and the caret at its end, so ' 추가 2' typed on is
        text - no 보류 verdict - and Enter saves the whole of it. Built at once, the composition ended with the old field
        and the commit came on top of the text carried over ('마지막 이유유'); before that the new field was left empty,
        and the focus fell to nothing, where the text typed on went nowhere and 2 saved 보류."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        open_reason(page, 1)
        cdp = page.context.new_cdp_session(page)
        page.keyboard.type("마지막 이")
        page.evaluate(MARK_FIELD)
        ime_compose(cdp, "ㅇ", "유")
        n = page.evaluate("META.pages.length")
        page.evaluate(
            "()=>{refreshDoc({...META,pages:META.pages.concat(META.pages.slice(-1))});}"
        )  # not awaited: it waits
        settle(page)
        self.assertEqual((page.evaluate("META.pages.length"), page.evaluate(FIELD_NOW)["same"]), (n, True))
        ime_commit(cdp, "유")
        page.wait_for_function("n=>META.pages.length===n+1&&!!document.querySelector('#p'+(n+1))", arg=n)
        settle(page)
        got = page.evaluate(FIELD_NOW)
        self.assertEqual((got["same"], got["value"], got["focused"]), (False, "마지막 이유", True))
        caret = "()=>{const f=document.activeElement; return [f.selectionStart,f.selectionEnd];}"
        self.assertEqual(page.evaluate(caret), [6, 6])
        page.keyboard.type(" 추가 2")
        page.keyboard.press("Enter")
        (pid,) = self.pins()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid, timeout=10000)
        settle(page)
        self.assertEqual([(p["verdict"], p["note"]) for p in self.pins().values()], [("채택", "마지막 이유 추가 2")])

    def test_a_newer_build_while_a_rebuild_waits_for_the_syllable_is_never_rolled_back(self):
        """Build A on screen, '유' left composing: build B with a page more waits for the syllable; build C, with A's page
        count, comes next and is applied at once. When the syllable is committed B is dropped - C stays on screen, with
        A's pages and the field the same. B, applied after its wait, put the older build back over C for good: the build
        polling had already counted C's (#352 review)."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        open_reason(page, 1)
        cdp = page.context.new_cdp_session(page)
        page.keyboard.type("마지막 이")
        page.evaluate(MARK_FIELD)
        ime_compose(cdp, "ㅇ", "유")
        n = page.evaluate("META.pages.length")
        page.evaluate(
            "()=>{window.M0=META; window.RB=refreshDoc({...M0,pages:M0.pages.concat(M0.pages.slice(-1)),mark:'B'});}"
        )
        settle(page)
        page.evaluate("()=>refreshDoc({...M0,mark:'C'})")
        settle(page)
        self.assertEqual(page.evaluate("[META.mark,META.pages.length]"), ["C", n])
        ime_commit(cdp, "유")
        page.evaluate("()=>window.RB")  # B's refresh is over
        settle(page)
        self.assertEqual(
            page.evaluate("[META.mark,META.pages.length,document.querySelectorAll('#doc .pg').length]"), ["C", n, n]
        )
        got = page.evaluate(FIELD_NOW)
        self.assertEqual((got["same"], got["value"], got["focused"]), (True, "마지막 이유", True))

    def test_a_failed_save_mid_syllable_leaves_it_once_in_the_pages_draft(self):
        """2 (its save held), Enter, '실패한 이' typed and '유' left composing; the save is lost on the network. The popover
        closes as any failed save's does, its text with the syllable as the page's draft; the input method's commit
        that follows and the digits typed on land nowhere (no verdict). Saved again by its word, Enter opens the reason
        with '실패한 이유' once, and Enter saves it."""
        page = self.on("fig")
        cdp = page.context.new_cdp_session(page)
        self.held = []
        page.keyboard.press("2")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("실패한 이")
        ime_compose(cdp, "ㅇ", "유")
        for route in self.take_held(page):
            route.abort()
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('판정 저장 실패'))", timeout=10000)
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "실패한 이유"})
        ime_commit(cdp, "유")
        page.keyboard.type("123")
        settle(page)
        self.assertEqual((page.evaluate(DRAFTS), self.pins()), ({"fig:p1": "실패한 이유"}, {}))
        pid = self.press_page(page, 1, "보류")
        self.assertEqual(open_reason(page, 1).input_value(), "실패한 이유")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid, timeout=10000)
        settle(page)
        self.assertEqual([(p["verdict"], p["note"]) for p in self.pins().values()], [("보류", "실패한 이유")])

    def open_composing(self, page, word="채택", before=None, steps=GEUL):
        """word saved on page 1 and its reason open, '한' typed and '글' left composing - or the last of steps, one
        preedit after another; (the CDP session, the pin). before(cdp), if given, runs in the field just before the
        composition begins."""
        pid = self.press_page(page, 1, word)
        open_reason(page, 1)
        cdp = page.context.new_cdp_session(page)
        page.keyboard.type("한")
        if before:
            before(cdp)
        ime_compose(cdp, *steps)
        return cdp, pid

    def enter_saves(self, page, cdp, pid, at=None, text="한글"):
        """An Enter (stamped at, CDP's event time, if given) writes the reason text on pid and closes the popover."""
        if at is None:
            page.keyboard.press("Enter")
        else:
            ime_key_press(cdp, "Enter", at)
            ime_key_up(cdp, "Enter", at)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid, timeout=10000)
        settle(page)
        self.assertEqual((self.pins()[pid]["note"], page.evaluate(POP, 1)), (text, None))

    def test_the_enter_that_ends_a_composition_only_ends_it(self):
        """ibus-hangul on Linux commits the last syllable and then hands the Enter on unmarked (compositionend, keydown
        Enter with isComposing false, keyup - docs/handbook/viewer.md §조합을 끝내는 키): that Enter is the composition's.
        The popover stays with '한글' and the focus, no new line in it and nothing written; the next Enter writes '한글'.
        Held down, the key stays the composition's through its autorepeats until it comes up - also where the key
        marked composing is the one that repeats and none is handed on. Taken as the viewer's, the first Enter wrote the
        reason and closed the popover - held, its first repeat did; let through to the browser, it put a new line after
        the syllable."""
        for case, word in (("pressed", "채택"), ("held", "보류"), ("marked, held", "채택")):
            with self.subTest(case=case):
                page = self.on("fig")  # each case on a page of its own: one that fails leaves nothing open for the next
                cdp, pid = self.open_composing(page, word)
                if case == "marked, held":
                    at = time.time()
                    ime_key_down(cdp, "Enter", at)
                    ime_commit(cdp, "글")
                    for i in range(3):
                        ime_key_press(cdp, "Enter", at + 0.66 + i * 0.04, repeat=True)
                    ime_key_up(cdp, "Enter", at + 0.8)
                else:
                    ime_end_with(cdp, "Enter", "글", repeats=3 if case == "held" else 0)
                settle(page)
                self.assertEqual(
                    page.evaluate(REASON, 1), {"focused": True, "value": "한글", "placeholder": "이유 (선택)"}
                )
                self.assertFalse(self.pins()[pid].get("note"))
                self.enter_saves(page, cdp, pid)

    def test_the_esc_that_ends_a_composition_keeps_the_popover(self):
        """The same with Esc: the popover stays with '한글' and the focus (nothing armed: the first Esc of a field with
        text asks before it drops it); the next Esc is the field's first."""
        page = self.on("fig")
        cdp, _ = self.open_composing(page)
        ime_end_with(cdp, "Escape", "글")
        settle(page)
        self.assertEqual(page.evaluate(REASON, 1), {"focused": True, "value": "한글", "placeholder": "이유 (선택)"})
        self.assertEqual(page.evaluate("REASON_SESSION&&REASON_SESSION.escArm"), "")
        page.keyboard.press("Escape")
        settle(page)
        self.assertNotEqual(page.evaluate("REASON_SESSION&&REASON_SESSION.escArm"), "")

    def test_an_enter_after_the_composition_ended_is_a_press_of_its_own(self):
        """Enter writes the reason at once, as it always did, when it is not the key that ended the composition - even
        stamped as fast as that key (at the commit): the key that committed the syllable came up before it; no key ended
        the composition (a click, the focus, text put in at once - as Playwright's Firefox types Hangul); a key the input
        method took before the composition began, whose keyup never came, is no key of it, nor is one taken in another
        field the focus then left; or, unstamped, it comes well after the composition ended."""
        cases = (
            ("released", "채택"),
            ("no key", "보류"),
            ("key never up", "채택"),
            ("other field", "보류"),
            ("later", "채택"),
        )
        for case, word in cases:
            with self.subTest(case=case):
                page = self.on("fig")
                if case == "other field":
                    page.evaluate(
                        "()=>{const i=document.createElement('input'); i.id='ime-other'; document.body.append(i); i.focus();}"
                    )
                    ime_key_down(page.context.new_cdp_session(page))
                before = ime_key_down if case == "key never up" else None
                cdp, pid = self.open_composing(page, word, before)
                at = time.time()
                if case in ("released", "later"):
                    ime_key_down(cdp, "Enter", at)
                ime_commit(cdp, "글")
                if case == "released":
                    ime_key_up(cdp, "Enter", at)
                elif case == "later":
                    page.wait_for_timeout(400)  # past the window (app/state.ts IME_TAIL_MS)
                self.enter_saves(page, cdp, pid, None if case == "later" else at)

    def test_the_focus_or_the_page_going_away_ends_the_composition_key(self):
        """A key ended the composition and its keyup has not come when the field loses the focus and gets it back, the
        window loses the focus, the page is hidden or left (pagehide - bfcache keeps it): an Enter after that is a press
        of its own and writes the reason, even stamped at that key's time. The input method hands its key on at once, and
        a key that comes up while the page has no focus never reaches the page; kept, the Enter was swallowed."""
        away = {
            "field blur": "()=>{const f=document.activeElement; f.blur(); f.focus();}",
            "window blur": "()=>{window.dispatchEvent(new FocusEvent('blur')); window.dispatchEvent(new FocusEvent('focus'));}",
            "hidden": "()=>{for(const h of [true,false]){Object.defineProperty(document,'hidden',{configurable:true,get:()=>h});"
            " document.dispatchEvent(new Event('visibilitychange'));} delete document.hidden;}",
            "pagehide": "()=>{window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));"
            " window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));}",
        }
        for (case, js), word in zip(away.items(), ("채택", "보류", "채택", "보류"), strict=True):
            with self.subTest(case=case):
                page = self.on("fig")
                cdp, pid = self.open_composing(page, word)
                at = time.time()
                ime_key_down(cdp, "Enter", at)
                ime_commit(cdp, "글")
                page.evaluate(js)
                self.enter_saves(page, cdp, pid, at)

    def test_a_key_the_browser_does_not_name_ends_with_any_keyup(self):
        """Android's on-screen keyboards name no key: the key the input method takes is keydown 'Unidentified' or 'Process'
        with keyCode 229 and no code, and so is its keyup. The Enter that ended the composition, no code either, is the
        composition's and so are its repeats; the unnamed keyup that comes next ends it, so a Shift+Enter held after that
        is a new line, and so is each of its repeats. A keyup that names no key may be any key's: it ends one the browser
        did name too (ibus's Process with its code). Known by its name as by a physical key, the Enter waited for a keyup
        named Enter: the Shift+Enter put in its new line and its repeats were swallowed."""
        for name, code, word in (("Unidentified", "", "채택"), ("Process", "", "보류"), ("Unidentified", None, "채택")):
            with self.subTest(name=name, named_down=code is None):
                page = self.on("fig")
                cdp, pid = self.open_composing(page, word)
                at = time.time()
                ime_key_down(cdp, "Enter", at, name="Process" if code is None else name, code=code)
                ime_commit(cdp, "글")
                ime_key_press(cdp, "Enter", at, code="")
                for i in range(2):
                    ime_key_press(cdp, "Enter", at + IME_REPEAT_DELAY + i * IME_REPEAT_EVERY, repeat=True, code="")
                ime_key_up(cdp, "Enter", at + 0.8, name=name, code="")
                settle(page)
                self.assertEqual(page.evaluate(REASON, 1)["value"], "한글")
                t = time.time()
                ime_key_press(cdp, "Enter", t, code="", shift=True)
                for i in range(3):
                    ime_key_press(
                        cdp, "Enter", t + IME_REPEAT_DELAY + i * IME_REPEAT_EVERY, repeat=True, code="", shift=True
                    )
                ime_key_up(cdp, "Enter", t + 0.8, code="")
                settle(page)
                self.assertEqual(
                    page.evaluate(REASON, 1), {"focused": True, "value": "한글\n\n\n\n", "placeholder": "이유 (선택)"}
                )
                self.assertFalse(self.pins()[pid].get("note"))

    def test_a_code_the_browser_cannot_tell_is_no_key_of_its_own(self):
        """A browser that cannot tell a key's physical key gives the code 'Unidentified' (the UI Events value), the same
        for every such key: it names none. The Esc that ended a composition there, held: it and its repeat are the
        composition's (canceled, the field as it was); a Shift+Enter pressed while it is still down is not, nor is any of
        its repeats. Known by that shared code, the Shift+Enter's repeats were taken for the Esc's and canceled. Chromium
        makes a code it does not know '' (ime_key_down), so these are the page's own events, in one task: what the viewer
        does with a key shows as whether it canceled it."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("한글")
        self.assertEqual(page.evaluate(UNIDENTIFIED_KEYS), [False, False, True, True, True, True])
        self.assertEqual(page.evaluate(REASON, 1), {"focused": True, "value": "한글", "placeholder": "이유 (선택)"})

    def test_the_text_the_input_method_commits_leaves_its_key_alone(self):
        """ibus-hangul ends the composition with nothing in it and then puts the syllable in as text of its own, before it
        hands the Enter on (ime_commit_ended, Chromium's own events). No text ends the key that ended the composition, so
        the Enter is still the composition's - the popover stays with the text and the focus, nothing written; the next
        Enter writes it: also where the page's handler of the end takes 180 ms (SLOW_END), the input that much later as
        Chromium stamps it when it dispatches it; where the method commits other text than it showed ('극' for '글'); and
        where it commits in parts ('문', then '자' for '문자'). Taken as other text, the commit let the key go and the
        Enter wrote the reason and closed the popover: known by coming within app/state.ts IME_TAIL_MS of the end, behind the
        slow handler; known as the text the composition showed, when it differed or came in parts."""
        cases = (
            ("as shown", "채택", 0, GEUL, ("글",)),
            ("as shown, slow end", "보류", 180, GEUL, ("글",)),
            ("other text", "채택", 0, GEUL, ("극",)),
            ("in parts", "보류", 0, MUNJA, ("문", "자")),
        )
        for case, word, slow, steps, parts in cases:
            with self.subTest(case=case):
                page = self.on("fig")
                cdp, pid = self.open_composing(page, word, steps=steps)
                page.evaluate(SLOW_END, slow)
                at = time.time()
                ime_key_down(cdp, "Enter", at)
                ime_commit_ended(cdp, *parts)
                ime_key_press(cdp, "Enter", at)
                ime_key_up(cdp, "Enter", at)
                settle(page)
                self.assertGreaterEqual(page.evaluate("COMMIT_GAP"), slow)
                text = "한" + "".join(parts)
                self.assertEqual(
                    page.evaluate(REASON, 1), {"focused": True, "value": text, "placeholder": "이유 (선택)"}
                )
                self.assertFalse(self.pins()[pid].get("note"))
                self.enter_saves(page, cdp, pid, text=text)

    def test_a_rebuild_waits_for_the_key_that_ended_the_syllable_to_come_up(self):
        """'한' typed and '글' left composing when a new build with a page more arrives: it waits for the syllable (above).
        The Enter goes down, the input method commits '글' and hands the Enter on: the pages are not built again while
        that key is down - also past the waits' looks (verdict/flow-reason.ts COMPOSED_POLL_MS) and held -, and the Enter
        and its repeats are the composition's. Up - or forgotten, the window losing the focus before the Enter is handed
        on - the pages are built again at once, before the waits' next look: the new field holds '한글' with the focus,
        nothing written, and the next Enter writes it. The page's clock stands still from the build on (clock_still), so
        the waits' looks and the key's hold come only as the test runs it. Built at the commit, the Enter handed on came
        to the new field as the viewer's: it wrote '한글' and closed the popover."""
        away = "()=>{window.dispatchEvent(new FocusEvent('blur')); window.dispatchEvent(new FocusEvent('focus'));}"
        for case, word in (("pressed", "채택"), ("held", "보류"), ("window blur", "채택")):
            with self.subTest(case=case):
                page = self.on("fig", clock=clock_now())
                cdp, pid = self.open_composing(page, word)
                page.evaluate(MARK_FIELD)
                n = page.evaluate("META.pages.length")
                clock_still(page)
                page.evaluate(GROW)  # it waits
                ime_end_held(page, cdp, "Enter", "글", hand_on=case != "window blur")
                page.clock.run_for(400)  # two of the waits' looks
                self.assertEqual(page.evaluate(REBUILT, n), [False, True])
                if case == "window blur":
                    page.evaluate(away)
                else:
                    if case == "held":  # three repeats: 660, 700 and 740 ms after the press
                        ime_key_repeats(page, cdp, "Enter", 0.76, since=IME_END_AFTER + 0.4)
                        self.assertEqual(page.evaluate(REBUILT, n), [False, True])
                    ime_key_up(cdp, "Enter")
                page.clock.run_for(1)  # the look the key letting go starts, and not the waits' next one
                self.assertEqual(page.evaluate("META.pages.length"), n + 1)
                page.clock.resume()
                settle(page)
                got = page.evaluate(FIELD_NOW)
                self.assertEqual((got["same"], got["value"], got["focused"]), (False, "한글", True))
                self.assertFalse(self.pins()[pid].get("note"))
                self.enter_saves(page, cdp, pid)

    def held_over(self, page, word, name="Process", code=None, *, steps=GEUL, parts=("글",), commit=ime_commit_ended):
        """'한' typed in word's reason on page 1 and '글' left composing when a new build with a page more arrives (it
        waits, above); then the Enter goes down, the input method commits '글' and hands the Enter on (ibus-hangul's
        order), and its keyup has not come. The page - opened with a clock (on(..., clock=clock_now())) - has its clock
        standing still from the build on (clock_still): the waits' looks and the key's hold come only as the test runs
        it. name and code: what the browser says of the key the input method takes (ime_key_down); code '' also for the
        one handed on. steps: what composes (open_composing); parts and commit: what the input method commits, and how
        (ime_end_held). The CDP session, the pin and the page count before the build."""
        cdp, pid = self.open_composing(page, word, steps=steps)
        page.evaluate(MARK_FIELD)
        n = page.evaluate("META.pages.length")
        clock_still(page)
        page.evaluate(GROW)
        ime_end_held(page, cdp, "Enter", *parts, name=name, code=code, commit=commit)
        return cdp, pid, n

    def rebuilt_with(self, page, pid, text):
        """The pages are built again: the new reason field holds text with the focus, and nothing is written."""
        got = page.evaluate(FIELD_NOW)
        self.assertEqual((got["same"], got["value"], got["focused"]), (False, text, True))
        self.assertFalse(self.pins()[pid].get("note"))

    def test_a_release_that_never_comes_lets_the_field_go(self):
        """The Enter that ended the syllable handed on (held_over) and its keyup never comes while the field keeps the
        focus - an input method may keep the release. The waiting rebuild goes on once app/state.ts IME_HOLD_MS has passed with
        no event of that key, and not before: on the page's clock, 1 ms short of it the pages still wait, through the
        waits' looks, and at it they are built again at once - before the waits' next look. The new field holds '한글' with
        the focus, nothing written, and the next Enter is a press of its own and writes it. The same where the browser
        names no key (Android's 'Unidentified', no code). Held until that key's release, the rebuild waited for good; let
        go at the bound with nothing looking again then, it waited for the waits' next look."""
        for name, code, word in (("Process", None, "채택"), ("Unidentified", "", "보류")):
            with self.subTest(name=name):
                page = self.on("fig", clock=clock_now())
                cdp, pid, n = self.held_over(page, word, name, code)
                hold = page.evaluate("IME_HOLD_MS")
                page.clock.run_for(hold - 1)
                self.assertEqual(page.evaluate(REBUILT, n), [False, True])
                page.clock.run_for(2)  # the bound, and the look it starts (a 0 ms timer set in a timer: 1 ms on)
                self.assertEqual(page.evaluate("META.pages.length"), n + 1)
                page.clock.resume()
                settle(page)
                self.rebuilt_with(page, pid, "한글")
                self.enter_saves(page, cdp, pid)

    def test_a_held_key_keeps_the_field_through_its_repeats(self):
        """The Enter that ended the syllable held down as a keyboard repeats it - the first repeat 660 ms after the
        press, then one every 40 ms, the page's clock run on to each (ime_key_repeats) - for 800 ms longer than
        IME_HOLD_MS: the rebuild still waits, and every repeat is the composition's. Up, the pages are built again at
        once. Bound by the time since the composition ended, not since that key's last keydown, the pages were built
        again under the held key, 2.5 s after the end - between two repeats, as the end comes 3 ms after the press."""
        page = self.on("fig", clock=clock_now())
        cdp, pid, n = self.held_over(page, "채택")
        ime_key_repeats(page, cdp, "Enter", page.evaluate("IME_HOLD_MS") / 1000 + 0.8)
        self.assertEqual(page.evaluate(REBUILT, n), [False, True])
        self.assertEqual(page.evaluate(FIELD_NOW)["value"], "한글")
        ime_key_up(cdp, "Enter")
        page.clock.run_for(1)  # at once: the look the release starts, not the waits' next one
        self.assertEqual(page.evaluate("META.pages.length"), n + 1)
        page.clock.resume()
        settle(page)
        self.rebuilt_with(page, pid, "한글")
        self.enter_saves(page, cdp, pid)

    def test_another_key_lets_the_field_go(self):
        """The Enter that ended the syllable handed on and not up, the page's clock run 200 ms on, past a wait's look
        (held_over), when another key goes down (Shift: a held key repeats no more once another goes down): the rebuild
        goes on at once, the new field holding '한글' with the focus, nothing written; the next Enter writes it. Let go
        only by that key's release or the bound, the rebuild waited."""
        shift = {"key": "Shift", "code": "ShiftLeft", "windowsVirtualKeyCode": 16}
        page = self.on("fig", clock=clock_now())
        cdp, pid, n = self.held_over(page, "채택")
        page.clock.run_for(200)
        self.assertEqual(page.evaluate(REBUILT, n), [False, True])
        cdp.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", **shift, "modifiers": 8})
        cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **shift})
        page.clock.run_for(1)  # at once: not at the bound, nor at the waits' next look
        self.assertEqual(page.evaluate("META.pages.length"), n + 1)
        page.clock.resume()
        settle(page)
        self.rebuilt_with(page, pid, "한글")
        self.enter_saves(page, cdp, pid)

    def test_text_put_in_neither_ends_the_key_nor_lets_the_field_go(self):
        """No text tells the input method's commit from other text, so none ends the key that ended the syllable or its
        hold (docs/handbook/viewer.md §조합을 끝내는 키). The Enter goes down while a new build waits (held_over), and the
        input method commits other text than it showed ('극' for '글'), or in parts ('문', then '자' for '문자'), or before
        the end (ime_commit: Chromium's own order, the last composing input and then an end with the syllable), and hands
        the Enter on. That Enter is the composition's, and the field stays, through 200 ms on the page's clock - past a
        wait's look - and text then put in with no key (the syllable once more, other text: a paste from a menu). Up, the
        pages are built again at once; never up, IME_HOLD_MS after the Enter handed on, the text put in counting for
        nothing, and not 1 ms before. The new field holds the text with the focus, nothing written; the next Enter writes
        it. Ended by text other than the composition showed, put in first, the Enter handed on wrote the reason and
        closed the popover - also when it came in parts; let go by text, the pages were built again at once."""
        cases = (
            ("other text", "채택", GEUL, ("극",), ime_commit_ended, "", "up"),
            ("in parts", "보류", MUNJA, ("문", "자"), ime_commit_ended, "", "up"),
            ("before the end, then once more", "채택", GEUL, ("글",), ime_commit, "글", "up"),
            ("text later, never up", "보류", GEUL, ("글",), ime_commit_ended, "다", "never"),
        )
        for case, word, steps, parts, commit, later, up in cases:
            with self.subTest(case=case):
                page = self.on("fig", clock=clock_now())
                cdp, pid, n = self.held_over(page, word, steps=steps, parts=parts, commit=commit)
                page.clock.run_for(200)
                self.assertEqual(page.evaluate(REBUILT, n), [False, True])
                if later:
                    ime_commit(cdp, later)
                page.clock.run_for(1)
                self.assertEqual(page.evaluate(REBUILT, n), [False, True])
                text = "한" + "".join(parts) + later
                self.assertEqual(page.evaluate(FIELD_NOW)["value"], text)
                if up == "up":
                    ime_key_up(cdp, "Enter")
                    page.clock.run_for(1)  # at once: the look the release starts, not the waits' next one
                else:
                    page.clock.run_for(page.evaluate("IME_HOLD_MS") - 202)  # 1 ms short of the bound
                    self.assertEqual(page.evaluate(REBUILT, n), [False, True])
                    page.clock.run_for(2)  # the bound, and the look it starts (a 0 ms timer set in a timer: 1 ms on)
                self.assertEqual(page.evaluate("META.pages.length"), n + 1)
                page.clock.resume()
                settle(page)
                self.rebuilt_with(page, pid, text)
                self.enter_saves(page, cdp, pid, text=text)

    def test_a_repeat_after_the_hold_is_still_the_composition_s(self):
        """The Enter that ended the syllable held down on a keyboard whose first repeat comes later than IME_HOLD_MS, marked
        as a repeat (as CDP's autoRepeat marks it; Chromium on Linux marks none more than 2 s after the last keydown -
        docs/handbook/viewer.md §조합을 끝내는 키): the hold lets the field go at the bound (on the page's clock), and the
        pages are built again under the key, the focus in the new field. The repeats that come then, in that field, are
        still the composition's: nothing written, no new line, the popover open with '한글'; the next Enter writes it.
        Forgotten with the old field (Chromium blurs a focused field as it takes it out) or kept to it, the first late
        repeat wrote the reason and closed the popover."""
        page = self.on("fig", clock=clock_now())
        cdp, pid, n = self.held_over(page, "보류")
        page.clock.run_for(page.evaluate("IME_HOLD_MS") + 1)
        self.assertEqual(page.evaluate("META.pages.length"), n + 1)
        page.clock.resume()
        settle(page)
        self.rebuilt_with(page, pid, "한글")
        for _ in range(5):
            ime_key_press(cdp, "Enter", repeat=True)
        ime_key_up(cdp, "Enter")
        settle(page)
        self.assertEqual(page.evaluate(REASON, 1), {"focused": True, "value": "한글", "placeholder": "이유 (선택)"})
        self.assertFalse(self.pins()[pid].get("note"))
        self.enter_saves(page, cdp, pid)


class ReasonDrafts(VerdictBase):
    """An unsaved reason is never lost without a word (0.4.34 P1-2): drafts are kept per pin in this tab (sessionStorage);
    leaving the page with one asks first (beforeunload); with text Esc takes two presses, the first saying what the second
    does; [되돌리기] of a cancel or of the save chip brings the draft back with the pin; and a write that fails - refused, too
    long - keeps it."""

    def setUp(self):
        super().setUp()
        self.edits: list = []  # every POST /api/pins/N/edit body the viewer sent
        self.refuse_edit = 0  # how many to answer 400

    def route(self, route):
        rq = route.request
        path = urlparse(rq.url).path
        if rq.method == "POST" and path.startswith("/api/pins/") and path.endswith("/edit"):
            self.edits.append(json.loads(rq.post_data or "{}"))
            if self.refuse_edit:
                self.refuse_edit -= 1
                return route.fulfill(
                    status=400, headers={"content-type": "application/json"}, body='{"error": "안 됩니다"}'
                )
        return super().route(route)

    def keyed(self, page, text):
        """1 on page 1 (채택), Enter to open its reason popover, and text typed into its field; the pin's id."""
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length>=1")
        settle(page)
        (pid,) = self.pins()
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.type(text)
        settle(page)
        return pid

    def back_to_fig(self, page):
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
        settle(page)

    def test_esc_with_text_takes_two_presses(self):
        """'두 번 눌러야' typed, Esc: the field keeps the text and lets the focus go, saying the next Esc drops it; the draft
        is kept. Esc again: the field goes, the draft with it, and the pin has no note."""
        page = self.on("fig")
        pid = self.keyed(page, "두 번 눌러야")
        page.keyboard.press("Escape")
        settle(page)
        got = page.evaluate(POP, 1)
        self.assertEqual((got["value"], got["focused"]), ("두 번 눌러야", False))
        self.assertIn("Esc 한 번 더", got["hint"])
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "두 번 눌러야"})
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(DRAFTS), {})
        self.assertEqual(self.pins()[pid]["note"], "")

    def test_on_touch_close_takes_two_presses_with_text(self):
        """390x844: [이유 추가] tapped and '닫기 전' typed; [닫기] keeps the popover and says the next press drops it; the
        second drops it, and its draft."""
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("setSide(false)")
        settle(page)
        pid = self.press_page(page, 1, "채택")
        page.tap('#doc .pv[data-page="1"] button.pv-add')
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.type("닫기 전")
        page.tap('#doc .pv[data-page="1"] [data-act="pv-reason-close"]')
        settle(page)
        got = page.evaluate(POP, 1)
        self.assertEqual((got["value"], got["hint"]), ("닫기 전", "[닫기]를 한 번 더 누르면 이 이유를 버립니다"))
        page.tap('#doc .pv[data-page="1"] [data-act="pv-reason-close"]')
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(DRAFTS), {})
        self.assertEqual(self.pins()[pid]["note"], "")

    def test_a_reload_asks_first_and_brings_the_draft_back(self):
        """A draft typed, then a reload: the browser asks first (beforeunload); after it no popover opens by itself (one
        restored far from the reading page opened out of sight) - the line marks the draft '초안 있음' and the status line
        says so with [보기], which puts the focus on that mark; Enter there opens the popover with the draft, marked
        '저장 안 됨', and Enter saves it."""
        page = self.on("fig")
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.type), d.accept()))
        pid = self.keyed(page, "새로 읽어도 남는 이유")
        page.reload()
        page.wait_for_function(booted(1), timeout=20000)
        self.back_to_fig(page)
        self.assertEqual(dialogs, ["beforeunload"])
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertTrue(
            page.evaluate("()=>LINE.some(n=>n.title==='저장 안 된 이유 초안 1건 · 줄의 [초안 있음]이 엽니다')")
        )
        page.locator("#status [data-act=notice-act]").filter(has_text="보기").click()
        page.wait_for_function("()=>document.activeElement&&document.activeElement.classList.contains('pv-draft')")
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        got = page.evaluate(POP, 1)
        self.assertEqual((got["value"], got["state"], got["focused"]), ("새로 읽어도 남는 이유", "저장 안 됨", True))
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "새로 읽어도 남는 이유")
        self.assertEqual(page.evaluate(DRAFTS), {})

    def test_a_cancels_undo_brings_the_draft_back(self):
        """A draft typed, [판정 취소]: the popover goes with the verdict. The status line's [되돌리기]: the verdict and its
        popover with the draft are back."""
        page = self.on("fig")
        pid = self.keyed(page, "취소해도 돌아올 이유")
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        page.locator("#status [data-act=notice-act]").filter(has_text="되돌리기").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertEqual(page.evaluate(POP, 1)["value"], "취소해도 돌아올 이유")

    def test_the_save_chips_undo_offers_the_verdict_and_draft_back(self):
        """A draft typed, the save chip's [되돌리기]: the verdict is withdrawn and the status line offers [되돌리기], which
        brings the verdict and its draft back."""
        page = self.on("fig")
        pid = self.keyed(page, "칩으로 거둔 이유")
        page.locator('#doc .pv[data-page="1"]>.nt-chip [data-act="notice-act"]').click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        page.locator("#status [data-act=notice-act]").filter(has_text="되돌리기").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertEqual(page.evaluate(POP, 1)["value"], "칩으로 거둔 이유")

    def test_a_refused_write_on_moving_on_keeps_the_draft(self):
        """A draft typed and the manuscript opened, its write refused (400): the status line says so; back on the figure
        the line marks the draft '저장 안 됨', and pressing it opens the popover with the text."""
        page = self.on("fig")
        pid = self.keyed(page, "거절돼도 남는 이유")
        self.refuse_edit = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
        settle(page)
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))"))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "거절돼도 남는 이유"})
        self.back_to_fig(page)
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-open"]').click()
        settle(page)
        got = page.evaluate(POP, 1)
        self.assertEqual((got["value"], got["focused"], got["state"]), ("거절돼도 남는 이유", True, "저장 안 됨"))
        self.assertEqual(self.pins()[pid]["note"], "")

    def test_a_kept_draft_moves_to_a_new_verdict_on_its_line(self):
        """A draft kept after a refused write (the popover closed) and 보류 pressed on its line: the draft goes with the new
        verdict - the line marks it there - and nothing is written to 채택."""
        page = self.on("fig")
        one = self.keyed(page, "따라갈 이유")
        self.refuse_edit = 1
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
        settle(page)
        self.back_to_fig(page)
        two = self.press_page(page, 1, "보류")
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % two: "따라갈 이유"})
        self.assertEqual(page.locator('#doc .pv[data-page="1"] button.pv-draft').inner_text(), "초안 있음")
        self.assertEqual(self.pins()[one]["note"], "")

    def test_a_too_long_reason_says_so_and_keeps_it(self):
        """Bob writes a note on the verdict meanwhile, so the reason can only be added (note_append, 2,000 characters at
        most); a 2,100-character draft and the manuscript opened: nothing is sent, the status line says it is too long
        (result first: '이유 저장 실패 · 덧붙일 이유는 2,000자까지입니다(지금 2,100자) — <대상>'), and the draft is kept."""
        page = self.on("fig")
        pid = self.keyed(page, "")
        page.keyboard.insert_text("가" * 2100)
        settle(page)
        rev = self.pins()[pid]["rev"]
        code, _ = self.call("POST", "/api/pins/%d/edit" % pid, {"note": "밥의 메모", "base_rev": rev}, BOB)
        self.assertEqual(code, 200)
        self.reload(page)
        page.evaluate("k=>switchDoc(k)", "ms")
        page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
        settle(page)
        self.assertEqual(self.edits, [])
        self.assertTrue(
            page.evaluate(
                "()=>LINE.some(n=>n.title==='이유 저장 실패 · 덧붙일 이유는 2,000자까지입니다(지금 2,100자)')"
            )
        )
        self.assertEqual(len(page.evaluate(DRAFTS)["fig:%d" % pid]), 2100)
        self.assertEqual(self.pins()[pid]["note"], "밥의 메모")

    def test_a_folded_reason_is_in_the_popover_opened_while_the_list_is_read_after_a_save(self):
        """'먼저 쓴 이유' folded away on 채택, then 2 and Enter: 보류 is saved, and Enter comes while the list is still read
        again. The popover holds the reason, which moved to 보류 with the save, and what is typed goes on from it. It
        opened empty, and the first letter typed took the place of the kept reason for good."""
        page = self.on("fig")
        self.keyed(page, "먼저 쓴 이유")
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
        settle(page)
        self.held_list = []
        page.keyboard.press("2")
        held = self.take_held_list(page)
        page.keyboard.press("Enter")
        field = page.locator('#doc .pv[data-page="1"] .pv-reason')
        field.wait_for()
        page.keyboard.type(" 더")
        for route in held:
            self.forward(route)
        settle(page)
        two = max(self.pins())
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % two: "먼저 쓴 이유 더"})
        self.assertEqual(field.input_value(), "먼저 쓴 이유 더")
        page.keyboard.press("Enter")
        until(page, "REASON_SESSION===null&&!REASON_WRITES.size")
        self.assertEqual(self.pins()[two]["note"], "먼저 쓴 이유 더")

    def test_a_verdict_restored_from_the_trash_is_no_longer_one_taken_back(self):
        """A verdict taken back with [판정 취소] and brought back with the Trash's [되살리기] is a verdict like any other
        again: a refused reason is said on the status line, and what was typed when Bob deletes it becomes the page's
        draft. The take-back was remembered for good, so both went without a word."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        page.click('#doc .pv[data-page="1"] button.pv-cancel')
        until(page, "OPEN_ALL.length===0")
        settle(page)
        page.click("#trash-link")
        page.click('#trash .arc-row[data-id="%d"] [data-act="restore"]' % pid)
        until(page, "OPEN_ALL.length===1")
        page.click('[data-act="trash-close"]')
        settle(page)
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-open"]')
        page.keyboard.type("12월 값이 튐")
        self.refuse_edit = 1
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-save"]')
        settle(page)
        self.assertEqual(self.refuse_edit, 0)
        self.assertTrue(page.evaluate("LINE.some(n=>n.title.startsWith('이유 저장 실패'))"))
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {}, BOB)[0], 200)
        self.reload(page)
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "12월 값이 튐"})

    def test_ones_own_take_back_with_no_answer_is_not_said_to_be_elsewhere(self):
        """The network drops as [판정 취소] reaches the server: its answer is lost and the list cannot be read either, so the
        verdict stands on the line again. The next list no longer has it. The person took it back, not someone else: no
        line says so, and the reason typed for it still waits for the verdict to be restored."""
        page = self.on("fig")
        page.evaluate("clearInterval(LIGHT_TIMER)")
        pid = self.keyed(page, "12월 값이 튐")
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')

        def lose(route):
            """The server takes the deletion; its answer never arrives."""
            self.forward(_Swallowed(route))
            route.abort()

        page.route("**/api/pins/%d/drop" % pid, lose, times=1)
        page.route("**/api/pins?all=1", lambda route: route.abort(), times=1)
        page.click('#doc .pv[data-page="1"] button.pv-cancel')
        until(page, "OPEN_ALL.length===1&&document.querySelectorAll('[role=alert]').length>0")
        settle(page)
        self.assertEqual(self.call("GET", "/api/pins")[1], [])
        self.reload(page)
        until(page, "OPEN_ALL.length===0")
        self.assertFalse(page.evaluate(TAKEN_BACK))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "12월 값이 튐"})

    def test_a_take_back_that_never_arrived_leaves_the_verdict_like_any_other(self):
        """[판정 취소] never reaches the server and the list cannot be read; the next list still has the verdict. When Bob
        deletes it later, that is news: the line says it was taken back elsewhere and the reason becomes the page's draft."""
        page = self.on("fig")
        page.evaluate("clearInterval(LIGHT_TIMER)")
        pid = self.keyed(page, "12월 값이 튐")
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
        page.route("**/api/pins/%d/drop" % pid, lambda route: route.abort(), times=1)
        page.route("**/api/pins?all=1", lambda route: route.abort(), times=1)
        page.click('#doc .pv[data-page="1"] button.pv-cancel')
        until(page, "OPEN_ALL.length===1&&document.querySelectorAll('[role=alert]').length>0")
        self.reload(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {}, BOB)[0], 200)
        self.reload(page)
        self.assertTrue(page.evaluate(TAKEN_BACK))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "12월 값이 튐"})

    def test_a_draft_without_its_popover_waits_on_the_page_when_the_verdict_is_taken_back_elsewhere(self):
        """A reason folded away, and one left by opening another document before the list said its verdict was gone: Bob
        deletes the verdict. As for a reason being typed, the text becomes the page's draft - the line marks it, the
        status line says so - and the next verdict saved there takes it. It stayed under the deleted verdict's number:
        no line showed it, and a reload dropped it."""

        def folded(page, pid):
            page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
            self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {}, BOB)[0], 200)
            self.reload(page)

        def left(page, pid):
            self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {}, BOB)[0], 200)
            page.evaluate("k=>switchDoc(k)", "ms")
            page.wait_for_function("DOC==='ms'&&META&&META.doc==='ms'")
            settle(page)
            self.back_to_fig(page)

        for how in (folded, left):
            with self.subTest(how=how.__name__):
                self.tearDown()
                self.setUp()
                page = self.on("fig")
                pid = self.keyed(page, "12월 값이 튐")
                how(page, pid)
                self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "12월 값이 튐"})
                self.assertEqual(
                    page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-open"]').text_content(), "초안 있음"
                )
                self.assertTrue(
                    page.evaluate(
                        "id=>LINE.some(n=>n.title.startsWith('판정 #'+id+'이 다른 곳에서 거둬졌습니다'))", pid
                    )
                )
                two = self.press_page(page, 1, "보류")
                self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % two: "12월 값이 튐"})
                page.context.close()

    def test_a_reason_folded_before_the_list_shows_its_verdict_stays_with_the_verdict(self):
        """1, and while the list is still read again after that save Enter, a reason and [접기]. The list on screen does not
        have the verdict yet, but nobody took it back: the draft stays the verdict's, nothing is said, and the line marks it
        once the list is in."""
        page = self.on("fig")
        self.held_list = []
        page.keyboard.press("1")
        page.wait_for_function("SAVED_LINES.size===1")
        (pid,) = self.pins()
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.type("12월 값이 튐")
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "12월 값이 튐"})
        for read in self.take_held_list(page):
            self.forward(read)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "12월 값이 튐"})
        self.assertEqual(page.locator(REASON_OPEN % 1).text_content(), "초안 있음")
        self.assertFalse(page.evaluate(TAKEN_BACK))

    def test_deleting_ones_own_verdict_from_its_card_keeps_its_reason_for_the_undo(self):
        """A reason folded away, or still in its open popover, and the verdict deleted with its card's [지우기]: the person did
        it, so nothing says it was taken back elsewhere, and the draft waits for the row's [되돌리기], which brings the
        verdict back with it. The page's clock stands while the row's six seconds are looked at."""
        for folded in (True, False):
            with self.subTest(folded=folded):
                self.tearDown()
                self.setUp()
                page = self.on("fig", clock=clock_now())
                pid = self.keyed(page, "12월 값이 튐")
                if folded:
                    page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
                clock_still(page)
                page.locator('.pin[data-id="%d"] [data-act="drop"]' % pid).click()
                undo = page.locator("#pins [data-act=notice-act]").filter(has_text="되돌리기")
                undo.wait_for()
                self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "12월 값이 튐"})
                self.assertFalse(page.evaluate(TAKEN_BACK))
                undo.click()
                page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=pid)
                page.clock.resume()
                settle(page)
                self.assertEqual(page.locator(REASON_OPEN % 1).text_content(), "초안 있음")
                page.context.close()

    def test_a_refused_deletion_of_ones_own_verdict_leaves_its_folded_reason_on_it(self):
        """As above, but the server answers the deletion with 500: the verdict lives on, and so does its draft on its line.
        Bob deleting it afterwards is news: the draft becomes the page's, said once."""
        page = self.on("fig")
        pid = self.keyed(page, "12월 값이 튐")
        page.click('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
        drop = "**/api/pins/%d/drop" % pid
        page.route(
            drop, lambda route: route.fulfill(status=500, content_type="application/json", body='{"error": "x"}')
        )
        page.locator('.pin[data-id="%d"] [data-act="drop"]' % pid).click()
        page.wait_for_function("()=>NOTICES.size&&[...NOTICES.values()].some(n=>n.place==='banner')")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=pid)
        settle(page)
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "12월 값이 튐"})
        self.assertEqual(page.locator(REASON_OPEN % 1).text_content(), "초안 있음")
        self.assertFalse(page.evaluate(TAKEN_BACK))
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {}, BOB)[0], 200)
        self.reload(page)
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "12월 값이 튐"})
        self.assertTrue(page.evaluate(TAKEN_BACK))


# Each word's aria-pressed on page n's line, in file order.
PRESSED = "n=>[...document.querySelectorAll('#doc .pv[data-page=\"'+n+'\"] button.vd-b')].map(b=>b.getAttribute('aria-pressed'))"
# The background of page n's word key and the colour token tok as the browser computes it.
FILL = """([n, key, tok])=>{const b=document.querySelector('#doc .pv[data-page="'+n+'"] button[data-key="'+key+'"]'), p=document.createElement('i');
  p.style.color='var('+tok+')'; document.body.appendChild(p); const c=getComputedStyle(p).color; p.remove();
  return {bg: getComputedStyle(b).backgroundColor, tok: c};}"""
WORD = '#doc .pv[data-page="%d"] button[data-key="%s"]'


class OnOff(VerdictBase):
    """The page line's words are a toggle (0.4.34 P2-3): the current verdict's word is pressed (aria-pressed, filled - a
    confirm word with the destructive fill); pressing it takes the person's own open verdict back as [판정 취소] does, with
    [되돌리기]; pressing the current word never saves a second pin of it. Someone else's or a handled verdict stays, and
    the status line says why."""

    def test_the_current_word_is_pressed_and_pressing_it_takes_it_back(self):
        """채택 saved: its word is pressed and filled with the primary colour, the others not. Pressed again: no second pin
        - the verdict goes to the Trash, the line reads '판정 없음' with no word pressed, and the status line says '판정 #a
        채택 취소 · 남은 판정 없음' with [되돌리기], which brings it back pressed."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        page.mouse.move(1, 1)  # the fill at rest, not under the hover
        settle(page)
        self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])
        fill = page.evaluate(FILL, [1, "채택", "--primary"])
        self.assertEqual(fill["bg"], fill["tok"])
        wait_out_double_press(page)
        page.locator(WORD % (1, "채택")).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertEqual(self.pins(), {})
        self.assertEqual((page.evaluate(LINE, 1)["text"], page.evaluate(PRESSED, 1)), ("판정 없음", ["false"] * 3))
        self.assertIn(
            {
                "title": "판정 #%d 채택 취소 · 남은 판정 없음" % a,
                "desc": "Deployment calendar",
                "act": "되돌리기",
                "kind": "ok",
            },
            page.evaluate(STATUS),
        )
        page.locator("#status [data-act=notice-act]").filter(has_text="되돌리기").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])

    def test_a_pressed_confirm_word_has_the_destructive_fill_and_one_press_takes_it_back(self):
        """3 twice saves 삭제: its word is pressed with the destructive fill. One more press of it - no arming - takes it
        back."""
        page = self.on("fig")
        page.keyboard.press("3")
        page.keyboard.press("3")
        page.wait_for_function("OPEN_ALL.length===1")
        page.keyboard.press("Escape")
        page.evaluate(END_CHIPS)
        settle(page)
        self.assertEqual(page.evaluate(PRESSED, 1), ["false", "false", "true"])
        fill = page.evaluate(FILL, [1, "삭제", "--destructive"])
        self.assertEqual(fill["bg"], fill["tok"])
        wait_out_double_press(page)
        page.locator(WORD % (1, "삭제")).click()
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(self.pins(), {})

    def test_a_key_on_the_current_word_takes_it_back(self):
        """1 saves 채택 (no popover opens); 1 again takes the verdict back."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertIsNone(page.evaluate(REASON, 1))
        wait_out_double_press(page)
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(self.pins(), {})

    def test_a_double_press_on_the_pressed_word_takes_back_one(self):
        """Two 채택 verdicts of Alice's on page 1 (saved before 0.4.34): a double click on the pressed 채택 takes back the
        newer only - the earlier 채택, pressed now, waits out the second click - and a later press takes it back too."""
        a = verdict_as(self, ALICE, 1, "채택")
        b = verdict_as(self, ALICE, 1, "채택")
        page = self.on("fig", n_open=2)
        page.locator(WORD % (1, "채택")).dblclick()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=b)
        settle(page)
        self.assertEqual(set(self.pins()), {a})
        self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])
        page.wait_for_function("s=>!document.querySelector(s).hasAttribute('aria-disabled')", arg=WORD % (1, "채택"))
        page.locator(WORD % (1, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(self.pins(), {})

    def test_someone_elses_or_a_handled_current_word_stays_and_says_why(self):
        """Bob's 채택 on page 1 is pressed on Alice's line; her press saves nothing and the status line says why. Her own 보류
        on page 2, closed by an agent (검토 대기), is pressed too; a press saves nothing and says a handled verdict is taken
        back from its card."""
        b = verdict_as(self, BOB, 1, "채택")
        page = self.on("fig", n_open=1)
        self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertEqual(set(self.pins()), {b})
        self.assertTrue(
            page.evaluate(
                "id=>LINE.some(n=>n.title==='지금 판정 #'+id+' 채택 그대로 · 다른 사람의 판정은 여기서 거두지 않습니다')",
                b,
            )
        )
        d = self.press_page(page, 2, "보류")
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % d, {"reply": "done"}, AGENT)[0], 200)
        self.reload(page)
        page.evaluate(END_CHIPS)
        settle(page)
        self.assertEqual(page.evaluate(PRESSED, 2), ["false", "true", "false"])
        wait_out_double_press(page)
        page.locator(WORD % (2, "보류")).click()
        settle(page)
        self.assertEqual(set(self.pins()), {b, d})
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.title.endsWith('처리된 판정은 카드의 [지우기]로 거둡니다'))"))


class RapidPresses(VerdictBase):
    """Presses while a page line's save is out are not dropped (0.4.34 P2-6): the line shows the word it saves pressed and
    '… 저장 중…', the last press wins, and it is applied when the save is done - the line ends on the last word pressed."""

    def test_the_last_press_wins_and_a_word_already_saved_makes_no_second_pin(self):
        """채택, then 보류 and 채택 while 채택's save is held: the line says '채택 저장 중…' with 채택 pressed; released, one pin
        - 채택 - and nothing else is saved."""
        page = self.on("fig")
        self.held = []
        page.locator(WORD % (1, "채택")).click()
        page.wait_for_function("SAVING_LINES.size===1")
        page.locator(WORD % (1, "보류")).click()
        page.locator(WORD % (1, "채택")).click()
        self.assertEqual(
            page.evaluate(
                "()=>document.querySelector('#doc .pv[data-page=\"1\"] .pv-busy').textContent.replace(/\\s+/g,' ').trim()"
            ),
            "· 채택 저장 중…",
        )
        self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===1")
        settle(page)
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["채택"])

    def test_a_save_whose_answer_never_comes_is_given_up_and_pressed_again_saves_once(self):
        """채택, and the server never answers - the question where the page is, or the save itself. After the wait of the
        composer's same requests the line stops saying '채택 저장 중…', says '판정 저장 실패 — 서버에 닿지 않습니다' and takes
        the next press; it held every press for as long as the browser kept the connection. 채택 pressed again is saved,
        as one pin."""
        for asked in ("held_pick", "held"):
            with self.subTest(unanswered=asked):
                page = self.on("fig", clock=clock_now())
                setattr(self, asked, [])
                page.locator(WORD % (1, "채택")).click()
                until(page, "SAVING_LINES.size===1")
                for _ in range(200):
                    if getattr(self, asked):
                        break
                    page.wait_for_timeout(20)
                self.assertEqual(len(getattr(self, asked)), 1)
                # the save, then the question whether it landed (lookupPinSave), are each given up
                page.clock.run_for(page.evaluate("API_WAIT.SAVE") + 100)
                page.wait_for_timeout(200)
                page.clock.run_for(page.evaluate("API_WAIT.READ") + 100)
                until(page, "SAVING_LINES.size===0")
                self.assertEqual(
                    page.locator('#doc .pv[data-page="1"] .pv-err').inner_text(),
                    "판정 저장 실패 — 서버에 닿지 않습니다",
                )
                setattr(self, asked, None)
                page.locator(WORD % (1, "채택")).click()
                until(page, "SAVING_LINES.size===0&&OPEN_ALL.length===1")
                self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])
                ((pid, pin),) = self.pins().items()
                self.assertEqual(pin["verdict"], "채택")
                page.context.close()
                self.call("POST", "/api/pins/%d/drop" % pid, {})
                self.call("POST", "/api/pins/%d/purge" % pid, {})

    def test_another_last_press_is_saved_after_the_save(self):
        """채택, then 보류 while it is held: the line shows 보류 pressed (the next intent); released, 보류 is saved after
        채택 and is the current verdict."""
        page = self.on("fig")
        self.held = []
        page.locator(WORD % (1, "채택")).click()
        page.wait_for_function("SAVING_LINES.size===1")
        page.locator(WORD % (1, "보류")).click()
        self.assertEqual(page.evaluate(PRESSED, 1), ["false", "true", "false"])
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===2")
        settle(page)
        pins = sorted(self.pins().values(), key=lambda p: p["id"])
        self.assertEqual([p["verdict"] for p in pins], ["채택", "보류"])
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(pins[1]["id"]))


def ax_description(page, sel):
    """The description Chromium's accessibility tree gives the element sel ('' for none) - what a screen reader reads after
    its name, and reads again when it changes on the focused control."""
    cdp = page.context.new_cdp_session(page)
    try:
        obj = cdp.send("Runtime.evaluate", {"expression": "document.querySelector(%s)" % json.dumps(sel)})["result"]
        node = cdp.send("DOM.describeNode", {"objectId": obj["objectId"]})["node"]
        cdp.send("DOM.getDocument", {"depth": 0})
        ax = cdp.send(
            "Accessibility.getPartialAXTree", {"backendNodeId": node["backendNodeId"], "fetchRelatives": False}
        )
        return ax["nodes"][0].get("description", {}).get("value", "")
    finally:
        cdp.detach()


class SavingWordSaid(VerdictBase):
    """A page line's save is said once (docs/handbook/viewer.md §판정 핀): by the line's status, not also by the pressed word."""

    def test_the_word_being_saved_gives_a_screen_reader_no_description(self):
        """보류 pressed with the pointer (the press focuses it at once), its save held: the word is pressed with no
        description - its box keeps '이 판정을 저장하는 중입니다' - and the line's status says '· 보류 저장 중…'. Saved, the
        word is described by the line's context. With the saving description, the click's focus and the description's
        change came together, and Orca read '이 판정을 저장하는 중입니다 · 단축키 2' twice before the status."""
        page = self.on("fig")
        self.held = []
        word = WORD % (1, "보류")
        page.locator(word).click()
        page.wait_for_function("SAVING_LINES.size===1")  # no settle while the save is held: it waits for the network
        self.assertEqual(page.evaluate("s=>document.activeElement===document.querySelector(s)", word), True)
        self.assertEqual(page.evaluate(PRESSED, 1), ["false", "true", "false"])
        self.assertEqual(ax_description(page, word), "")
        self.assertTrue(page.get_attribute(word, "data-tip").startswith("이 판정을 저장하는 중입니다"))
        busy = "()=>[...document.querySelectorAll('#doc .pv[data-page=\"1\"] .pv-busy')].map(e=>e.textContent.replace(/\\s+/g,' ').trim())"
        self.assertEqual(page.evaluate(busy), ["· 보류 저장 중…"])
        self.release()
        page.wait_for_function("SAVING_LINES.size===0&&OPEN_ALL.length===1")
        settle(page)
        self.assertEqual(ax_description(page, word), "지금 보류 판정 · 다시 누르면 판정 취소")


class ReasonEdit(VerdictBase):
    """A saved reason is changed or cleared from the line (0.4.34 P2-5): its text on the line (a check and its first line) opens the popover with
    it; Enter writes the changed text over it; [지우기] clears it with [되돌리기]; Enter on an empty field keeps it."""

    def saved(self, page, text):
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type(text)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        return pid

    def test_the_saved_reason_opens_again_and_a_change_replaces_it(self):
        page = self.on("fig")
        pid = self.saved(page, "처음 이유")
        open_reason(page, 1)
        got = page.evaluate(POP, 1)
        self.assertEqual(
            (got["value"], got["state"], got["clear"], got["focused"]), ("처음 이유", "저장됨", True, True)
        )
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("고친 이유")
        self.assertEqual(page.evaluate(POP, 1)["state"], "저장 안 됨")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='고친 이유')", arg=pid)
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "고친 이유")
        self.assertIsNone(page.evaluate(POP, 1))

    def test_clear_takes_the_reason_away_and_its_undo_brings_it_back(self):
        page = self.on("fig")
        pid = self.saved(page, "지울 이유")
        open_reason(page, 1)
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-clear"]').click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&!p.note)", arg=pid)
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "")
        self.assertTrue(page.evaluate("id=>LINE.some(n=>n.title==='판정 #'+id+' 채택 이유 지움')", pid))
        page.locator("#status [data-act=notice-act]").filter(has_text="되돌리기").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='지울 이유')", arg=pid)

    def test_enter_on_an_empty_field_keeps_the_saved_reason(self):
        page = self.on("fig")
        pid = self.saved(page, "남길 이유")
        open_reason(page, 1)
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.press("Delete")
        page.keyboard.press("Enter")
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(self.pins()[pid]["note"], "남길 이유")


# Collects in window.__said, from now on, what each live region says that contains the text w, by the region's id or first
# class: once per text a region holds, however often it is drawn with it.
SAID_WITH = """w=>{const said=window.__said=[], had=new Map();
  const look=()=>document.querySelectorAll('[aria-live]:not([aria-live=off]),[role=status],[role=alert]').forEach(r=>{
    const who=r.id||r.classList[0], text=r.textContent.replace(/\\s+/g,' ').trim(), was=had.get(who);
    if(!text.includes(w)) {had.delete(who); return;}
    if(was!==text) {had.set(who,text); said.push(who);}});
  new MutationObserver(look).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true});}"""
# What page n's popover says of its text, and whether a person sees it: the element at the middle of its first letters.
STATE_SEEN = """n=>{const e=document.querySelector('#doc .pv[data-page="'+n+'"] .pv-pop-st'); if(!e) return null;
  const r=document.createRange(); r.selectNodeContents(e); const b=r.getClientRects()[0]; if(!b) return {text:e.textContent, seen:false};
  const at=document.elementFromPoint(b.left+Math.min(6,b.width/2),b.top+b.height/2);
  return {text:e.textContent, seen:!!at&&e.contains(at), inside:e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().right<=innerWidth};}"""


class ReasonNotSaved(VerdictBase):
    """A reason that could not be saved says so where it was written. While the field has the focus a phone hides the status
    line, and the popover read '저장 안 됨' as it had before the press: the press seemed to have done nothing, or to have
    saved."""

    SCREENS = {"desktop": {}, "phone": LineBelongsToItsPage.SCREENS["phone"]}

    def setUp(self):
        super().setUp()
        self.refuse_edit = 0  # how many POST /api/pins/N/edit to answer 400
        self.hold_edits = False  # whether those are left unanswered (held_edits)
        self.held_edits: list = []

    def route(self, route):
        """An edit of a pin may be refused (refuse_edit) or never answered (hold_edits)."""
        request = route.request
        if request.method == "POST" and urlparse(request.url).path.endswith("/edit"):
            if self.refuse_edit:
                self.refuse_edit -= 1
                return route.fulfill(
                    status=400, headers={"content-type": "application/json"}, body='{"error": "안 됩니다"}'
                )
            if self.hold_edits:
                self.held_edits.append(route)
                return None
        return super().route(route)

    def save(self, page, name):
        """Press the popover's [저장] on screen `name`."""
        button = page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-save"]')
        button.tap() if name == "phone" else button.click()

    def typed_on(self, name, text, **device):
        """The figure on screen `name`, 채택 saved on page 1 and text typed as its reason; the page and the pin's id."""
        page = self.on("fig", **self.SCREENS[name], **device)
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1, tap=name == "phone")
        page.keyboard.type(text)
        return page, pid

    def test_a_refused_reason_says_why_in_the_popover_until_it_is_saved(self):
        """[저장] refused twice: each time the popover shows '저장 실패 · 안 됩니다' (in English 'Not saved · …') in place of
        '저장 안 됨', whole and on top, still there while the text is corrected, and one live region reads the refusal out.
        The next [저장] goes through: the popover closes with the reason saved, and opened again it says '저장됨'."""
        for name in self.SCREENS:
            for lang, failed, saved in (("ko", "저장 실패 · ", "저장됨"), ("en", "Not saved · ", "Saved")):
                with self.subTest(screen=name, lang=lang):
                    page, pid = self.typed_on(name, "거절될 이유", lang=lang)
                    page.evaluate(SAID_WITH, "안 됩니다")
                    self.refuse_edit = 2
                    for more in (" 하나", " 둘"):
                        self.save(page, name)
                        page.wait_for_function("REASON_SESSION&&!REASON_SESSION.writing&&!REASON_WRITES.size")
                        settle(page)
                        want = {"text": failed + "안 됩니다", "seen": True, "inside": True}
                        self.assertEqual(page.evaluate(STATE_SEEN, 1), want)
                        self.assertEqual(page.evaluate("__said"), ["sr-alert"])
                        page.keyboard.type(more)
                        self.assertEqual(page.evaluate(STATE_SEEN, 1), want)
                        page.evaluate("()=>{__said.length=0}")
                    self.save(page, name)
                    page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
                    settle(page)
                    self.assertEqual(self.pins()[pid]["note"], "거절될 이유 하나 둘")
                    self.assertIsNone(page.evaluate(STATE_SEEN, 1))
                    open_reason(page, 1, tap=name == "phone")
                    self.assertEqual(page.evaluate(POP, 1)["state"], saved)
                    self.call("POST", "/api/pins/%d/drop" % pid, {})
                    page.context.close()

    def test_a_refused_clear_says_why_in_the_popover(self):
        """[지우기] of a saved reason refused: the popover, which said '저장됨' again, shows '지우기 실패 · 안 됩니다'; pressed
        again it clears the note and closes."""
        for name in self.SCREENS:
            with self.subTest(screen=name):
                page, pid = self.typed_on(name, "지울 이유")
                self.save(page, name)
                page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
                settle(page)
                open_reason(page, 1, tap=name == "phone")
                page.evaluate(SAID_WITH, "안 됩니다")
                self.refuse_edit = 1
                clear = page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-clear"]')
                clear.click()
                page.wait_for_function("REASON_SESSION&&!REASON_SESSION.writing")
                settle(page)
                want = {"text": "지우기 실패 · 안 됩니다", "seen": True, "inside": True}
                self.assertEqual(page.evaluate(STATE_SEEN, 1), want)
                self.assertEqual(page.evaluate("__said"), ["sr-alert"])
                clear.click()
                page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&!p.note)", arg=pid)
                settle(page)
                self.assertIsNone(page.evaluate(STATE_SEEN, 1))
                self.call("POST", "/api/pins/%d/drop" % pid, {})
                page.context.close()

    def test_a_reason_whose_answer_never_comes_is_given_up_and_saved_again_once(self):
        """[저장], and the server takes the edit and never answers. After the wait of any other save (API_WAIT.SAVE) the
        popover stops saying '저장 중…' and says '저장 실패 · 서버에 닿지 않습니다', the field open again with the text and
        the focus; it said '저장 중…' for as long as the browser kept the connection. Pressed again it is saved, once -
        also when the first edit has landed after all."""
        for landed in (False, True):
            with self.subTest(landed=landed):
                self.hold_edits, self.held_edits = True, []
                page, pid = self.typed_on("desktop", "답 없는 이유", clock=clock_now())
                self.save(page, "desktop")
                until(page, "REASON_SESSION&&!!REASON_SESSION.writing")
                waited = 0
                while not self.held_edits and waited < 200:
                    page.wait_for_timeout(20)
                    waited += 1
                self.assertEqual(page.evaluate(STATE_SEEN, 1)["text"], "저장 중…")
                page.clock.run_for(page.evaluate("API_WAIT.SAVE") + 100)
                until(page, "REASON_SESSION&&!REASON_SESSION.writing")
                self.assertEqual(
                    page.evaluate(STATE_SEEN, 1),
                    {"text": "저장 실패 · 서버에 닿지 않습니다", "seen": True, "inside": True},
                )
                got = page.evaluate(POP, 1)
                self.assertEqual((got["value"], got["focused"]), ("답 없는 이유", True))
                self.hold_edits = False
                if landed:
                    (held,) = self.held_edits
                    self.forward(_Swallowed(held))
                self.save(page, "desktop")
                until(page, "REASON_SESSION===null")
                self.assertEqual(self.pins()[pid]["note"], "답 없는 이유")
                self.call("POST", "/api/pins/%d/drop" % pid, {})
                page.context.close()


class ReasonPopover(VerdictBase):
    """The reason is written in a popover over the line (0.4.34): it stands above the line, never pushes the page or makes
    the line taller; it marks a draft '저장 안 됨' and a written reason with a check."""

    def test_the_popover_stands_over_the_line_and_never_makes_it_taller(self):
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        settle(page)
        box = """()=>{const l=document.querySelector('#doc .pv[data-page="1"]').getBoundingClientRect(), p=document.getElementById('p2').getBoundingClientRect();
          return {h: l.height, page2: p.top};}"""
        before = page.evaluate(box)
        open_reason(page, 1)
        got = page.evaluate(POP, 1)
        self.assertLessEqual(got["bottom"], got["line"]["top"])
        self.assertEqual(page.evaluate(box), before)
        self.assertEqual(got["state"], "")
        page.keyboard.type("한 줄")
        self.assertEqual(page.evaluate(POP, 1)["state"], "저장 안 됨")
        page.keyboard.press("Enter")
        page.wait_for_function("()=>OPEN_ALL.some(p=>p.note)")
        settle(page)
        self.assertEqual(
            page.evaluate("()=>document.querySelector('#doc .pv[data-page=\"1\"] .pv-note').textContent"), "한 줄"
        )
        open_reason(page, 1)
        self.assertEqual(page.evaluate(POP, 1)["state"], "저장됨")


class ArmWait(VerdictBase):
    """An armed confirm word says how long it waits, and nothing keeps saying it waits once it has let go (0.4.34 P3-13)."""

    def test_the_wait_is_said_while_armed_and_gone_after(self):
        page = self.on("fig")
        news = "()=>document.querySelector('#sr-news').textContent"
        arm = "()=>{const a=document.querySelector('#doc .pv[data-page=\"1\"] .pv-arm'); return a?a.textContent.replace(/\\s+/g,' ').trim():null;}"
        page.locator(WORD % (1, "삭제")).click()
        self.assertEqual(page.evaluate(arm), "· 4초 안에 한 번 더 누르면 저장")
        self.assertEqual(page.evaluate(news), "삭제 — 4초 안에 한 번 더 누르면 저장합니다")
        self.assertIsNone(page.locator(WORD % (1, "삭제")).get_attribute("data-tip"))
        page.locator('#doc .pv[data-page="1"] .pv-s').click()  # a press elsewhere
        settle(page)
        self.assertIsNone(page.evaluate(arm))
        self.assertEqual(page.evaluate(news), "삭제 확정을 풀었습니다")
        page.locator(WORD % (1, "삭제")).click()
        page.wait_for_function("()=>!document.querySelector('#doc .pv .pv-arm')", timeout=6000)
        self.assertEqual(page.evaluate(news), "삭제 확정을 풀었습니다")
        page.locator(WORD % (1, "삭제")).click()
        page.locator(WORD % (1, "삭제")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertNotIn("한 번 더 누르면", page.evaluate(news))


class ReviewRound(VerdictBase):
    """The review of PR #304: a change of a saved reason is written against the rev it was opened at (a note changed
    elsewhere is never written over - Enter or [지우기]); [지우기] keeps the popover and its draft until it succeeds; a
    page line's pending save is scoped to its document; Tab inside the popover keeps it open and a close gives the focus
    back to what opened it; the pressed word carries a check and its context; [접기] keeps the draft behind '초안 있음';
    an editable saved reason carries a pencil and is named '저장된 이유 수정'."""

    def setUp(self):
        super().setUp()
        self.lose_edit = 0  # how many POST /api/pins/N/edit to lose on the network
        self.held_doc: str | None = None  # hold POST /api/pin of this document only (self.held collects them)

    def route(self, route):
        rq = route.request
        path = urlparse(rq.url).path
        if rq.method == "POST" and path.startswith("/api/pins/") and path.endswith("/edit") and self.lose_edit:
            self.lose_edit -= 1
            return route.abort()
        if rq.method == "POST" and path == "/api/pin" and self.held_doc:
            if json.loads(rq.post_data or "{}").get("doc") != self.held_doc:
                return self.forward(route)  # another document's save goes through at once
            self.held = self.held or []
            self.held.append(route)
            return None
        return super().route(route)

    def saved(self, page, text):
        """채택 on page 1 with text written as its reason; the pin's id."""
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type(text)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        return pid

    def bob_writes(self, pid, note):
        rev = self.pins()[pid]["rev"]
        self.assertEqual(self.call("POST", "/api/pins/%d/edit" % pid, {"note": note, "base_rev": rev}, BOB)[0], 200)

    def test_a_change_never_writes_over_a_note_changed_since_it_opened(self):
        """The saved reason opened and changed; meanwhile Bob changes the note and the list is read again (the viewer
        knows the newer rev). Enter writes nothing over Bob's note: the draft is kept, the popover shows his note with
        [그 위에 쓰기], and the status line says so. [그 위에 쓰기] then writes the text over it."""
        page = self.on("fig")
        pid = self.saved(page, "처음 이유")
        open_reason(page, 1)
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("고친 이유")
        self.bob_writes(pid, "밥이 바꾼 메모")
        self.reload(page)
        page.locator('#doc .pv[data-page="1"] .pv-reason').focus()
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop-cf')
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "밥이 바꾼 메모")
        self.assertEqual(page.evaluate(POP, 1)["value"], "고친 이유")
        self.assertIn("밥이 바꾼 메모", page.locator('#doc .pv[data-page="1"] .pv-pop-cf').inner_text())
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "고친 이유"})
        self.assertTrue(
            page.evaluate("()=>LINE.some(n=>n.title==='이유 저장 안 함 · 그사이 다른 곳에서 메모가 바뀌었습니다')")
        )
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-reapply"]').click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='고친 이유')", arg=pid)
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "고친 이유")
        self.assertIsNone(page.evaluate(POP, 1))

    def test_clear_never_clears_a_note_changed_since_it_opened(self):
        """The saved reason opened; Bob changes the note and the list is read again; [지우기] clears nothing - Bob's note
        stays and the popover shows it."""
        page = self.on("fig")
        pid = self.saved(page, "지울 이유")
        open_reason(page, 1)
        self.bob_writes(pid, "밥의 새 메모")
        self.reload(page)
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-clear"]').click()
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop-cf')
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "밥의 새 메모")

    def test_the_focus_goes_to_the_draft_not_to_the_saved_reason_beside_it(self):
        """채택 with a saved reason, 보류 over it, and its reason half typed. [접기] folds it, or 보류 is taken back elsewhere
        and the text waits on the page: the line shows 채택's saved reason and '초안 있음', and the focus is on '초안 있음',
        which the message names - it went to the saved reason, the first on the line."""
        page = self.on("fig")
        self.saved(page, "저장한 이유")
        two = self.press_page(page, 1, "보류")
        open_reason(page, 1)
        page.keyboard.type("쓰던 이유")
        self.call("POST", "/api/pins/%d/drop" % two, {})
        self.reload(page)
        self.assertEqual(page.locator('#doc .pv[data-page="1"] button.pv-note').count(), 1)
        self.assertEqual(page.evaluate("document.activeElement.textContent.trim()"), "초안 있음")
        page.keyboard.press("Enter")
        until(page, "REASON_SESSION!==null")
        self.assertEqual(page.evaluate(POP, 1)["value"], "쓰던 이유")
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.textContent.trim()"), "초안 있음")

    def test_a_failed_clear_keeps_the_popover_and_its_draft(self):
        """The saved reason opened and edited, then [지우기] lost on the network: the note is unchanged, the popover is
        still open with the edited text and the draft is kept; the status line says the clear failed with [다시 시도],
        which clears it once the network is back."""
        page = self.on("fig")
        pid = self.saved(page, "남을 이유")
        open_reason(page, 1)
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("편집 중")
        self.lose_edit = 1
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-clear"]').click()
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 지우기 실패'))")
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "남을 이유")
        self.assertEqual(page.evaluate(POP, 1)["value"], "편집 중")
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "편집 중"})
        page.locator("#status [data-act=notice-act]").filter(has_text="다시 시도").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&!p.note)", arg=pid)
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "")
        self.assertIsNone(page.evaluate(POP, 1))

    def test_a_held_save_on_one_document_does_not_hold_another_documents_line(self):
        """채택 on the figure's page 1 held unanswered; the PDF opened and 보류 pressed on its page 1: it saves at once,
        not queued behind the figure's save; released, the figure's save ends without taking the PDF's away."""
        page = self.on("fig")
        self.held_doc = "fig"
        page.locator(WORD % (1, "채택")).click()
        page.wait_for_function("()=>SAVING_LINES.size===1")
        for _ in range(
            200
        ):  # the figure's pin request itself is held (a save whose pick answers after a switch saves nothing)
            if self.held:
                break
            page.wait_for_timeout(25)
        self.assertEqual(len(self.held or []), 1)
        page.evaluate("k=>switchDoc(k)", "rv")
        page.wait_for_function(
            "DOC==='rv'&&META&&META.doc==='rv'&&document.querySelector('#doc .pv[data-page=\"1\"] button[data-key]:not([aria-disabled])')"
        )
        page.wait_for_timeout(300)  # the figure's save is still held: the network never idles (no settle)
        page.locator(WORD % (1, "보류")).click()
        page.wait_for_function("()=>OPEN_ALL.some(p=>p.doc==='rv'&&p.verdict==='보류')", timeout=10000)
        self.held_doc = None
        self.release()
        page.wait_for_function("()=>SAVING_LINES.size===0", timeout=10000)
        settle(page)
        self.assertEqual(
            sorted((p["doc"], p["verdict"]) for p in self.pins().values()), [("fig", "채택"), ("rv", "보류")]
        )

    def test_tab_stays_inside_and_a_close_gives_the_focus_back(self):
        """[이유 추가] opens an empty popover with the focus; Tab moves to its buttons and it stays open (a labelled group).
        [닫기] closes it and the focus is back on the line's [이유 추가]."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.press("Tab")
        settle(page)
        self.assertIsNotNone(page.evaluate(POP, 1))
        self.assertTrue(page.evaluate("()=>!!document.activeElement.closest('#doc .pv-pop')"))
        self.assertEqual(
            page.evaluate(
                "()=>{const p=document.querySelector('#doc .pv-pop'); return [p.getAttribute('role'), document.getElementById(p.getAttribute('aria-labelledby')).textContent];}"
            ),
            ["group", "판정 #1 채택 이유"],
        )
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-close"]').focus()
        page.keyboard.press("Enter")
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertTrue(page.evaluate("()=>document.activeElement.classList.contains('pv-add')"))

    def test_the_pressed_word_has_a_check_and_says_how_to_take_it_back(self):
        """채택 saved: its word carries a check, is described by '지금 채택 판정 · 다시 누르면 판정 취소', which shows over the
        words right after the press and on the keyboard's focus - the line's height does not change."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        settle(page)
        b = WORD % (1, "채택")
        got = page.evaluate(
            """s=>{const b=document.querySelector(s), d=document.getElementById(b.getAttribute('aria-describedby'));
              return {check: !!b.querySelector('.ic-check'), desc: d && d.textContent};}""",
            b,
        )
        self.assertEqual(got, {"check": True, "desc": "지금 채택 판정 · 다시 누르면 판정 취소"})
        hint = "()=>{const h=document.querySelector('#doc .pv[data-page=\"1\"] .pv-onhint'); return getComputedStyle(h).display!=='none';}"
        h0 = page.evaluate("()=>document.querySelector('#doc .pv[data-page=\"1\"]').getBoundingClientRect().height")
        self.assertTrue(page.evaluate(hint))  # right after the press
        page.wait_for_function(
            "()=>!document.querySelector('#doc .pv[data-page=\"1\"]').classList.contains('pv-onshow')", timeout=6000
        )
        page.mouse.move(1, 1)
        self.assertFalse(page.evaluate(hint))
        page.focus(b)
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate(hint))
        self.assertEqual(
            page.evaluate("()=>document.querySelector('#doc .pv[data-page=\"1\"]').getBoundingClientRect().height"), h0
        )

    def test_fold_keeps_the_draft_behind_a_mark_that_opens_it(self):
        """'접어 둘 이유' typed, [접기]: the popover goes, nothing is written, the draft is kept and the line shows '초안 있음'
        with the focus; pressed, the popover is back with the text."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("접어 둘 이유")
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(self.pins()[pid]["note"], "")
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "접어 둘 이유"})
        self.assertEqual(
            page.evaluate(
                "()=>[document.activeElement.className.includes('pv-draft'), document.activeElement.textContent]"
            ),
            [True, "초안 있음"],
        )
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        self.assertEqual(page.evaluate(POP, 1)["value"], "접어 둘 이유")

    def test_an_editable_saved_reason_has_a_pencil_and_its_name(self):
        page = self.on("fig")
        self.saved(page, "연필 이유")
        got = page.evaluate(
            """()=>{const b=document.querySelector('#doc .pv[data-page="1"] button.pv-note');
              return {pencil: !!b.querySelector('.ic-pencil'), name: b.getAttribute('aria-label'), tip: b.dataset.tip};}"""
        )
        self.assertEqual(
            got, {"pencil": True, "name": "연필 이유 — 저장된 이유 수정, 판정 #1", "tip": "저장된 이유 수정"}
        )


class PageVerdictRetry(VerdictBase):
    """A page press stays one write until the list catches up or the person makes a different choice."""

    def lose_answers(self, page):
        """Let the real handler save and look up the verdict, then lose both answers before the next poll."""
        page.evaluate(NO_POLL)
        before = set(self.pins())

        def lose(route):
            """Hide only the response, including for a replay-only lookup."""
            self.forward(_Swallowed(route))
            route.abort()

        page.route("**/api/pin", lose, times=2)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        pins = self.pins()
        (saved,) = pins.keys() - before
        self.assertEqual(pins[saved]["verdict"], "채택")
        return saved

    def test_a_save_that_landed_is_no_failure_once_the_list_shows_it(self):
        """채택 is saved, but its answer and the lookup's are lost, and the pin list shows it - read after the failure was
        said, or while the save was still waited for. The line reads '판정 #1 채택' with no '판정 저장 실패' beside it, nor on
        the status line: believed, it had the word pressed once more, which took the saved verdict back."""
        for listed in ("after", "before"):
            with self.subTest(list=listed):
                page = self.on("fig")
                if listed == "after":
                    saved = self.lose_answers(page)
                else:
                    page.evaluate(NO_POLL)
                    self.held = []
                    page.locator(WORD % (1, "채택")).click()
                    (save,) = self.take_held(page)
                    self.forward(_Swallowed(save))
                    (saved,) = self.pins()
                self.assertTrue(page.evaluate("loadPins()"))
                if listed == "before":
                    self.held = []
                    save.abort()
                    (lookup,) = self.take_held(page)
                    lookup.abort()
                    until(page, "SAVING_LINES.size===0")
                settle(page)
                line = page.inner_text('#doc .pv[data-page="1"]')
                self.assertIn("판정 #%d 채택" % saved, line)
                self.assertNotIn("저장 실패", line)
                self.assertNotIn("저장 실패", page.inner_text("#status"))
                self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])
                page.context.close()
                self.call("POST", "/api/pins/%d/drop" % saved, {})
                self.call("POST", "/api/pins/%d/purge" % saved, {})

    def type_for_a_save(self, page):
        """1 on page 1 with its save held, Enter, '이유' typed; the server saves the pin and its answer is still out.
        The held request and the saved pin's number."""
        page.evaluate(NO_POLL)
        self.held = []
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("이유")
        (save,) = self.take_held(page)
        self.forward(_Swallowed(save))
        (saved,) = self.pins()
        return save, saved

    def lose_save(self, page, save):
        """The held save's answer, and the lookup's by its key, are lost on the network."""
        self.held = []
        save.abort()
        (lookup,) = self.take_held(page)
        lookup.abort()
        until(page, "SAVING_LINES.size===0")
        settle(page)

    def assert_reason_saved(self, page, saved):
        """No failed save is said, on the status line or page 1's, and pin `saved` is the one verdict, with '이유'."""
        page.wait_for_function("OPEN_ALL.some(p=>p.note==='이유')", timeout=10000)
        self.assertEqual({pid: (p["verdict"], p["note"]) for pid, p in self.pins().items()}, {saved: ("채택", "이유")})
        self.assertEqual(page.evaluate(FAILED_SAVES), [])
        self.assertNotIn("저장 실패", page.inner_text('#doc .pv[data-page="1"]'))

    def test_a_popover_waiting_for_a_save_that_landed_is_that_verdicts(self):
        """The list shows 채택 while its reason is typed and its save waited for; then the answer and the lookup's are lost.
        Nothing failed: the popover stays with its text and the focus, for that verdict, and Enter writes the reason."""
        page = self.on("fig")
        save, saved = self.type_for_a_save(page)
        self.assertTrue(page.evaluate("loadPins()"))
        self.lose_save(page, save)
        self.assertEqual(page.evaluate(FAILED_SAVES), [])
        pop = page.evaluate(POP, 1)
        self.assertEqual((pop["value"], pop["focused"]), ("이유", True))
        self.assertIn("#%d" % saved, pop["to"])
        page.keyboard.press("Enter")
        self.assert_reason_saved(page, saved)

    def test_a_reason_moved_on_from_is_written_on_the_verdict_that_landed(self):
        """As above, but the person has gone on to page 2 before the answers are lost: '이유' is written on the verdict the
        list shows, as it is when the save answers."""
        page = self.on("fig")
        save, saved = self.type_for_a_save(page)
        page.evaluate(SCROLL, [2, "top"])
        page.wait_for_function("()=>!REASON_SESSION&&!document.querySelector('#doc .pv-pop')")
        self.assertTrue(page.evaluate("loadPins()"))
        self.lose_save(page, save)
        self.assert_reason_saved(page, saved)

    def test_a_failure_said_with_its_reason_goes_once_the_list_shows_the_verdict(self):
        """The answers are lost before the list is read: the save is said to have failed and '이유' is the page's draft.
        The list then shows 채택: neither message stays, and the draft opens on that verdict."""
        page = self.on("fig")
        save, saved = self.type_for_a_save(page)
        self.lose_save(page, save)
        self.assertEqual(len(page.evaluate(FAILED_SAVES)), 2)
        self.assertTrue(page.evaluate("loadPins()"))
        settle(page)
        self.assertEqual(page.evaluate(FAILED_SAVES), [])
        page.locator(REASON_OPEN % 1).click()
        self.assertEqual(page.evaluate(POP, 1)["value"], "이유")
        page.keyboard.press("Enter")
        self.assert_reason_saved(page, saved)

    def test_after_a_key_enter_writes_the_reason_of_the_verdict_that_landed(self):
        """1 on page 1, both answers lost, the list showing 채택 while they were waited for: the focus goes to
        'Enter 이유 쓰기' as after an answer. Left on the pressed word, Enter took the saved verdict back in silence."""
        page = self.on("fig")
        page.evaluate(NO_POLL)
        self.held = []
        page.keyboard.press("1")
        (save,) = self.take_held(page)
        self.forward(_Swallowed(save))
        (saved,) = self.pins()
        self.assertTrue(page.evaluate("loadPins()"))
        self.lose_save(page, save)
        self.assertEqual(page.evaluate(ADD_TEXT, 1), "Enter 이유 쓰기")
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        page.keyboard.press("Enter")
        page.keyboard.type("이유")
        page.keyboard.press("Enter")
        self.assert_reason_saved(page, saved)

    def test_a_reason_typed_for_the_verdict_before_goes_to_the_one_that_landed(self):
        """'이유' is typed for 보류, or folded on it, and 채택 pressed; both answers are lost and the list shows 채택, before the
        failure is said or after it. The text is 채택's, as when the save answers: written on 보류 no one would read it, and
        a folded one had no mark on the line and was lost with the tab."""
        for folded in (False, True):
            for listed in ("before", "after"):
                with self.subTest(folded=folded, list=listed):
                    older = verdict_as(self, ALICE, 1, "보류")
                    page = self.on("fig")
                    page.wait_for_function("OPEN_ALL.length===1")
                    page.evaluate(NO_POLL)
                    page.locator(REASON_OPEN % 1).click()
                    page.keyboard.type("이유")
                    if folded:
                        page.locator('#doc .pv-pop [data-act="pv-reason-fold"]').click()
                    else:
                        page.keyboard.press("Escape")
                    self.held = []
                    page.locator(WORD % (1, "채택")).click()
                    (save,) = self.take_held(page)
                    self.forward(_Swallowed(save))
                    (saved,) = self.pins().keys() - {older}
                    if listed == "before":
                        self.assertTrue(page.evaluate("loadPins()"))
                    self.lose_save(page, save)
                    if listed == "after":
                        self.assertEqual(len(page.evaluate(FAILED_SAVES)), 1)
                        self.assertTrue(page.evaluate("loadPins()"))
                        settle(page)
                    self.assertEqual(page.evaluate(FAILED_SAVES), [])
                    self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % saved: "이유"})
                    if folded:
                        self.assertIn("초안 있음", page.inner_text('#doc .pv[data-page="1"]'))
                        page.locator(REASON_OPEN % 1).click()
                    else:
                        page.locator("#doc .pv-pop .pv-reason").focus()
                    self.assertIn("#%d" % saved, page.evaluate(POP, 1)["to"])
                    page.keyboard.press("Enter")
                    page.wait_for_function("OPEN_ALL.some(p=>p.note==='이유')", timeout=10000)
                    notes = {pid: p["note"] for pid, p in self.pins().items()}
                    self.assertEqual(notes, {older: "", saved: "이유"})
                    page.context.close()
                    for pid in (older, saved):
                        self.call("POST", "/api/pins/%d/drop" % pid, {})
                        self.call("POST", "/api/pins/%d/purge" % pid, {})

    def test_another_persons_verdict_does_not_end_a_failure(self):
        """채택 is lost before the server sees it, and Bob's 채택 on the page comes with the list: the person's own was not
        saved, and the line and the status line still say so."""
        page = self.on("fig")
        page.evaluate(NO_POLL)
        page.route("**/api/pin", lambda route: route.abort(), times=2)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        other = verdict_as(self, BOB, 1, "채택")
        self.assertTrue(page.evaluate("loadPins()"))
        settle(page)
        line = page.inner_text('#doc .pv[data-page="1"]')
        self.assertIn("판정 #%d 채택" % other, line)
        self.assertIn("판정 저장 실패", line)
        self.assertIn("판정 저장 실패", page.inner_text("#status"))

    def unanswered_change(self):
        """The page still shows the older hold after an accept reaches the server but neither answer arrives."""
        older = verdict_as(self, ALICE, 1, "보류")
        page = self.on("fig", n_open=1)
        saved = self.lose_answers(page)
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], older)
        return page, older, saved

    def check_replacement_retry(self, *, lose_write):
        """Seeing the old hold disappear during the replay must not make the replacement lose its own retry key."""
        page, older, saved = self.unanswered_change()
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        self.assertTrue(page.evaluate("loadPins()"))
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], older)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % older, {})[0], 200)
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (replay,) = self.take_held(page)
        self.held = []
        self.forward(replay)
        (replacement,) = self.take_held(page)
        key = replacement.request.post_data_json["idem"]
        self.assertNotEqual(key, replay.request.post_data_json["idem"])
        if lose_write:
            self.forward(_Swallowed(replacement))
            self.held = []
            replacement.abort()
            (lookup,) = self.take_held(page)
            self.forward(_Swallowed(lookup))
            lookup.abort()
        else:
            page.route("**/api/pins?all=1", lambda route: route.abort(), times=1)
            self.forward(replacement)
        settle(page)
        (fresh,) = self.pins()
        self.assertIsNone(page.evaluate(LINE, 1)["cancel"])
        with page.expect_request("**/api/pin") as retry:
            word.click()
        settle(page)
        self.assertEqual(list(self.pins()), [fresh])
        self.assertEqual(retry.value.post_data_json["idem"], key)
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], fresh)

    def test_retry_recovers_the_replacement_after_losing_both_answers(self):
        """A lost replacement save and lookup still belong to the same accept after both older pins disappear."""
        self.check_replacement_retry(lose_write=True)

    def test_retry_recovers_the_replacement_after_a_failed_list_read(self):
        """An acknowledged replacement whose list failed must not be written twice."""
        self.check_replacement_retry(lose_write=False)

    def test_losing_the_older_verdict_does_not_duplicate_a_late_accept(self):
        """A refresh that sees the old hold withdrawn before the accept reaches the server cannot retire its key."""
        older = verdict_as(self, ALICE, 1, "보류")
        page = self.on("fig", n_open=1)
        page.evaluate(NO_POLL)
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (write,) = self.take_held(page)
        late = _Late(write)
        page.route("**/api/pin", lambda route: route.abort(), times=1)
        write.abort()
        settle(page)
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], older)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % older, {})[0], 200)
        self.reload(page)
        self.assertIsNone(page.evaluate(LINE, 1)["pin"])
        self.forward(late)
        (saved,) = self.pins()
        word.click()
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_accept_queued_after_seeing_a_newer_hold_supersedes_it_once(self):
        """A press after seeing Bob's newer hold is a new choice even while the earlier accept's replay is out."""
        page, older, saved = self.unanswered_change()
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (retry,) = self.take_held(page)
        reply = self.answer(retry.request)
        newer = verdict_as(self, BOB, 1, "보류")
        self.assertTrue(page.evaluate("loadPins()"))
        self.assertIn(f"판정 #{newer} 보류", page.inner_text('#doc .pv[data-page="1"]'))
        word.click()
        retry.fulfill(**reply)
        settle(page)
        pins = self.pins()
        self.assertEqual(len(pins), 4)
        (fresh,) = pins.keys() - {older, saved, newer}
        self.assertEqual(pins[fresh]["verdict"], "채택")
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], fresh)

    def queue_accept_over_hold(self, *, withdraw_first=False):
        """Keep the first accept's response in flight while a newer hold appears and the user presses accept again."""
        page = self.on("fig")
        page.evaluate(NO_POLL)
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (first,) = self.take_held(page)
        reply = self.answer(first.request)
        accepted = json.loads(reply["body"])["id"]
        held = verdict_as(self, ALICE, 1, "보류")
        if withdraw_first:
            self.assertEqual(self.call("POST", f"/api/pins/{accepted}/drop", {})[0], 200)
        self.assertTrue(page.evaluate("loadPins()"))
        self.assertIn(f"판정 #{held} 보류", page.inner_text('#doc .pv[data-page="1"]'))
        word.click()
        return page, first, reply, accepted, held

    def check_queued_accept_after_known_withdrawal(self, *, restore):
        """The newer hold is still current when the first accept answers, even if that accept has been restored."""
        page, first, reply, accepted, held = self.queue_accept_over_hold(withdraw_first=True)
        if restore:
            self.assertEqual(self.call("POST", f"/api/pins/{accepted}/restore", {})[0], 200)
        first.fulfill(**reply)
        settle(page)
        pins = self.pins()
        prior = {accepted, held} if restore else {held}
        self.assertEqual(len(pins), len(prior) + 1)
        (fresh,) = pins.keys() - prior
        self.assertEqual(pins[fresh]["verdict"], "채택")
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], fresh)

    def test_queued_accept_supersedes_the_hold_after_restore(self):
        """Restoring the earlier accept beneath the visible hold does not satisfy the queued choice."""
        self.check_queued_accept_after_known_withdrawal(restore=True)

    def test_queued_accept_supersedes_the_hold_while_the_first_accept_stays_in_trash(self):
        """The earlier accept was already in Trash at the second press and remains there."""
        self.check_queued_accept_after_known_withdrawal(restore=False)

    def check_queued_accept_after_failed_read(self, path):
        """A failed refresh cannot confirm that the newer hold still needs superseding."""
        page, first, reply, accepted, held = self.queue_accept_over_hold()
        self.assertEqual(self.call("POST", f"/api/pins/{held}/drop", {})[0], 200)
        page.route(path, lambda route: route.abort(), times=1)
        with page.expect_request(path):
            first.fulfill(**reply)
        settle(page)
        self.assertEqual(list(self.pins()), [accepted])

    def test_queued_accept_after_a_failed_live_read_does_not_duplicate_the_current_accept(self):
        """The active list that would have shown the earlier accept as current was lost."""
        self.check_queued_accept_after_failed_read("**/api/pins?all=1")

    def test_queued_accept_after_a_failed_trash_read_does_not_duplicate_the_current_accept(self):
        """The Trash response that would have shown the newer hold withdrawn was lost."""
        self.check_queued_accept_after_failed_read("**/api/pins/dropped")

    def hold_queued_pick(self, *, withdraw_first=False, restore_first=False, lose_refresh=False):
        """Pause the queued choice at its pick after the first save tries to refresh both lists."""
        page, first, reply, accepted, held = self.queue_accept_over_hold(withdraw_first=withdraw_first)
        if restore_first:
            self.assertEqual(self.call("POST", f"/api/pins/{accepted}/restore", {})[0], 200)
        if lose_refresh:
            page.route("**/api/pins/dropped", lambda route: route.abort(), times=1)
        self.held_pick = []
        first.fulfill(**reply)
        (pick,) = self._take_held(page, "held_pick", "no pick on queued choice", 10000)
        return page, pick, accepted, held

    def check_repeat_over_stale_hold(self, *, withdraw_hold):
        """An extra press on the same visible hold cannot bypass the queued choice's check after a known withdrawal."""
        page, pick, _, held = self.hold_queued_pick(withdraw_first=True)
        if withdraw_hold:
            self.assertEqual(self.call("POST", f"/api/pins/{held}/drop", {})[0], 200)
            expected = {}
        else:
            newer = verdict_as(self, ALICE, 1, "삭제")
            expected = {held: "보류", newer: "삭제"}
        self.assertIn(f"판정 #{held} 보류", page.inner_text('#doc .pv[data-page="1"]'))
        page.locator(WORD % (1, "채택")).click()
        self.forward(pick)
        settle(page)
        self.assertEqual({pid: pin["verdict"] for pid, pin in self.pins().items()}, expected)
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertIn("판정 저장 실패", page.inner_text("#status"))

    def test_repeat_over_stale_hold_cannot_supersede_an_unseen_verdict(self):
        """The user repeated accept before seeing the third verdict that replaced the hold."""
        self.check_repeat_over_stale_hold(withdraw_hold=False)

    def test_repeat_over_stale_hold_cannot_recreate_a_withdrawn_verdict(self):
        """Both verdicts have been withdrawn, but the user has seen only the first withdrawal."""
        self.check_repeat_over_stale_hold(withdraw_hold=True)

    def repeat_after_newer_verdict(self, *, restore_first, lose_refresh=False):
        """Press accept again after the poll shows delete over the hold, before the previous pick returns."""
        page, pick, accepted, held = self.hold_queued_pick(
            withdraw_first=True, restore_first=restore_first, lose_refresh=lose_refresh
        )
        newer = verdict_as(self, ALICE, 1, "삭제")
        page.evaluate("pollLight()")
        self.assertIn(f"판정 #{newer} 삭제", page.inner_text('#doc .pv[data-page="1"]'))
        page.locator(WORD % (1, "채택")).click()
        expected = {held: "보류", newer: "삭제"}
        if restore_first:
            expected[accepted] = "채택"
        return page, pick, expected

    def check_repeat_over_newer_verdict(self, *, restore_first, lose_refresh=False):
        """The last accept targets the visible delete even if the first accept returned beneath the hold."""
        page, pick, expected = self.repeat_after_newer_verdict(restore_first=restore_first, lose_refresh=lose_refresh)
        self.forward(pick)
        settle(page)
        self.assertEqual({pid: pin["verdict"] for pid, pin in self.pins().items()}, {**expected, 4: "채택"})
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], 4)

    def test_repeat_after_seeing_a_new_verdict_supersedes_it_once_despite_restore(self):
        """The first accept was already restored when the first save refreshed the list."""
        self.check_repeat_over_newer_verdict(restore_first=True)

    def test_repeat_after_lost_refresh_supersedes_a_newly_seen_verdict(self):
        """The poll confirms the newer delete while the first accept remains in Trash."""
        self.check_repeat_over_newer_verdict(restore_first=False, lose_refresh=True)

    def test_repeat_after_lost_refresh_supersedes_a_newly_seen_verdict_despite_restore(self):
        """The poll confirms both the newer delete and the restoration missed by the first refresh."""
        self.check_repeat_over_newer_verdict(restore_first=True, lose_refresh=True)

    def repeat_after_empty_line(self, *, lose_refresh=False):
        """Press accept again after the poll shows both verdicts gone, while the previous pick is still pending."""
        page, pick, _, held = self.hold_queued_pick(withdraw_first=True, lose_refresh=lose_refresh)
        self.assertEqual(self.call("POST", f"/api/pins/{held}/drop", {})[0], 200)
        page.evaluate("pollLight()")
        self.assertIn("판정 없음", page.inner_text('#doc .pv[data-page="1"]'))
        page.locator(WORD % (1, "채택")).click()
        return page, pick

    def check_repeat_over_empty_line(self, *, lose_refresh):
        """An empty line confirmed by the poll lets the user choose accept again."""
        page, pick = self.repeat_after_empty_line(lose_refresh=lose_refresh)
        self.forward(pick)
        settle(page)
        self.assertEqual({pid: pin["verdict"] for pid, pin in self.pins().items()}, {3: "채택"})
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], 3)

    def test_repeat_after_seeing_an_empty_line_saves_once(self):
        """Both withdrawals are visible before the last press."""
        self.check_repeat_over_empty_line(lose_refresh=False)

    def test_repeat_after_lost_refresh_saves_once_on_a_newly_empty_line(self):
        """A later poll confirms both withdrawals before the last press despite the failed refresh."""
        self.check_repeat_over_empty_line(lose_refresh=True)

    def test_repeat_after_seeing_an_empty_line_cannot_replace_an_unseen_verdict(self):
        """The user saw no verdict at the last press, then another window chose delete."""
        page, pick = self.repeat_after_empty_line()
        newer = verdict_as(self, ALICE, 1, "삭제")
        self.forward(pick)
        settle(page)
        self.assertEqual({pid: pin["verdict"] for pid, pin in self.pins().items()}, {newer: "삭제"})
        self.assertIn(f"판정 #{newer} 삭제", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertIn("판정 저장 실패", page.inner_text("#status"))

    def test_repeat_after_an_unconfirmed_empty_line_cannot_save(self):
        """Reconnecting after a press on a cached empty line cannot turn it into a confirmed choice."""
        page, pick, _, held = self.hold_queued_pick(withdraw_first=True)
        self.assertEqual(self.call("POST", f"/api/pins/{held}/drop", {})[0], 200)
        self.assertTrue(page.evaluate("loadPins()"))
        page.route("**/api/meta?light=1*", lambda route: route.abort(), times=2)
        page.evaluate("async () => { await pollLight(); await pollLight(); }")
        self.assertTrue(page.evaluate("loadPins()"))
        self.assertIn("읽어 둔 화면", page.inner_text("body"))
        self.assertIn("판정 없음", page.inner_text('#doc .pv[data-page="1"]'))
        page.locator(WORD % (1, "채택")).click()
        page.evaluate("pollLight()")
        self.forward(pick)
        settle(page)
        self.assertEqual(self.pins(), {})
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))

    def check_refused_conditional_repeat(self, page, pick, expected, unseen):
        """A repeat while the conditional write is pending cannot blindly replace a later verdict on a 429."""
        self.held = []
        self.forward(pick)
        (write,) = self.take_held(page)
        page.locator(WORD % (1, "채택")).click()
        newer = verdict_as(self, ALICE, 1, unseen)
        write.fulfill(status=429, json={"error": "Too many requests"})
        settle(page)
        self.assertEqual({pid: pin["verdict"] for pid, pin in self.pins().items()}, {**expected, newer: unseen})
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))

    def test_refused_conditional_repeat_over_hold_keeps_an_unseen_delete(self):
        """The user saw the same hold at both presses, then a different verdict arrived."""
        page, pick, _, held = self.hold_queued_pick(withdraw_first=True)
        self.check_refused_conditional_repeat(page, pick, {held: "보류"}, "삭제")

    def test_refused_conditional_repeat_over_empty_line_keeps_an_unseen_delete(self):
        """A repeat on an empty line cannot replace the next verdict after a refusal."""
        page, pick = self.repeat_after_empty_line()
        self.check_refused_conditional_repeat(page, pick, {}, "삭제")

    def test_refused_conditional_repeat_after_restore_keeps_an_unseen_hold(self):
        """The latest visible verdict was delete, with the first accept restored beneath it."""
        page, pick, expected = self.repeat_after_newer_verdict(restore_first=True)
        self.check_refused_conditional_repeat(page, pick, expected, "보류")

    def test_queued_accept_cannot_replace_an_accept_restored_then_withdrawn(self):
        """A second withdrawal during the pick wins even though Trash shows the same pin at both ends."""
        page, pick, accepted, held = self.hold_queued_pick(withdraw_first=True)
        for action in ("restore", "drop"):
            self.assertEqual(self.call("POST", f"/api/pins/{accepted}/{action}", {})[0], 200)
            page.evaluate("pollLight()")
            self.assertIn(f"판정 #{held} 보류", page.inner_text('#doc .pv[data-page="1"]'))
        self.forward(pick)
        settle(page)
        self.assertEqual({pid: pin["verdict"] for pid, pin in self.pins().items()}, {held: "보류"})
        self.assertIn(f"판정 #{held} 보류", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertIn("판정 저장 실패", page.inner_text("#status"))

    def check_poll_overtaking_queued_accept(self, *, after_pick):
        """A newer light poll confirming the same two verdicts still lets the queued accept supersede the hold once."""
        if after_pick:
            page, pick, accepted, held = self.hold_queued_pick()
            self.held_list = []
            self.forward(pick)
        else:
            page, first, reply, accepted, held = self.queue_accept_over_hold()
            self.held_list = []
            first.fulfill(**reply)
        (read,) = self.take_held_list(page)
        rows = self.answer(read.request)
        with page.expect_request("**/api/pins/dropped"):
            page.evaluate("pollLight()")
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(held))
        read.fulfill(**rows)
        settle(page)
        pins = self.pins()
        self.assertEqual(len(pins), 3)
        (fresh,) = pins.keys() - {accepted, held}
        self.assertEqual(pins[fresh]["verdict"], "채택")
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], fresh)

    def test_poll_overtaking_the_first_save_refresh_keeps_the_queued_accept(self):
        """The poll confirms both verdicts while the original save waits for its list."""
        self.check_poll_overtaking_queued_accept(after_pick=False)

    def test_poll_overtaking_the_last_check_keeps_the_queued_accept(self):
        """The poll confirms both verdicts while the queued choice waits for its final list."""
        self.check_poll_overtaking_queued_accept(after_pick=True)

    def check_offline_queued_accept(self, *, drop_hold, stale_trash=False):
        """Neither cached list may authorize an accept after one of the two verdicts was withdrawn elsewhere."""
        page, pick, accepted, held = self.hold_queued_pick()
        page.route("**/api/meta?light=1*", lambda route: route.abort(), times=2)
        page.evaluate("async () => { await pollLight(); await pollLight(); }")
        self.assertFalse(page.locator("#conn-lost").evaluate("el => el.hidden"))
        if stale_trash:
            # Only the later Trash read can reveal a withdrawal between the two reads.
            self.held_list = []
            self.forward(pick)
            (read,) = self.take_held_list(page)
            rows = self.answer(read.request)
        dropped, remaining = (held, accepted) if drop_hold else (accepted, held)
        self.assertEqual(self.call("POST", f"/api/pins/{dropped}/drop", {})[0], 200)
        path = "**/api/pins/dropped" if stale_trash else "**/api/pins?all=1"
        page.route(path, lambda route: route.abort(), times=1)
        if stale_trash:
            read.fulfill(**rows)
        else:
            self.forward(pick)
        settle(page)
        self.assertEqual(list(self.pins()), [remaining])

    def test_offline_queued_accept_cannot_recreate_a_withdrawn_accept(self):
        """The cached active list still contains the withdrawn first accept."""
        self.check_offline_queued_accept(drop_hold=False)

    def test_offline_queued_accept_cannot_duplicate_the_current_accept(self):
        """The cached active list still shows the withdrawn hold as current."""
        self.check_offline_queued_accept(drop_hold=True)

    def test_offline_queued_accept_cannot_trust_cached_trash(self):
        """The cached Trash list predates the withdrawal of the newer hold."""
        self.check_offline_queued_accept(drop_hold=True, stale_trash=True)

    def check_failed_final_read(self, path):
        """If the queued accept cannot be verified, say that saving failed both on the page and in the status line."""
        page, pick, accepted, held = self.hold_queued_pick()
        page.route(path, lambda route: route.abort(), times=1)
        self.forward(pick)
        settle(page)
        self.assertEqual(set(self.pins()), {accepted, held})
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertIn("판정 저장 실패", page.inner_text("#status"))

    def test_failed_final_read_of_active_verdicts_reports_the_unsaved_accept(self):
        """A lost active list blocks the queued accept and explains why."""
        self.check_failed_final_read("**/api/pins?all=1")

    def test_failed_final_read_of_trash_reports_the_unsaved_accept(self):
        """A lost Trash list blocks the queued accept and explains why."""
        self.check_failed_final_read("**/api/pins/dropped")

    def test_changed_current_verdict_during_pick_reports_the_unsaved_accept(self):
        """Another window superseded the hold during the pick. Keep its verdict and explain why the accept failed."""
        page, pick, accepted, held = self.hold_queued_pick()
        newer = verdict_as(self, ALICE, 1, "삭제")
        self.forward(pick)
        settle(page)
        self.assertEqual(set(self.pins()), {accepted, held, newer})
        line = page.inner_text('#doc .pv[data-page="1"]')
        self.assertIn(f"판정 #{newer} 삭제", line)
        self.assertIn("판정 저장 실패", line)
        self.assertIn("판정 저장 실패", page.inner_text("#status"))

    def check_queued_accept_during_pick(self, *, drop_hold):
        """A withdrawal seen during the queued pick invalidates the choice to supersede the hold."""
        page, pick, accepted, held = self.hold_queued_pick()
        dropped, remaining = (held, accepted) if drop_hold else (accepted, held)
        self.assertEqual(self.call("POST", f"/api/pins/{dropped}/drop", {})[0], 200)
        self.assertTrue(page.evaluate("loadPins()"))
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(remaining))
        self.forward(pick)
        settle(page)
        self.assertEqual(list(self.pins()), [remaining])

    def test_queued_accept_cannot_duplicate_an_accept_restored_to_current_during_pick(self):
        """The hold disappeared during the pick, leaving the earlier accept current."""
        self.check_queued_accept_during_pick(drop_hold=True)

    def test_queued_accept_cannot_recreate_an_accept_withdrawn_during_pick(self):
        """The earlier accept disappeared during the pick even though the line still shows the same hold."""
        self.check_queued_accept_during_pick(drop_hold=False)

    def test_a_queued_repeat_cannot_replace_two_verdicts_deleted_between_reads(self):
        """A repeat queued while both pins were live cannot save again or claim success after both reach Trash."""
        page, older, saved = self.unanswered_change()
        word = page.locator(WORD % (1, "채택"))
        self.held_list = []
        word.click()
        (rows,) = self.take_held_list(page)
        old = self.answer(rows.request)
        self.assertEqual({p["id"] for p in json.loads(old["body"])}, {older, saved})
        word.click()
        for pid in (older, saved):
            self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {})[0], 200)
        rows.fulfill(**old)
        settle(page)
        self.assertEqual(list(self.pins()), [])
        self.check_unconfirmed(page)

    def test_retry_before_refresh_recovers_the_original_verdict(self):
        """A repeat after losing both answers recovers the first pin and offers to withdraw that pin."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_rate_limited_retry_keeps_the_original_verdict(self):
        """A 429 on a retry says nothing about the missing first answer. The next press recovers that verdict."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (retry,) = self.take_held(page)
        retry.fulfill(status=429, json={"error": "Too many requests"})
        settle(page)
        self.assertIsNone(page.evaluate(LINE, 1)["pin"])
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        word.click()
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def check_no_save_notice(self, page):
        """An unverified replay must claim neither a save nor an undo, on the page or the status line."""
        notices = " ".join(page.locator("#status, .nt-chip").all_text_contents())
        self.assertNotIn("저장됨", notices)
        self.assertNotIn("되돌리기", notices)

    def check_unconfirmed(self, page):
        """A retry that found no live verdict leaves the word unpressed and reports the failure on its line."""
        self.check_no_save_notice(page)
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertIsNone(page.evaluate(LINE, 1)["cancel"])

    def check_withdrawn_replay(self, page, saved):
        """A newly discovered deletion wins. Only another press after seeing Trash can save a new verdict."""
        settle(page)
        self.assertEqual(list(self.pins()), [])
        _, trash = self.call("GET", "/api/pins/dropped")
        self.assertEqual([p["id"] for p in trash["dropped"]], [saved])
        self.check_unconfirmed(page)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        (fresh,) = self.pins().values()
        self.assertNotEqual(fresh["id"], saved)
        self.assertEqual(fresh["verdict"], "채택")
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], fresh["id"])

    def test_retry_after_a_rate_limit_discovers_a_deletion_without_offering_undo(self):
        """A replay after a 429 still names the first pin even if another tab deleted it before the retry."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        word = page.locator(WORD % (1, "채택"))
        page.route("**/api/pin", lambda route: route.fulfill(status=429, json={"error": "Too many requests"}), times=1)
        word.click()
        settle(page)
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        word.click()
        self.check_withdrawn_replay(page, saved)

    def test_a_deletion_before_the_lookup_answer_wins_over_a_lost_write(self):
        """Even the automatic replay-only lookup can answer after the saved pin went to Trash."""
        page = self.on("fig")
        page.evaluate(NO_POLL)
        self.held = []
        page.locator(WORD % (1, "채택")).click()
        (write,) = self.take_held(page)
        self.forward(_Swallowed(write))
        (saved,) = self.pins()
        self.held = []
        write.abort()
        (lookup,) = self.take_held(page)
        reply = self.answer(lookup.request)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        lookup.fulfill(**reply)
        self.check_withdrawn_replay(page, saved)

    def test_a_repeat_queued_before_discovering_a_deletion_cannot_recreate_the_verdict(self):
        """The queued press belongs to the retry, even if Trash is known by the time it runs."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (retry,) = self.take_held(page)
        reply = self.answer(retry.request)
        word.click()
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        retry.fulfill(**reply)
        self.check_withdrawn_replay(page, saved)

    def hold_retry_after_deletion(self, page):
        """Show Trash before the retry, then hold the server's replay while another change intervenes."""
        saved = self.lose_answers(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        self.assertTrue(page.evaluate("loadPins()"))
        self.held = []
        page.locator(WORD % (1, "채택")).click()
        (retry,) = self.take_held(page)
        return saved, retry, self.answer(retry.request)

    def test_a_restored_pin_is_not_duplicated_by_a_retry_that_saw_trash(self):
        """A restore before the replay arrives makes the original pin live again, despite Trash at press time."""
        page = self.on("fig")
        saved, retry, reply = self.hold_retry_after_deletion(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/restore" % saved, {})[0], 200)
        retry.fulfill(**reply)
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_retry_after_restore_and_new_withdrawal_cannot_recreate_the_verdict(self):
        """The retry saw the first withdrawal. A later withdrawal of the same pin wins over the replay."""
        page = self.on("fig")
        saved, retry, reply = self.hold_retry_after_deletion(page)
        for action in ("restore", "drop"):
            self.assertEqual(self.call("POST", f"/api/pins/{saved}/{action}", {})[0], 200)
        retry.fulfill(**reply)
        self.check_withdrawn_replay(page, saved)

    def test_a_failed_trash_read_keeps_the_retry_until_the_pin_is_verified(self):
        """The live rows alone cannot confirm a replay. A later press must still find that same pin."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        page.route("**/api/pins/dropped", lambda route: route.abort(), times=1)
        word = page.locator(WORD % (1, "채택"))
        word.click()
        settle(page)
        self.check_unconfirmed(page)
        word.click()
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_a_retry_that_saw_trash_cannot_save_as_the_next_person(self):
        """An old replay arriving after a change of login must not write a fresh verdict for the new user."""
        page = self.on("fig")
        _, retry, reply = self.hold_retry_after_deletion(page)
        self.WHO = BOB
        page.evaluate("refreshDoc()")
        self.assertEqual(page.evaluate("META.me.login"), BOB["Tailscale-User-Login"])
        retry.fulfill(**reply)
        settle(page)
        self.assertEqual(list(self.pins()), [])
        self.check_no_save_notice(page)

    def delete_after_live_rows(self, page):
        """Hold the real live rows from before the deletion so the subsequent Trash read will disagree."""
        saved = self.lose_answers(page)
        self.held_list = []
        page.locator(WORD % (1, "채택")).click()
        (rows,) = self.take_held_list(page)
        old = self.answer(rows.request)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        return saved, rows, old

    def test_trash_read_after_the_live_rows_rules_out_an_undo_for_a_deleted_verdict(self):
        """A deletion between the two reads puts the pin in both answers. The later Trash entry wins."""
        page = self.on("fig")
        saved, rows, old = self.delete_after_live_rows(page)
        rows.fulfill(**old)
        self.check_withdrawn_replay(page, saved)

    def test_a_superseded_list_cannot_confirm_a_replay_or_forget_its_key(self):
        """A stale live list overtaken by a deletion grants no undo. A retry after restore finds the original."""
        page = self.on("fig")
        saved, rows, old = self.delete_after_live_rows(page)
        self.assertTrue(page.evaluate("loadPins()"))
        rows.fulfill(**old)
        settle(page)
        self.check_unconfirmed(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/restore" % saved, {})[0], 200)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_repeat_queued_during_a_refused_retry_recovers_the_original_verdict(self):
        """A repeat queued before a retry is refused still belongs to the first, unanswered save."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        word = page.locator(WORD % (1, "채택"))
        self.held = []
        word.click()
        (retry,) = self.take_held(page)
        word.click()
        retry.fulfill(status=403, json={"error": "Forbidden"})
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_list_catching_up_during_the_retry_does_not_issue_a_new_key(self):
        """A list refresh while the retry picks its figure cannot turn that retry into another new verdict."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        self.held_pick = []
        page.locator(WORD % (1, "채택")).click()
        (pick,) = self._take_held(page, "held_pick", "no pick on retry", 10000)
        page.evaluate("loadPins()")
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(saved))
        self.forward(pick)
        settle(page)
        self.assertEqual(list(self.pins()), [saved])

    def test_retry_after_a_failed_list_read_recovers_the_saved_verdict(self):
        """Even an acknowledged save can leave its word unpressed if the following list read fails."""
        page = self.on("fig")
        page.evaluate(NO_POLL)
        page.route("**/api/pins?all=1", lambda route: route.abort(), times=1)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        (saved,) = self.pins()
        self.assertIsNone(page.evaluate(LINE, 1)["pin"])
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertEqual(list(self.pins()), [saved])
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)

    def test_changed_word_supersedes_the_uncertain_verdict(self):
        """A different choice before the list refreshes saves a new verdict and makes it current."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        page.locator(WORD % (1, "보류")).click()
        settle(page)
        pins = self.pins()
        current = page.evaluate(LINE, 1)["cancel"]
        self.assertEqual({number: pin["verdict"] for number, pin in pins.items()}, {saved: "채택", current: "보류"})
        self.assertNotEqual(current, saved)

    def test_withdrawn_verdict_is_not_replayed_after_refresh(self):
        """Once the line has shown the saved pin, withdrawing it and choosing again creates a fresh pin."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        self.reload(page)
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], saved)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        self.reload(page)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        (fresh,) = self.pins().values()
        self.assertNotEqual(fresh["id"], saved)
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], fresh["id"])

    def test_verdict_already_in_trash_at_the_first_refresh_can_be_saved_again(self):
        """The line never saw the original pin. Its replay identifies a withdrawn pin, so save a new one."""
        page = self.on("fig")
        saved = self.lose_answers(page)
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % saved, {})[0], 200)
        self.reload(page)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertEqual(len(self.pins()), 1)
        self.assertNotIn(saved, self.pins())
        self.assertEqual(page.evaluate(LINE, 1)["cancel"], next(iter(self.pins())))

    def test_repeat_queued_before_a_document_switch_keeps_its_original_key(self):
        """A second press in the original visit remains a retry if both answers are lost after switching."""
        page = self.on("fig")
        page.evaluate(NO_POLL)
        self.held = []
        page.locator(WORD % (1, "채택")).click()
        (first,) = self.take_held(page)
        page.locator(WORD % (1, "채택")).click()
        page.evaluate('switchDoc("rv")')
        page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'")
        self.forward(_Swallowed(first))
        page.route("**/api/pin", lambda route: route.abort(), times=1)
        first.abort()
        settle(page)
        self.assertEqual([(p["doc"], p["verdict"]) for p in self.pins().values()], [("fig", "채택")])


class RcFixes(VerdictBase):
    """The 0.4.34 RC's test round, the line's logic and reasons: keys and Enter (each item's number in its name's docstring),
    focus that stays on its page, a jump still gliding, queued presses across documents, a verdict taken back while its
    reason is typed, folded drafts, lost answers, conflicts shown whole, rev-guarded replaces, a restored but superseded
    verdict, the card's rival note, Tab around the popover, a card's neighbour, quiet moved undos, names that hold their
    words, the line's own [되돌리기], announced drafts and #N to its card."""

    def setUp(self):
        super().setUp()
        self.edits: list = []  # every POST /api/pins/N/edit body the viewer sent
        self.swallow: set = (
            set()
        )  # request kinds ('pin', 'edit', 'drop') whose next answer is lost after the server wrote
        self.lose: set = set()  # request kinds lost on the network before the server sees them
        self.held_doc: str | None = None  # hold POST /api/pin of this document only (self.held collects them)

    def route(self, route):
        rq = route.request
        path = urlparse(rq.url).path
        kind = (
            "pin"
            if path == "/api/pin"
            else "edit"
            if path.endswith("/edit")
            else "drop"
            if path.endswith("/drop")
            else None
        )
        if rq.method == "POST" and kind:
            if kind == "edit":
                self.edits.append(json.loads(rq.post_data or "{}"))
            if kind == "pin" and self.held_doc and json.loads(rq.post_data or "{}").get("doc") == self.held_doc:
                self.held = self.held or []
                self.held.append(route)
                return None
            if kind in self.lose:
                self.lose.discard(kind)
                return route.abort()
            if kind in self.swallow:
                self.swallow.discard(kind)
                self.forward(_Swallowed(route))
                return route.abort()
        return super().route(route)

    def keyed_open(self, page, n=1, key="1"):
        """Key `key` on page n (the reading page) saves a verdict; Enter opens its reason popover with the focus; the pin's id."""
        before = set(self.pins())
        page.keyboard.press(key)
        page.wait_for_function("n=>OPEN_ALL.length>=n", arg=len(before) + 1)
        settle(page)
        (pid,) = set(self.pins()) - before
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="%d"] .pv-pop .pv-reason' % n)
        return pid

    def saved_reason(self, page, text):
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type(text)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=pid)
        settle(page)
        return pid

    def bob_note(self, pid, note):
        rev = self.pins()[pid]["rev"]
        self.assertEqual(self.call("POST", "/api/pins/%d/edit" % pid, {"note": note, "base_rev": rev}, BOB)[0], 200)

    def test_2_tab_from_the_pdf_area_goes_to_the_reading_line(self):
        """(2) Page 2 read (zoomed, taller than the area), the focus on the PDF area: Tab goes to page 2's line, and the
        pages do not scroll."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.evaluate("searchToPage()")
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)

    def test_3_a_key_while_a_jump_glides_is_not_taken(self):
        """(3) A smooth jump from page 1 to page 2 under way: 2 is not taken (nothing saved, the status line says why);
        once the pages rest, 2 saves 보류 on page 2. The glide is held open while 2 is pressed (GLIDE_HELD)."""
        page = self.on("fig", clock=clock_now())
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        at = page.evaluate("LAST_SCROLL_AT")
        clock_still(page)  # the hand's last touch (none: the page's start) over a second ago when the scroll begins
        page.evaluate(GLIDE_HELD)
        until(page, "LAST_SCROLL_AT > %r" % at)  # the viewer has seen the glide's first scroll
        self.assertTrue(page.evaluate("isAutoScrolling()"))
        page.keyboard.press("2")
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.title==='쪽으로 가는 중이라 판정 키를 받지 않았습니다')"))
        glide_let_go(page)
        self.assertFalse(page.evaluate("isAutoScrolling()"))
        settle(page)
        self.assertEqual(self.pins(), {})  # after settle(): a save the 2 had started would have answered
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pin,) = self.pins().values()
        self.assertEqual((pin["verdict"], page.evaluate(LINE, 2)["pin"]), ("보류", str(pin["id"])))

    def test_4_a_press_queued_on_one_document_is_saved_after_a_switch_away_and_back(self):
        """(4) 채택 on the figure's page 1 held; 보류 pressed meanwhile (queued); the PDF opened and the figure again; then
        the held save answers: 채택 and then 보류 are both saved on the figure, 보류 current - nothing dropped silently."""
        page = self.on("fig")
        self.held_doc = "fig"
        page.locator(WORD % (1, "채택")).click()
        for _ in range(200):
            if self.held:
                break
            page.wait_for_timeout(25)
        page.locator(WORD % (1, "보류")).click()
        self.assertEqual(page.evaluate("()=>[...NEXT_PRESS.values()].map(x=>x.key)"), ["보류"])
        page.evaluate("k=>switchDoc(k)", "rv")
        page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'")
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function(
            "DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#doc .pv[data-page=\"1\"]')"
        )
        self.held_doc = None
        self.release()
        page.wait_for_function("()=>OPEN_ALL.filter(p=>p.doc==='fig').length===2&&SAVING_LINES.size===0", timeout=10000)
        settle(page)
        got = sorted((p["id"], p["verdict"]) for p in self.pins().values())
        self.assertEqual([v for _, v in got], ["채택", "보류"])
        self.assertEqual(page.evaluate(LINE, 1)["pin"], str(got[1][0]))

    def test_5_a_verdict_taken_back_elsewhere_keeps_the_reason_and_the_keys_typed_after(self):
        """(5) A reason being typed when the verdict is taken back in another tab: after the list is read the popover goes,
        the text is the page's draft ('초안 있음'), the status line says so, the focus is on the mark, and a 2 typed on
        makes no verdict; the next verdict saved there takes the draft."""
        page = self.on("fig")
        pid = self.keyed_open(page)
        page.keyboard.type("33개 건물에서 손해")
        self.assertEqual(self.call("POST", "/api/pins/%d/drop" % pid, {})[0], 200)
        self.reload(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "33개 건물에서 손해"})
        self.assertTrue(
            page.evaluate(
                "id=>LINE.some(n=>n.title==='판정 #'+id+'이 다른 곳에서 거둬졌습니다 · 쓰던 이유는 이 쪽의 초안으로 남겼습니다')",
                pid,
            )
        )
        self.assertEqual(page.evaluate("()=>document.activeElement.textContent"), "초안 있음")
        page.keyboard.press("2")
        settle(page)
        self.assertEqual(self.pins(), {})
        page.mouse.move(1, 1)
        page.mouse.down()
        page.mouse.up()
        two = self.press_page(page, 1, "보류")
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % two: "33개 건물에서 손해"})

    def test_6_a_folded_draft_stays_folded_after_a_reload_and_is_never_written_by_moving_on(self):
        """(6) A draft folded with [접기], then a reload: the popover does not open - the line says '초안 있음' - and reading
        another page and back sends nothing."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("접어 둔 이유")
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').click()
        settle(page)
        page.on("dialog", lambda d: d.accept())
        page.reload()
        page.wait_for_function(booted(1), timeout=20000)
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("DOC==='fig'&&META&&META.doc==='fig'&&document.querySelector('#p1')")
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.locator('#doc .pv[data-page="1"] button.pv-draft').inner_text(), "초안 있음")
        self.assertTrue(
            page.evaluate("()=>LINE.some(n=>n.title==='저장 안 된 이유 초안 1건 · 줄의 [초안 있음]이 엽니다')")
        )
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.evaluate(SCROLL, [1, "top"])
        settle(page)
        self.assertEqual(self.edits, [])
        self.assertEqual(self.pins()[pid]["note"], "")

    def test_7_a_clear_whose_answer_was_lost_is_done_on_retry(self):
        """(7) [지우기] written but its answer lost: [다시 시도] reads the note, finds it empty and calls the clear done - no
        false conflict, and no [그 위에 쓰기] that would bring the reason back."""
        page = self.on("fig")
        pid = self.saved_reason(page, "지울 이유")
        open_reason(page, 1)
        self.swallow.add("edit")
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-clear"]').click()
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('이유 지우기 실패'))")
        settle(page)
        self.assertEqual(self.pins()[pid]["note"], "")
        page.locator("#status [data-act=notice-act]").filter(has_text="다시 시도").click()
        page.wait_for_function("id=>!document.querySelector('#doc .pv-pop')", arg=pid)
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertFalse(page.evaluate("()=>LINE.some(n=>n.title.startsWith('이유 저장 안 함'))"))
        self.assertTrue(page.evaluate("id=>LINE.some(n=>n.title==='판정 #'+id+' 채택 이유 지움')", pid))

    def test_8_9_20_a_conflict_shows_the_whole_note_and_a_replace_keeps_its_rev(self):
        """(8, 20) The saved reason changed while Bob writes a two-line note: Enter shows his whole note (both lines) and the
        line shows his note too. (9) He then empties it; [그 위에 쓰기] writes the text as the whole note against the rev it
        read - never an append - and a 409 meanwhile shows the newer note again."""
        page = self.on("fig")
        pid = self.saved_reason(page, "처음 이유")
        open_reason(page, 1)
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("내 이유")
        self.bob_note(pid, "에이전트 메모\n에이전트 덧붙임 2")
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop-cf')
        settle(page)
        box = page.locator('#doc .pv[data-page="1"] .pv-pop-cf-note').inner_text()
        self.assertIn("에이전트 덧붙임 2", box)
        self.assertEqual(page.locator('#doc .pv[data-page="1"] .pv-note').inner_text(), "에이전트 메모")
        self.bob_note(pid, "")
        self.edits = []
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-reapply"]').click()  # read: his two lines; now empty
        page.wait_for_function(
            "()=>document.querySelector('#doc .pv-pop-cf-note')&&document.querySelector('#doc .pv-pop-cf-note').textContent==='(빈 메모)'"
        )
        self.assertEqual(self.pins()[pid]["note"], "")
        self.assertTrue(all("note_append" not in b for b in self.edits), self.edits)
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-reapply"]').click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='내 이유')", arg=pid)
        self.assertEqual(self.pins()[pid]["note"], "내 이유")
        self.assertTrue(all("note_append" not in b and "base_rev" in b for b in self.edits), self.edits)

    def test_9_a_new_reason_reads_the_note_before_it_writes(self):
        """(9) A new reason for a verdict whose note Bob had written and then emptied - the list still holding his note: the
        write reads the pin first and puts the reason into the empty note, with no '(추가 hh:mm)' stamp."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        self.bob_note(pid, "밥의 메모")
        self.reload(page)
        self.bob_note(pid, "")
        page.evaluate("p=>openReason(p,true)", 1)
        page.wait_for_selector('#doc .pv[data-page="1"] .pv-pop .pv-reason')
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("새 이유")
        page.evaluate(
            "()=>{REASON_SESSION.base=''; REASON_SESSION.mode='add'; REASON_SESSION.rev=-1;}"
        )  # a new reason, as the list read it
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='새 이유')", arg=pid)
        self.assertEqual(self.pins()[pid]["note"], "새 이유")

    def test_10_a_restored_verdict_superseded_meanwhile_says_so_and_opens_no_popover(self):
        """(10) Alice's 채택 with a reason being typed, taken back; Bob then saves 보류 there; her [되돌리기] restores 채택, but
        the status line says Bob's #N 보류 is current and no popover opens over his line."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("취소 뒤 되살릴 이유")
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        b = verdict_as(self, BOB, 1, "보류")
        self.reload(page)
        page.locator("#status [data-act=notice-act]").filter(has_text="되돌리기").first.click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertTrue(
            page.evaluate(
                "([a,b])=>LINE.some(n=>n.title==='판정 #'+a+' 채택 되살림 · 지금 판정은 Bob Park의 #'+b+' 보류')",
                [a, b],
            )
        )

    def test_11_the_cards_edit_shows_a_rival_note_and_needs_an_explicit_overwrite(self):
        """(11) A verdict card's edit with a changed note; meanwhile an agent adds to the note: [저장] writes nothing - the
        banner shows the note now, the agent's line included - and a second [저장] neither; [내 메모로 덮어쓰기] does."""
        page = self.on("fig")
        pid = self.saved_reason(page, "처음")
        page.evaluate("id=>openEdit(id)", pid)
        page.wait_for_selector(".pin.editing .e-note")
        page.fill(".pin.editing .e-note", "카드에서 고친 메모")
        code, _ = self.call("POST", "/api/pins/%d/edit" % pid, {"note_append": "에이전트 덧붙임"}, AGENT)
        self.assertEqual(code, 200)
        theirs = self.pins()[pid]["note"]
        for _ in range(2):
            page.evaluate("saveEdit()")
            settle(page)
            self.assertEqual(self.pins()[pid]["note"], theirs)
        self.assertIn(
            "에이전트 덧붙임", page.evaluate("()=>[...BANNERS.values()].map(n=>n.title+' — '+n.desc).join('\\n')")
        )
        page.locator("[data-act=notice-act]").filter(has_text="내 메모로 덮어쓰기").click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='카드에서 고친 메모')", arg=pid)

    def test_12_tab_past_the_popover_comes_back_to_its_line(self):
        """(12) Tab from the popover's last control goes to its line's first control, not the next page's line; the
        popover stays open with its draft."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("탭 순서")
        page.evaluate(END_CHIPS)  # no save chip in the row: the next stop after the popover is the next page's line
        settle(page)
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-save"]').focus()
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pin-ref"])
        self.assertEqual(page.evaluate(POP, 1)["value"], "탭 순서")

    def test_13_a_cards_delete_by_keyboard_hands_the_focus_to_its_neighbour(self):
        """(13) Two verdict cards; [지우기] pressed with the keyboard on one: the focus goes to the other card's number."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        b = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        page.focus('.pin.card[data-id="%d"] [data-act="drop"]' % a)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        self.assertEqual(page.evaluate("()=>Number(document.activeElement.closest('.pin').dataset.id)"), b)

    def test_14_a_moved_undo_is_not_read_out_again(self):
        """(14) A second save while the first's chip stands: the first's undo moves to the status line quietly - the line's
        live text never says the first save again - and the news says the second."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        b = self.press_page(page, 2, "보류")
        self.assertNotIn("#%d" % a, page.evaluate("document.querySelector('#status .st-sr').textContent"))
        self.assertIn("#%d" % b, page.evaluate("document.querySelector('#sr-news').textContent"))

    def test_a_lost_page_verdict_does_not_take_credit_for_another_identical_press(self):
        """An independent write on this page belongs to someone else's press, even under the same login."""
        page = self.on("fig")

        def lose_press(route):
            """Write the same verdict under an independent request key and drop the viewer's press."""
            body = {**route.request.post_data_json, "idem": "another-press-12345"}
            self.assertEqual(self.call("POST", "/api/pin", body)[0], 200)
            route.abort()

        page.route("**/api/pin", lose_press, times=1)
        page.locator(WORD % (1, "채택")).click()
        settle(page)
        self.assertIn("판정 저장 실패", page.inner_text('#doc .pv[data-page="1"]'))
        self.assertEqual(page.locator(".nt-chip").count(), 0)
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["채택"])

    def test_15_a_verdict_whose_answer_was_lost_is_a_save_not_a_failure(self):
        """(15) The page line's verdict written but its answer lost: the key identifies the verdict - no
        '판정 저장 실패', one pin, its save chip - so a second press is not needed and makes no duplicate."""
        page = self.on("fig")
        self.swallow.add("pin")
        page.locator(WORD % (1, "채택")).click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["채택"])
        self.assertFalse(page.evaluate("()=>LINE.some(n=>n.title.startsWith('판정 저장 실패'))"))
        self.assertEqual(page.evaluate(PRESSED, 1), ["true", "false", "false"])

    def test_15_a_composer_verdict_whose_answer_was_lost_is_a_save(self):
        """(15) The composer's 채택 written but its answer lost: no failure banner and no [다시 저장] to duplicate it."""
        page = self.on("ms")
        self.open_composer(page)
        self.swallow.add("pin")
        page.locator('#c-verdict-row button[data-key="채택"]').click()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual(len(self.pins()), 1)
        self.assertFalse(page.evaluate("()=>[...BANNERS.values()].some(n=>n.save)"))

    def test_16_a_cancel_whose_answer_was_lost_is_done_and_not_reported_as_someone_elses(self):
        """(16) [판정 취소] written but its answer lost: the take-back is said as done (no '판정 취소 실패' left), and the next
        list does not say someone deleted it. A name's particle follows its sound."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        self.swallow.add("drop")
        page.locator(CANCEL % 1).click()
        page.wait_for_function("id=>LINE.some(n=>n.title.startsWith('판정 #'+id+' 채택 취소'))", arg=a)
        self.reload(page)
        titles = [n["title"] for n in page.evaluate(STATUS)]
        self.assertFalse([t for t in titles if t.startswith("판정 취소 실패") or "삭제함" in t], titles)
        self.assertEqual(
            page.evaluate(
                "()=>['Bob','Alice','Agent B','Team L','김민수','박준','Kim 2'].map(n=>josaName(n,'이','가'))"
            ),
            ["이", "가", "가", "이", "가", "이", "가"],
        )

    def test_17_18_19_while_saving_and_the_names(self):
        """(17) While a reason is being written there is no inert [접기], and every aria-describedby in the lines points at
        something. (18) The draft mark's and [판정 취소]'s names hold their words. (19) A keyboard take-back leaves the focus
        on the line's own [되돌리기], which brings the verdict back."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("쓰는 중")
        page.evaluate(
            "()=>{const f=document.querySelector('#doc .pv-reason'); REASON_SESSION.writing=new Promise(()=>{}); refillLine(1);}"
        )
        self.assertEqual(page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]').count(), 0)
        dangling = """()=>[...document.querySelectorAll('#doc .pv [aria-describedby]')].flatMap(e=>e.getAttribute('aria-describedby').split(' ')).filter(id=>!document.getElementById(id))"""
        self.assertEqual(page.evaluate(dangling), [])
        page.evaluate("()=>{REASON_SESSION.writing=null; foldReason();}")
        settle(page)
        self.assertTrue(
            page.locator('#doc .pv[data-page="1"] button.pv-draft').get_attribute("aria-label").startswith("초안 있음")
        )
        self.assertIn("판정 취소", page.locator(CANCEL % 1).get_attribute("aria-label"))
        page.focus(CANCEL % 1)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-undo"])
        wait_out_double_press(page)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id)", arg=a)

    def test_19_the_line_number_by_keyboard_goes_to_its_card(self):
        """(19) Enter on the line's #N moves the focus to that pin's card."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        page.focus('#doc .pv[data-page="1"] .pv-ref')
        page.keyboard.press("Enter")
        page.wait_for_function(
            "id=>{const a=document.activeElement; return !!a&&!!a.closest&&!!a.closest('.pin[data-id=\"'+id+'\"]');}",
            arg=a,
        )


# The network's latency: every request the page makes to /api/ waits `ms` before it goes (the fast typist's 150ms server).
SLOW_API = """ms=>{const f=window.fetch; window.fetch=function(u,o){const p=typeof u==='string'?u:u.url;
  if(/\\/api\\//.test(p))return new Promise(r=>setTimeout(r,ms)).then(()=>f.call(this,u,o)); return f.call(this,u,o);};}"""


class RcRound2(VerdictBase):
    """The RC's second test round: a fast typist's key and Enter while the save is out, focus left on a page scrolled out
    of view, Tab from the pages after a press, a key take-back's focus, Shift+Tab around the popover, no description
    while writing, and a retried reason's failure that goes."""

    def setUp(self):
        super().setUp()
        self.swallow: set = set()  # request kinds ('edit') whose next answer is lost after the server wrote
        self.held_edit: list | None = None  # POST /api/pins/N/edit held unanswered while not None

    def route(self, route):
        rq = route.request
        path = urlparse(rq.url).path
        if rq.method == "POST" and path.endswith("/edit") and "edit" in self.swallow:
            self.swallow.discard("edit")
            self.forward(_Swallowed(route))
            return route.abort()
        if rq.method == "POST" and path.endswith("/edit") and self.held_edit is not None:
            self.held_edit.append(route)
            return None
        return super().route(route)

    def drop_all(self):
        for pid in list(self.pins()):
            self.call("POST", "/api/pins/%d/drop" % pid, {})

    def test_a_key_then_enter_while_the_save_is_out_writes_the_text_on_that_verdict(self):
        """(P1-A, the testers' matrix) No latency and 150ms on every request; 1, Enter 30-600ms later, the text typed 50ms a
        key and Enter: one 채택 verdict whose note is the text - an Enter while the save was out opened the popover bound to
        that verdict, a save landing while it was typed in kept its focus, and no digit typed after Enter was a verdict key."""
        for lat in (0, 150):
            for gap in (30, 80, 150, 300, 600):
                for text in ("값이 튐", "12월 값이 튐"):
                    with self.subTest(lat=lat, gap=gap, text=text):
                        self.drop_all()
                        page = self.on("fig")
                        page.evaluate(SLOW_API, lat)
                        page.keyboard.press("1")
                        page.wait_for_timeout(gap)
                        page.keyboard.press("Enter")
                        page.keyboard.type(text, delay=50)
                        page.keyboard.press("Enter")
                        page.wait_for_function("t=>OPEN_ALL.some(p=>p.note===t)", arg=text, timeout=10000)
                        settle(page)
                        self.assertEqual([(p["verdict"], p["note"]) for p in self.pins().values()], [("채택", text)])
                        page.context.close()

    def test_a_held_save_keeps_the_text_and_a_failed_one_leaves_it_as_the_pages_draft(self):
        """(P1-A) 1 with its save held, Enter, '3번 패널' typed: the popover waits for the verdict's number with the text;
        released, it is that verdict's draft. A save that fails meanwhile - held while the text is typed, then lost on the
        network - leaves the text as the page's draft."""
        page = self.on("fig")
        self.held = []
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("3번 패널")
        self.assertEqual(page.evaluate(POP, 1)["value"], "3번 패널")
        self.assertEqual(page.evaluate(POP, 1)["to"], "채택 판정 이유 · 판정 저장 중")
        self.release()
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        (pid,) = self.pins()
        self.assertEqual(page.evaluate(DRAFTS), {"fig:%d" % pid: "3번 패널"})
        self.assertEqual((page.evaluate(POP, 1)["value"], page.evaluate(POP, 1)["focused"]), ("3번 패널", True))
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        settle(page)
        self.drop_all()
        self.reload(page)
        page.locator(WORD % (1, "보류")).focus()
        page.keyboard.press("Escape")
        page.evaluate("searchToPage()")
        # Held, not lost at once: a save that fails while the text is still being typed closes the popover there, as it
        # should, and what is typed after that goes into no field (#352: under load the failure came mid-text).
        self.held = []
        page.keyboard.press("2")
        page.keyboard.press("Enter")
        page.keyboard.type("실패해도 남는 이유")
        self.assertEqual(page.evaluate(POP, 1)["value"], "실패해도 남는 이유")
        for route in self.take_held(page):
            route.abort()
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('판정 저장 실패'))", timeout=10000)
        settle(page)
        self.assertEqual(page.evaluate(DRAFTS).get("fig:p1"), "실패해도 남는 이유")

    def test_focus_on_a_page_scrolled_out_of_view_goes_to_the_pages(self):
        """(P1-B) A reason saved on page 1 leaves the focus on its pencil; the pages scroll to page 2 (tall, zoomed): the
        focus goes to the PDF area, and Enter opens page 2's reason - typed text goes to page 2, page 1's note stays."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        a = self.press_page(page, 1, "채택")
        b = self.press_page(page, 2, "보류")
        page.evaluate(SCROLL, [1, "top"])
        settle(page)
        open_reason(page, 1)
        page.keyboard.type("1쪽 이유")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=a)
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Enter")
        page.wait_for_selector('#doc .pv[data-page="2"] .pv-pop .pv-reason')
        page.keyboard.type("2쪽 이유")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=b)
        settle(page)
        self.assertEqual((self.pins()[a]["note"], self.pins()[b]["note"]), ("1쪽 이유", "2쪽 이유"))

    def test_enter_on_an_off_screen_lines_control_before_the_focus_moved_acts_on_the_reading_page(self):
        """(P1-B, the race) The focus on page 1's pencil, the pages scrolled to page 2 and Enter at once (before a frame):
        page 1's reason does not open off-screen - page 2's does."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        a = self.press_page(page, 1, "채택")
        self.press_page(page, 2, "보류")
        page.evaluate(SCROLL, [1, "top"])
        settle(page)
        open_reason(page, 1)
        page.keyboard.type("원래 이유")
        page.keyboard.press("Enter")
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=a)
        settle(page)
        page.evaluate(
            """([n])=>{const L=document.querySelector('#left'),lr=L.getBoundingClientRect(),r=document.getElementById('p'+n).getBoundingClientRect(); L.scrollTop+=r.top-lr.top;
              document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));}""",
            [2],
        )
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertIsNotNone(page.evaluate(POP, 2))
        self.assertEqual(self.pins()[a]["note"], "원래 이유")

    def test_after_wheeling_away_a_key_and_enter_write_on_the_reading_page(self):
        """(P1-B, the testers' V1 and V2) Page 1's reason saved with the mouse leaves the focus on its pencil; the wheel takes
        the pages to page 2. Enter there opens no popover off-screen (page 2 has no verdict); 1 then Enter 30ms later saves
        채택 on page 2 and writes the text typed next as its reason - page 1's note stays."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [1, "top"])
        settle(page)
        a = self.press_page(page, 1, "채택")
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-open"]').click()
        page.keyboard.type("원래 이유 (A쪽)")
        page.locator('#doc .pv[data-page="1"] [data-act="pv-reason-save"]').click()
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note)", arg=a)
        settle(page)
        page.locator('#doc .pv[data-page="1"] .pv-note').focus()
        box = page.locator("#left").bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        for _ in range(80):
            if page.evaluate("pageUnderReadingLine()") == 2:
                break
            page.mouse.wheel(0, 300)
            page.wait_for_timeout(60)
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(page.evaluate("()=>document.querySelectorAll('#doc .pv-pop').length"), 0)
        page.keyboard.press("1")
        page.wait_for_timeout(30)
        page.keyboard.press("Enter")
        page.keyboard.type("B쪽에 쓰려던 이유", delay=40)
        page.keyboard.press("Enter")
        page.wait_for_function("()=>OPEN_ALL.some(p=>p.note==='B쪽에 쓰려던 이유')", timeout=10000)
        settle(page)
        got = {p["id"]: (p["verdict"], p["note"]) for p in self.pins().values()}
        self.assertEqual(got.pop(a), ("채택", "원래 이유 (A쪽)"))
        self.assertEqual(list(got.values()), [("채택", "B쪽에 쓰려던 이유")])

    def test_tab_from_the_pages_goes_to_the_reading_line(self):
        """(1) Page 2 zoomed and read; a press on the page, a press on the margin beside it and the focus sent off a line
        scrolled away each leave the focus on the PDF area or on nothing: Tab goes to page 2's line, without scrolling."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        self.press_page(page, 1, "채택")
        self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)

        def at_two():
            page.evaluate(SCROLL, [2, "top"])
            settle(page)
            page.evaluate("document.activeElement&&document.activeElement.blur()")
            return page.locator("#p2").bounding_box()

        def press_page():
            box = at_two()
            page.mouse.click(box["x"] + 20, box["y"] + 60)

        def press_margin():
            box, left = at_two(), page.locator("#left").bounding_box()
            page.mouse.click((left["x"] + box["x"]) / 2, box["y"] + 60)

        def scrolled_away():
            page.evaluate(SCROLL, [1, "top"])
            settle(page)
            page.locator('#doc .pv[data-page="1"] [data-key="채택"]').focus()
            page.evaluate(SCROLL, [2, "top"])

        for name, enter in (
            ("page", press_page),
            ("margin", press_margin),
            ("away", scrolled_away),
        ):
            with self.subTest(entry=name):
                enter()
                settle(page)
                top = page.evaluate("document.querySelector('#left').scrollTop")
                self.assertIn(
                    page.evaluate("document.activeElement.id||document.activeElement.tagName"), ("BODY", "left")
                )
                page.keyboard.press("Tab")
                self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
                self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)

    def test_a_key_take_back_leaves_the_focus_on_the_lines_undo(self):
        """(3) 1 saves 채택; 1 again takes it back - the focus is on the line's [되돌리기], and Enter there restores it."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        wait_out_double_press(page)
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-undo"])
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===1")

    def test_a_cards_delete_by_keyboard_keeps_the_focus_on_its_neighbour_after_the_list_is_read(self):
        """(4) A verdict card's [지우기] by keyboard: the focus is on the other card's number, also after the list is read
        again."""
        page = self.on("fig")
        a = self.press_page(page, 1, "채택")
        b = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        page.focus('.pin.card[data-id="%d"] [data-act="drop"]' % a)
        page.keyboard.press("Enter")
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a)
        settle(page)
        self.reload(page)
        self.assertEqual(
            page.evaluate("()=>{const p=document.activeElement.closest('.pin'); return p?Number(p.dataset.id):null;}"),
            b,
        )

    def test_shift_tab_keeps_to_the_line_and_its_popover(self):
        """(5) The popover open on page 2 (read): Shift+Tab from the line's first control goes to the popover's last, not
        the previous page; the popover stays with its draft."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        self.press_page(page, 2, "보류")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.evaluate(END_CHIPS)
        open_reason(page, 2)
        page.keyboard.type("뒤로 탭")
        page.focus('#doc .pv[data-page="2"] .pv-ref')
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(FOCUS_AT), [2, "pv-reason-save"])
        self.assertEqual(page.evaluate(POP, 2)["value"], "뒤로 탭")

    def test_no_description_while_writing_and_a_retried_reason_clears_its_failure(self):
        """(6) While a reason is written (its write held) its field and group point at no description. (7) A reason whose
        answer was lost, added and then edited: [다시 시도] finds it written - its failure goes, none is left beside the
        success."""
        page = self.on("fig")
        pid = self.press_page(page, 1, "채택")
        open_reason(page, 1)
        page.keyboard.type("쓰는 중")
        self.held_edit = []
        page.keyboard.press("Enter")
        page.wait_for_function("()=>REASON_SESSION&&!!REASON_SESSION.writing")
        described = "()=>[...document.querySelectorAll('#doc .pv-pop,#doc .pv-pop .pv-reason')].map(e=>e.getAttribute('aria-describedby'))"
        self.assertEqual(page.evaluate(described), [None, None])
        held, self.held_edit = self.held_edit, None
        for r in held:
            self.forward(r)
        page.wait_for_function("id=>OPEN_ALL.some(p=>p.id===id&&p.note==='쓰는 중')", arg=pid)
        settle(page)
        failed = "()=>LINE.some(n=>n.title.startsWith('이유 저장 실패'))"
        two = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        for text, opener in (("잃은 답", None), ("고친 답", '#doc .pv[data-page="2"] .pv-note')):
            with self.subTest(text=text):
                if opener:
                    page.locator(opener).click()
                else:
                    open_reason(page, 2)
                field = page.locator('#doc .pv[data-page="2"] .pv-reason')
                field.fill(text)
                self.swallow.add("edit")
                field.press("Enter")
                page.wait_for_function(failed)
                settle(page)
                self.assertEqual(self.pins()[two]["note"], text)
                page.locator("#status [data-act=notice-act]").filter(has_text="다시 시도").click()
                page.wait_for_function("()=>!document.querySelector('#doc .pv-pop')")
                settle(page)
                self.assertFalse(page.evaluate(failed))
                self.assertEqual(self.pins()[two]["note"], text)


class RcRound3(VerdictBase):
    """The RC's third round: a pending verdict's failed save guards the keys typed on, a popover moved away from while its
    verdict's save is out is written when it answers, the focus leaves the page the reading page left, a digit take-back
    from outside the line, Tab into the pages from the section strip, and Esc on the popover's buttons."""

    def take_held(self, page, timeout_ms=10000):
        """The held POST /api/pin routes, once the save has sent one (its pick comes first); stops holding."""
        waited = 0
        while not self.held:
            if waited >= timeout_ms:
                self.fail("the save never sent its pin")
            page.wait_for_timeout(20)
            waited += 20
        held, self.held = self.held, None
        return held

    def release_held(self, page):
        """Answer the held POST /api/pin once it is sent, and stop holding."""
        for r in self.take_held(page):
            self.forward(r)

    def fail_held(self, page):
        """Lose the held POST /api/pin on the network once it is sent, and stop holding."""
        held = self.take_held(page)
        for r in held:
            r.abort()

    def wait_note(self, page, pid_note, timeout_ms=10000):
        """Waits until the server holds one pin whose note is pid_note; that pin."""
        waited = 0
        while waited < timeout_ms:
            got = [p for p in self.pins().values() if p.get("note") == pid_note]
            if got:
                return got[0]
            page.wait_for_timeout(50)
            waited += 50
        self.fail("no pin with the note %r: %r" % (pid_note, self.pins()))

    def test_a_failed_pending_save_guards_the_keys_typed_on(self):
        """(1) 1, Enter, '이유' typed while the save is out; the save fails: the text is page 1's draft, the focus is on its
        '초안 있음', and a 2 typed on is not a verdict key (said)."""
        page = self.on("fig")
        self.held = []
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("이유")
        self.fail_held(page)
        page.wait_for_function("()=>LINE.some(n=>n.title.startsWith('판정 저장 실패 · 쓰던 이유는'))", timeout=10000)
        settle(page)
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "이유"})
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        page.keyboard.press("2")
        settle(page)
        self.assertEqual(self.pins(), {})
        self.assertTrue(
            page.evaluate("()=>LINE.some(n=>n.title.startsWith('이유 칸이 닫혀 숫자를 판정으로 받지 않았습니다'))")
        )

    def test_a_failed_pending_save_leaves_a_focus_elsewhere_where_it_is(self):
        """(1) The same with the focus moved to the section strip's page button before the save fails: it stays there and the
        keys are not guarded."""
        page = self.on("fig")
        self.held = []
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===1")
        page.keyboard.press("Enter")
        page.keyboard.type("이유")
        page.focus("#section-page")
        self.fail_held(page)
        page.wait_for_function("()=>SAVING_LINES.size===0", timeout=10000)
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "section-page")
        self.assertFalse(page.evaluate("KEY_GUARD"))
        self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "이유"})

    def test_a_pending_reason_moved_away_from_is_written_when_its_save_answers(self):
        """(2) 1, Enter, the text and Enter while the save is held; the person moves on - to page 2, or to another document -
        before it answers: the popover closes with the text kept as page 1's draft, and once the save answers the text is
        that verdict's note. Failing instead, the draft stays and the status line says so."""
        for away, ok in (("page", True), ("doc", True), ("page", False)):
            with self.subTest(away=away, ok=ok):
                for pid in list(self.pins()):
                    self.call("POST", "/api/pins/%d/drop" % pid, {})
                page = self.on("fig")
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                settle(page)
                page.evaluate(SCROLL, [1, "top"])
                settle(page)
                self.held = []
                page.keyboard.press("1")
                page.wait_for_function("SAVING_LINES.size===1")
                page.keyboard.press("Enter")
                page.keyboard.type("옮긴 뒤 이유")
                page.keyboard.press("Enter")
                if away == "page":
                    page.evaluate(SCROLL, [2, "top"])
                else:
                    page.evaluate("switchDoc('rv')")
                    page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'")
                page.wait_for_function(
                    "()=>!REASON_SESSION&&!document.querySelector('#doc .pv-pop')"
                )  # the save is held: no settle
                self.assertEqual(page.evaluate("()=>document.querySelectorAll('#doc .pv-pop').length"), 0)
                self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "옮긴 뒤 이유"})
                if ok:
                    self.release_held(page)
                    pin = self.wait_note(page, "옮긴 뒤 이유")
                    self.assertEqual((pin["verdict"], len(self.pins())), ("채택", 1))
                    page.wait_for_function(
                        "()=>!Object.keys(JSON.parse(sessionStorage.getItem(Object.keys(sessionStorage).find(k=>k.startsWith('limnReason:')))||'{}').d||{}).length"
                    )
                else:
                    self.fail_held(page)
                    page.wait_for_function(
                        "()=>LINE.some(n=>n.title.startsWith('판정 저장 실패 · 쓰던 이유는'))", timeout=10000
                    )
                    settle(page)
                    self.assertEqual(self.pins(), {})
                    self.assertEqual(page.evaluate(DRAFTS), {"fig:p1": "옮긴 뒤 이유"})
                page.context.close()

    def test_the_focus_leaves_the_page_the_reading_page_left_even_in_view(self):
        """(3) Page 1's word focused; the pages scroll just past its end, so page 2 is read while page 1's line still shows:
        the focus goes to the PDF area, and Space - also when read before that frame - presses nothing on page 1."""
        past = """([space])=>{const L=document.querySelector('#left'),lr=L.getBoundingClientRect(),r=document.getElementById('p2').getBoundingClientRect();
          L.scrollTop+=r.top-lr.top-readingDepth(L)+12; const b=document.querySelector('#doc .pv[data-page="1"]').getBoundingClientRect();
          if(space){const t=document.activeElement; for(const k of ['keydown','keyup'])t.dispatchEvent(new KeyboardEvent(k,{key:' ',code:'Space',bubbles:true,cancelable:true}));}
          return [b.bottom>lr.top&&b.top<lr.bottom, pageUnderReadingLine()];}"""
        a = 0
        for race in (False, True):
            with self.subTest(race=race):
                page = self.on("fig")
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                settle(page)
                page.evaluate(SCROLL, [1, "top"])
                settle(page)
                a = a or self.press_page(page, 1, "채택")
                page.evaluate(END_CHIPS)
                page.evaluate(SCROLL, [1, "top"])
                settle(page)
                page.evaluate(
                    """()=>document.querySelector('#doc .pv[data-page="1"] [data-key="채택"]').focus({preventScroll:true})"""
                )
                settle(page)
                self.assertEqual(page.evaluate("READING_LINE_PAGE"), 1)
                self.assertEqual(page.evaluate(past, [race]), [True, 2])
                settle(page)
                self.assertEqual(page.evaluate("document.activeElement.id"), "left")
                page.keyboard.press(" ")
                settle(page)
                self.assertEqual([p["id"] for p in self.pins().values()], [a])
                self.assertEqual(page.evaluate("()=>document.querySelectorAll('#doc .pv-pop').length"), 0)
                page.context.close()

    def test_a_digit_take_back_from_outside_the_line_puts_the_focus_on_its_undo(self):
        """(4) 1 saves 채택; the focus moved to the section strip's page button, 1 takes it back: the focus is on the line's
        [되돌리기], and Enter restores the verdict (not the page list)."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        page.focus("#section-page")
        wait_out_double_press(page)
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-undo"])
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.length===1")
        self.assertTrue(page.evaluate("document.querySelector('#page-pop').hidden"))

    def test_tab_from_the_section_strip_goes_to_the_reading_line(self):
        """(5) Page 2 zoomed and read; Tab from the section strip's View button goes to page 2's line - not to page 1's,
        which scrolled there - and the pages stay where they are."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        self.press_page(page, 1, "채택")
        self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.focus("#btn-more")
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)

    def test_esc_on_the_popovers_buttons_is_the_fields_esc(self):
        """(6) With a draft, Esc on [접기] lets the focus out with the popover and its text kept; Esc again drops it. Without
        one, Esc on [닫기] closes it, the focus on the line."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        page.evaluate(END_CHIPS)
        open_reason(page, 1)
        page.keyboard.type("버튼에서 Esc")
        page.focus('#doc .pv[data-page="1"] [data-act="pv-reason-fold"]')
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        self.assertEqual(page.evaluate(POP, 1)["value"], "버튼에서 Esc")
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(DRAFTS), {})
        open_reason(page, 1)
        page.focus('#doc .pv[data-page="1"] [data-act="pv-reason-close"]')
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNone(page.evaluate(POP, 1))
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 1)


class RcRound4(VerdictBase):
    """The RC's fourth round: no scroll of the area when the reading page changes (a jump glides to its page, a slow scroll
    passes a page's end on a phone), a key save after a digit take-back keeps the focus on its line, and a digit pressed from
    the section strip then Enter opens the reason."""

    PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}

    def tall(self, page):
        """Page 1 zoomed to more than two screens on the phone, the pages at their top, the lines stacked."""
        page.evaluate("setSide(false)")
        page.evaluate("()=>{setScale(PAGE_SCALE*2.5,false); ZOOMED=true; document.querySelector('#left').scrollTop=0;}")
        settle(page)
        page.evaluate("stickReadingLine()")
        settle(page)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 1)
        self.assertTrue(
            page.evaluate("document.querySelector('#doc .pv[data-page=\"1\"]').classList.contains('pv-stack')")
        )

    def test_a_jump_glides_to_its_page_on_a_phone(self):
        """390x844: a smooth jump to page 2 crosses the reading line's change from page 1 to page 2 on the way and ends with
        page 2 at the area's top, as an instant jump puts it (a scroll making up for page 1's line losing its name row ended
        the glide where it was: an outline jump from page 4 to 40 stopped on page 5)."""
        page = self.on("fig", **self.PHONE)
        self.tall(page)
        page.evaluate("arrivePage(2)")
        page.wait_for_function(
            "()=>{const L=document.querySelector('#left'),t=L.scrollTop; if(window.__t===t){window.__n=(window.__n||0)+1;} else {window.__n=0; window.__t=t;} return window.__n>=10;}",
            polling=50,
            timeout=10000,
        )
        settle(page)
        got = page.evaluate(
            "()=>{const L=document.querySelector('#left'),a=L.scrollTop; document.getElementById('p2').scrollIntoView({behavior:'instant'}); const b=L.scrollTop; L.scrollTop=a; return {read:READING_LINE_PAGE,off:a-b};}"
        )
        self.assertEqual(got["read"], 2, got)
        self.assertLess(abs(got["off"]), 2, got)

    def test_a_slow_scroll_passes_the_pages_end_on_a_phone(self):
        """390x844: the pages scrolled 4px a frame down past page 1's end and back up: the reading page changes once each way
        and never flips back, the area never scrolls against the person, and the lines keep their heights (with a scroll
        making up for the line above, the reading page flipped between two pages 466 times in 14 slow drags and the pages
        never passed the end)."""
        page = self.on("fig", **self.PHONE)
        self.tall(page)
        page.evaluate(
            "()=>{const L=document.querySelector('#left'),p=document.getElementById('p2'); L.scrollTop+=p.getBoundingClientRect().top-L.getBoundingClientRect().top-L.clientHeight;}"
        )
        settle(page)
        # 4px a frame, as above. The viewer answers a step in that frame's stickSoon callback, which runs after the walk's
        # own (registered before the scroll event), so each reading sees the viewer's answer to the step before - a scroll
        # back, a flip, a line's height - and one more frame after the last step reads its answer: every step's answer is read
        # once, as with two frames a step, in half the frames.
        walk = """async dir=>{const L=document.querySelector('#left'),l1=document.querySelector('#doc .pv[data-page="1"]'); const seq=[READING_LINE_PAGE],hs=new Set(); let back=0,prev=L.scrollTop;
          const frame=()=>new Promise(r=>requestAnimationFrame(r));
          const read=()=>{if((L.scrollTop-prev)*dir<-0.5)back++; prev=L.scrollTop; if(READING_LINE_PAGE!==seq[seq.length-1])seq.push(READING_LINE_PAGE); hs.add(Math.round(l1.getBoundingClientRect().height));};
          for(let i=0;i<300;i++){L.scrollTop+=4*dir; await frame(); read();}
          await frame(); read();
          return {seq,back,heights:[...hs]};}"""
        down = page.evaluate(walk, 1)
        self.assertEqual((down["seq"], down["back"], len(down["heights"])), ([1, 2], 0, 1), down)
        up = page.evaluate(walk, -1)
        self.assertEqual((up["seq"], up["back"], len(up["heights"])), ([2, 1], 0, 1), up)

    def test_a_line_keeps_its_rows_whichever_page_is_read_at_every_zoom(self):
        """1280x900 and 390x844, page widths 260-760px in 12px steps: page 1's line has the same rows and height while page 1
        is read and while page 2 is - the identifier the reading line shows counts in the choice for every line (a line that
        stacked only as the reading line, at a zoom near its threshold, shrank when the reading page left and moved the pages
        under it). Where a small page leaves room for the verdict panel beside the pages (1280, §판정 패널) page 1 has no line
        under it, and its block keeps its height instead."""
        for dev in ({"viewport": {"width": 1280, "height": 900}}, self.PHONE):
            with self.subTest(dev=dev["viewport"]["width"]):
                page = self.on("fig", **dev)
                page.evaluate("setSide(false)")
                bad = page.evaluate(
                    """async()=>{const L=document.querySelector('#left'),l1=()=>document.querySelector('#doc .pgw>.pv[data-page="1"]'),b1=()=>document.querySelector('#doc .pgw[data-page="1"]'),out=[];
                      const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                      const read=async n=>{const p=document.getElementById('p'+n); L.scrollTop+=p.getBoundingClientRect().top-L.getBoundingClientRect().top-(n===1?0:2);
                        await frame(); stickReadingLine(); await frame(); const l=l1(); return [READING_LINE_PAGE,!!l&&l.classList.contains('pv-stack'),Math.round((l||b1()).getBoundingClientRect().height)];};
                      for(let w=260;w<=760;w+=12){setScale(w/META.pages[0].pt_w,false); ZOOMED=true; await frame();
                        const a=await read(1),b=await read(2); if(a[0]!==1||b[0]!==2)continue; if(a[1]!==b[1]||a[2]!==b[2])out.push([w,a,b]);}
                      return out;}"""
                )
                self.assertEqual(bad, [])
                page.context.close()

    def test_a_key_save_after_a_digit_take_back_keeps_the_focus_on_its_line(self):
        """1 saves 채택, 1 takes it back (the focus on the line's [되돌리기]), 2 saves 보류: the line no longer offers the
        take-back's [되돌리기] and the focus is on the line's way to the reason - not on nothing, where PageDown no longer
        scrolled ([이유 추가] had stepped out beside the offer and took no focus)."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        wait_out_double_press(page)
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-undo"])
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.length===1&&!SAVING_LINES.size")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        self.assertFalse(page.evaluate("!!document.querySelector('#doc .pv[data-page=\"1\"] .pv-undo')"))

    def test_the_lines_undo_of_a_take_back_goes_when_the_status_lines_does(self):
        """채택, then 보류 taken back with [판정 취소]: 채택 is current again and the line offers [되돌리기] beside it. Once the
        status line's [되돌리기] has gone, the line's has too and [이유 추가] is back in its place. The line kept a button
        that did nothing for half a minute more, and no reason could be added by mouse meanwhile."""
        page = self.on("fig")
        self.press_page(page, 1, "채택")
        two = self.press_page(page, 1, "보류")
        page.click('#doc .pv[data-page="1"] button.pv-cancel')
        until(page, "OPEN_ALL.length===1")
        settle(page)
        line = page.locator('#doc .pv[data-page="1"]')
        self.assertTrue(line.locator(".pv-undo").is_visible())
        page.mouse.move(5, 5)
        page.evaluate(NoticeFocus.END)
        until(page, "!LINE.some(n=>n.title.startsWith('판정 #%d 보류 취소'))" % two)
        settle(page)
        self.assertEqual(line.locator(".pv-undo").count(), 0)
        self.assertTrue(line.locator(".pv-add").is_visible())

    def test_a_late_enter_on_the_lines_undo_saves_no_verdict(self):
        """1 saves 채택, 1 takes it back: the focus is on the line's [되돌리기]. The offer ends and the line has no verdict
        left: the focus goes to the pages, not to the line's first word, so an Enter that comes too late saves nothing."""
        page = self.on("fig")
        page.keyboard.press("1")
        until(page, "OPEN_ALL.length===1")
        settle(page)
        wait_out_double_press(page)
        page.keyboard.press("1")
        until(page, "OPEN_ALL.length===0")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-undo"])
        page.evaluate(NoticeFocus.END)
        until(page, "!document.querySelector('#doc .pv[data-page=\"1\"] .pv-undo')")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(page.evaluate("[OPEN_ALL.length,SAVING_LINES.size]"), [0, 0])

    def test_a_digit_on_an_open_card_editors_button_is_the_editors(self):
        """1 saves 채택; its card's editor open with the focus on its [저장]: 2 saves nothing and leaves the focus there (it
        took the focus to the pages and saved 보류, and the Enter after it opened nothing - the editor holds Enter)."""
        page = self.on("fig")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        pid = page.evaluate("OPEN_ALL[0].id")
        page.evaluate("id=>openEdit(id)", pid)
        settle(page)
        page.focus(".edit .b-esave")
        page.keyboard.press("2")
        settle(page)
        self.assertEqual(
            page.evaluate("[OPEN_ALL.length, SAVING_LINES.size, document.activeElement.classList.contains('b-esave')]"),
            [1, 0, True],
        )
        self.assertEqual([p["verdict"] for p in self.pins().values()], ["채택"])

    def test_a_digit_from_the_section_strip_then_enter_opens_the_reason(self):
        """The focus on the section strip's page button (where a press on the page list leaves it), 1 with its save held,
        Enter, '패널 값' typed: the Enter opened the reason popover - not the page list - and the text is that verdict's
        note once the save answers (the Enter pressed the button again and the text went into the page field)."""
        page = self.on("fig")
        page.focus("#section-page")
        self.held = []
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===1")
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Enter")
        page.keyboard.type("패널 값")
        self.assertTrue(page.evaluate("document.querySelector('#page-pop').hidden"))
        self.release()
        page.keyboard.press("Enter")
        page.wait_for_function("OPEN_ALL.some(p=>p.note==='패널 값')", timeout=10000)
        settle(page)
        self.assertEqual([(p["verdict"], p["note"]) for p in self.pins().values()], [("채택", "패널 값")])


def ax_of(page, expr):
    """The role and name Chromium's accessibility tree gives the element expr evaluates to - what a screen reader says."""
    cdp = page.context.new_cdp_session(page)
    try:
        obj = cdp.send("Runtime.evaluate", {"expression": expr})["result"]
        node = cdp.send("DOM.describeNode", {"objectId": obj["objectId"]})["node"]
        cdp.send("DOM.getDocument", {"depth": 0})
        ax = cdp.send(
            "Accessibility.getPartialAXTree", {"backendNodeId": node["backendNodeId"], "fetchRelatives": False}
        )
        n = ax["nodes"][0]
        return n.get("role", {}).get("value"), n.get("name", {}).get("value")
    finally:
        cdp.detach()


# A Tab keydown (Shift+Tab with shift) sent from the element sel - every keydown listener of the viewer runs, the browser's
# own move of the focus does not -, with how many times it read the box of an element in the pages (inside #left) and
# whether the focus stayed on sel.
TAB_READS = """([sel, shift]) => {const L = document.querySelector('#left'), t = document.querySelector(sel), f = Element.prototype.getClientRects;
  t.focus({preventScroll: true}); let n = 0;
  Element.prototype.getClientRects = function () {if (this !== L && L.contains(this)) n++; return f.call(this);};
  try {t.dispatchEvent(new KeyboardEvent('keydown', {key: 'Tab', shiftKey: shift, bubbles: true, cancelable: true}));}
  finally {Element.prototype.getClientRects = f;}
  return [n, document.activeElement === t];}"""


class EdgeKeys(VerdictBase):
    """The 0.4.34 RC's keyboard follow-ups: Shift+Tab from the reading line leaves the pages the way Tab came in (#306), the
    PDF area the focus waits on during a key's save is a named region (#307), and a Tab outside the pages does not read
    the pages' controls (#308)."""

    def test_shift_tab_from_the_reading_lines_first_control_goes_back_to_the_section_strip(self):
        """Page 2 zoomed and read; Tab from the section strip's View button goes to page 2's line, and Shift+Tab from its
        first control goes back to that button - not to page 1's line, which scrolled the pages there (80 of them on 91
        pages never reached the outline) - and the pages do not move. Shift+Tab from a later control stays on the line."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.focus("#btn-more")
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Tab")
        first = page.evaluate(FOCUS_AT)
        self.assertEqual(first[0], 2)
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(FOCUS_AT), first)
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, READING_LINE_PAGE]"), [top, 2])

    def test_shift_tab_reaches_the_reading_pages_marks_before_it_leaves(self):
        """A pin marked on page 2 of the view-only PDF, page 2 zoomed and read: Tab from the section strip goes to page 2's
        line, Shift+Tab to that page's mark badge - the DOM's order on the page - and Shift+Tab from the badge back to the
        section strip, not to page 1's line; the pages do not move."""
        build = self.on("rv").evaluate("META.pages_build")
        body = {"doc": "rv", "page": 2, "frac": [0.1, 0.1, 0.4, 0.3], "pdf_build": build, "note": "표시"}
        code, made = self.call("POST", "/api/pin", {**body, "kind_req": "fix", "assignee": "agent"})
        self.assertEqual(code, 200, made)
        page = self.on("rv", n_open=1)
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        badge = '.mark[data-pin="%d"] .mark-jump' % made["id"]
        page.focus("#btn-more")
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
        page.keyboard.press("Shift+Tab")
        self.assertTrue(page.evaluate("s=>document.activeElement===document.querySelector(s)", badge))
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, READING_LINE_PAGE]"), [top, 2])

    def test_shift_tab_goes_back_to_where_a_digit_was_pressed_before_the_pages(self):
        """1 pressed on a document tab saves 채택 with the focus then on page 1's line: Shift+Tab from its first control goes
        back to that tab. 2 pressed on the verdict's card (after the pages in the Tab order) saves 보류: Shift+Tab from the
        line's first control goes to the section strip's View button, the stop before the pages - Enter on the line's
        '#N' is the way back to the card."""
        page = self.on("fig")
        tab = page.evaluate(
            """()=>{const b=[...document.querySelectorAll('#doc-links button')].find(x=>x.getClientRects().length&&x.tabIndex>=0);
              b.id=b.id||'vd-test-tab'; return '#'+b.id;}"""
        )
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.focus(tab)
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1&&!SAVING_LINES.size")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        page.focus('#doc .pv[data-page="1"] .pv-ref')
        page.keyboard.press("Shift+Tab")
        self.assertTrue(page.evaluate("s=>document.activeElement===document.querySelector(s)", tab))
        pid = page.evaluate("OPEN_ALL[0].id")
        page.evaluate(END_CHIPS)
        page.evaluate(
            "id=>[...document.querySelectorAll('.pin.card[data-id=\"'+id+'\"] button')].find(b=>b.getClientRects().length>0).focus()",
            pid,
        )
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.some(p=>p.verdict==='보류')&&!SAVING_LINES.size")
        settle(page)
        page.focus('#doc .pv[data-page="1"] .pv-ref')
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)

    PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
    FIRST_STOP = """n=>{const b=[...document.querySelector('#doc .pgw[data-page="'+n+'"]').querySelectorAll(TABBABLE)].find(isTabStop);
      b.focus({preventScroll:true}); return document.activeElement===b;}"""

    def test_shift_tab_on_a_phone_goes_to_the_position_button_or_the_tool_bar_it_came_from(self):
        """On a phone, Shift+Tab from page 2 returns to the control that brought focus into the pages.
        Without such a control it reaches the position button. Neither case scrolls the pages."""
        page = self.on("fig", **self.PHONE)
        page.evaluate("setSide(false)")
        page.evaluate("()=>{setScale(PAGE_SCALE*2.5,false); ZOOMED=true;}")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        self.assertEqual(page.evaluate("[READING_LINE_PAGE, findEdgeStop(false)?.id]"), [2, "btn-settings"])
        self.assertTrue(page.evaluate(self.FIRST_STOP, 2))
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-pos")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, READING_LINE_PAGE]"), [top, 2])
        page.focus("#btn-settings")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-settings")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, READING_LINE_PAGE]"), [top, 2])
        page.focus("#btn-more")
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1&&!SAVING_LINES.size", timeout=10000)
        settle(page)
        page.evaluate(END_CHIPS)
        self.assertTrue(page.evaluate(self.FIRST_STOP, 2))
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, READING_LINE_PAGE]"), [top, 2])

    def test_an_origin_in_another_document_is_not_gone_back_to(self):
        """1 pressed on a document tab of the figure document; the focus, left in the pages, moves on to the view-only PDF
        (a switch made with the focus on the line) and Tab from the PDF area takes it to that document's reading line:
        Shift+Tab goes to the section strip's View button, not to the tab the first document's digit was pressed on. The
        same after 2 pressed on the tab in the PDF and a switch to the figure document and back (the PDF's origin was
        only refused while another document showed, and came back with it)."""
        page = self.on("fig")
        tab = page.evaluate(
            """()=>{const b=[...document.querySelectorAll('#doc-links button')].find(x=>x.getClientRects().length&&x.tabIndex>=0);
              b.id=b.id||'vd-test-tab'; return '#'+b.id;}"""
        )
        page.focus(tab)
        page.keyboard.press("1")
        page.wait_for_function("OPEN_ALL.length===1&&!SAVING_LINES.size")
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        page.evaluate("switchDoc('rv')")
        page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'&&!!document.querySelector('#doc .pv')")
        settle(page)
        page.evaluate("searchToPage()")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 1)
        self.assertTrue(page.evaluate(self.FIRST_STOP, 1))
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")
        # Away and back with the focus in the pages all along: the origin stays forgotten.
        page.focus(tab)
        page.keyboard.press("2")
        page.wait_for_function("OPEN_ALL.some(p=>p.doc==='rv'&&p.verdict==='보류')&&!SAVING_LINES.size")
        settle(page)
        for doc in ("fig", "rv"):
            page.evaluate("k=>switchDoc(k)", doc)
            page.wait_for_function("k=>DOC===k&&META&&META.doc===k&&!!document.querySelector('#doc .pv')", arg=doc)
            settle(page)
            page.evaluate("searchToPage()")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 1)
        self.assertTrue(page.evaluate(self.FIRST_STOP, 1))
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")

    def test_a_scrolling_key_outside_the_pages_leaves_the_glide_guard_on(self):
        """↓ in the outline's filter and on a button of the pin list just before a jump is not the person's hand on the
        pages, which it does not move, so the jump's glide still holds the keys: 2 while it glides saves nothing and says
        why (↓ there turned the guard off, and 2 saved 보류 on a page the jump passed). A real PageDown on the PDF area
        still is the person's scroll. The page's clock stands still from before the ↓ (clock_still): a ↓ taken for the
        hand would be 0 ms before the glide's first scroll, which is held open while 2 is pressed (GLIDE_HELD)."""
        page = self.on("fig", clock=clock_now())
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        hand = page.evaluate("HAND_SCROLL_AT")
        clock_still(page)
        page.focus("#outline-search")
        page.keyboard.press("ArrowDown")
        page.focus("#list-tools [data-act=reload]")  # one of the bars' would give the key to the pages
        page.keyboard.press("ArrowDown")
        self.assertEqual(page.evaluate("HAND_SCROLL_AT"), hand)
        at = page.evaluate("LAST_SCROLL_AT")  # after the arrows: only the glide's scroll moves it on the still clock
        page.evaluate(GLIDE_HELD)
        until(page, "LAST_SCROLL_AT > %r" % at)  # the viewer has seen the glide's first scroll
        self.assertTrue(page.evaluate("isAutoScrolling()"))
        page.keyboard.press("2")
        self.assertTrue(page.evaluate("()=>LINE.some(n=>n.title==='쪽으로 가는 중이라 판정 키를 받지 않았습니다')"))
        glide_let_go(page)
        self.assertFalse(page.evaluate("isAutoScrolling()"))
        settle(page)
        self.assertEqual(self.pins(), {})  # after settle(): a save the 2 had started would have answered
        page.evaluate("searchToPage()")
        hand = page.evaluate("HAND_SCROLL_AT")
        page.keyboard.press("PageDown")
        self.assertGreater(page.evaluate("HAND_SCROLL_AT"), hand)

    def test_a_document_switch_by_alt_digit_keeps_the_focus_on_the_pdf_area(self):
        """The focus on a word of the figure document's line; Alt+<n> opens the view-only PDF: the focus is on its PDF area,
        not on nothing, and Tab goes to its reading line without moving the pages (from nothing the next Tab went to the
        first page's line and scrolled there)."""
        page = self.on("fig")
        page.focus(WORD % (1, "채택"))
        n = page.evaluate("DOCS.findIndex(d=>d.key==='rv')+1")
        page.keyboard.press("Alt+Digit%d" % n)
        page.wait_for_function("DOC==='rv'&&META&&META.doc==='rv'&&!!document.querySelector('#doc .pv')")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], page.evaluate("READING_LINE_PAGE"))
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)

    def test_the_pdf_area_is_a_named_region(self):
        """A digit pressed on the section strip with its save held leaves the focus on the PDF area: a region named 'PDF 쪽'
        ('PDF pages' in English), which a screen reader says - with no role and no name it read every page's text one
        after the other. The save's end still takes the focus to the line's way to the reason."""
        page = self.on("fig")
        page.focus("#section-page")
        self.held = []
        page.keyboard.press("1")
        page.wait_for_function("SAVING_LINES.size===1")
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        self.assertEqual(ax_of(page, "document.activeElement"), ("region", "PDF 쪽"))
        self.release()
        page.wait_for_function("OPEN_ALL.length===1&&!SAVING_LINES.size", timeout=10000)
        settle(page)
        self.assertEqual(page.evaluate(FOCUS_AT), [1, "pv-reason-open"])
        en = self.open(0, lang="en")
        self.assertEqual(ax_of(en, "document.querySelector('#left')"), ("region", "PDF pages"))

    def test_a_tab_away_from_the_pages_edge_reads_nothing_in_the_pages(self):
        """Tab and Shift+Tab from a stop before the pages that is not the last one (the nav bar's first control) and from
        one after them that is not the first (the panel's last): no page line control is read - the Tab is not across the
        pages' edge - and the focus is left to the browser (each such Tab read every control of every line). The stop at
        the edge still takes the Tab to the reading line."""
        page = self.on("fig")
        before, after = page.evaluate(
            """()=>{const v=x=>x.getClientRects().length>0&&x.tabIndex>=0&&!x.disabled;
              const a=[...document.querySelectorAll('#doc-nav button')].find(v),b=[...document.querySelectorAll('#right button')].filter(v).pop();
              a.id=a.id||'vd-test-before'; b.id=b.id||'vd-test-after'; return ['#'+a.id,'#'+b.id];}"""
        )
        self.assertGreater(page.evaluate("document.querySelectorAll('#doc .pv button').length"), 3)
        for sel in (before, after):
            for shift in (False, True):
                with self.subTest(sel=sel, shift=shift):
                    self.assertEqual(page.evaluate(TAB_READS, [sel, shift]), [0, True])
        page.focus("#btn-more")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 1)

    def test_tab_from_a_page_without_a_line_keeps_the_pages_where_they_are(self):
        """The map says page 1 takes no verdict (a figure document's list page) and page 1 is read, drawn taller than the
        area: Tab from the PDF area - focused, or nothing focused after a press on the page - goes past the pages to the
        first stop after them (findEdgeStop) and the pages do not move. Left to the DOM's order it went to page 2's line and
        scrolled the pages there (page 4 of 91 from page 1, also on first open, #322). Shift+Tab from that stop comes back to
        the area, the pages still. Zoomed out so page 2's line shows whole while page 1 is read, Tab goes to that line, with
        no scroll either."""
        fmap = helpers_figure.viewer_map()
        fmap["pages"][0]["verdict"] = False
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, fmap)
        page = self.on("fig")
        self.assertIsNone(page.evaluate(LINE, 1))
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [1, "top"])
        settle(page)
        top = page.evaluate("document.querySelector('#left').scrollTop")
        edge = page.evaluate("(findEdgeStop(true)||{}).id||null")
        self.assertTrue(edge)
        on = """()=>{const a=document.activeElement,L=document.querySelector('#left');
          return [a===L?'left':a===document.body?'body':a.id||a.tagName,!!a&&!!a.closest&&!!a.closest('#doc .pv'),Math.round(L.scrollTop),pageUnderReadingLine()];}"""
        page.focus("#left")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(on), [edge, False, round(top), 1])
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(on), ["left", False, round(top), 1])
        # A press on page 1 leaves nothing focused: Tab from there keeps the pages too.
        page.evaluate("document.activeElement.blur()")
        area = page.locator("#left").bounding_box()
        page.mouse.click(area["x"] + area["width"] / 2, area["y"] + area["height"] / 3)  # page 1 fills the area
        settle(page)
        self.assertEqual(page.evaluate(on)[0], "body")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(on), [edge, False, round(top), 1])
        # Page 1 (landscape) a fifth of the area tall, read, and page 2 (portrait) with its line whole under it: Tab goes to
        # that line, and nothing moves.
        page.evaluate(
            "()=>{setScale(0.22*document.querySelector('#left').clientHeight/META.pages[0].pt_h,false); ZOOMED=true; document.querySelector('#left').scrollTop=0;}"
        )
        settle(page)
        self.assertEqual(page.evaluate("pageUnderReadingLine()"), 1)
        self.assertTrue(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] .vd-b'))
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.focus("#left")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(FOCUS_AT)[0], 2)
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, pageUnderReadingLine()]"), [top, 1])

    def test_a_phones_first_tab_keeps_the_pages_where_they_are(self):
        """On a phone the first Tab reaches the header. Page 1 takes no verdict and page 2's line is
        far below the view. Reaching it through the DOM's tab order would scroll away from page 1."""
        fmap = helpers_figure.viewer_map()
        fmap["pages"][0]["verdict"] = False
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, fmap)
        page = self.on("fig", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.evaluate("()=>{setScale(PAGE_SCALE*5,false); ZOOMED=true; document.querySelector('#left').scrollTop=0;}")
        settle(page)
        page.evaluate("stickReadingLine()")
        settle(page)
        page.evaluate("document.activeElement&&document.activeElement.blur()")
        self.assertEqual(
            page.evaluate("[document.activeElement===document.body, findEdgeStop(false)?.id, pageUnderReadingLine()]"),
            [True, "btn-settings", 1],
        )
        self.assertFalse(page.evaluate(ON_TOP, '#doc .pv[data-page="2"] .vd-b'))
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "phone-doc")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, pageUnderReadingLine()]"), [top, 1])

        # Continue from the last header stop through the page with no verdict, past the off-screen line.
        page.focus("#btn-settings")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate("document.activeElement===findEdgeStop(true)"))
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, pageUnderReadingLine()]"), [top, 1])

    # Page 1 (landscape) f of the area tall at the top, read, page 2 (portrait) and its line under it.
    SMALL = """f=>{setScale(f*document.querySelector('#left').clientHeight/META.pages[0].pt_h,false); ZOOMED=true; document.querySelector('#left').scrollTop=0;}"""
    # A box over part of page 2's line's first control - its bottom or right 30% (sides), never its middle - or none.
    COVER = """side=>{let c=document.getElementById('vd-test-cover'); if(c)c.remove(); if(!side)return;
      const b=document.querySelector('#doc .pv[data-page="2"] .vd-b').getBoundingClientRect(); c=document.createElement('div'); c.id='vd-test-cover';
      const r=side==='bottom'?[b.left,b.bottom-b.height*0.3,b.width,b.height*0.3+2]:[b.right-b.width*0.3,b.top,b.width*0.3+2,b.height];
      c.style.cssText='position:fixed;z-index:2147483647;background:rgba(0,0,0,.25);left:'+r[0]+'px;top:'+r[1]+'px;width:'+r[2]+'px;height:'+r[3]+'px';
      document.body.appendChild(c);}"""

    def test_tab_from_a_page_without_a_line_passes_a_line_partly_covered(self):
        """Page 1 takes no verdict and is read, page 2's line whole under it, at three zooms: with a box laid over the bottom
        or the right 30% of that line's first control (as the status line or a sheet over the area's bottom, or a panel over
        its side, would lie) - its middle still clear - Tab from the PDF area goes past the pages, not to that line; with
        nothing over it, to the line. The pages never move. Hit-tested at its middle alone, the line half under the box was
        taken and the focus went under it."""
        fmap = helpers_figure.viewer_map()
        fmap["pages"][0]["verdict"] = False
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, fmap)
        page = self.on("fig")
        edge = page.evaluate("(findEdgeStop(true)||{}).id||null")
        self.assertTrue(edge)
        for f in (0.2, 0.22, 0.25):
            page.evaluate(self.SMALL, f)
            settle(page)
            self.assertEqual(page.evaluate("pageUnderReadingLine()"), 1, f)
            top = page.evaluate("document.querySelector('#left').scrollTop")
            for side in ("bottom", "right", None):
                with self.subTest(f=f, side=side):
                    page.evaluate(self.COVER, side)
                    page.focus("#left")
                    page.keyboard.press("Tab")
                    got = page.evaluate(
                        "()=>[document.activeElement.id||'',(document.activeElement.closest('#doc .pv')||{dataset:{}}).dataset.page||null]"
                    )
                    self.assertEqual(got, ["", "2"] if side is None else [edge, None], (f, side))
                    self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), top)
            page.evaluate(self.COVER, None)

    def test_shift_tab_from_a_stop_tab_went_to_in_view_leaves_the_way_it_came(self):
        """Page 2 takes no verdict, holds a pin's mark and is read, page 1's line off the screen above it: Tab from the
        section strip goes to the PDF area, Tab from there to page 2's mark (in view), and Shift+Tab from the mark back to
        the section strip - not to page 1's line, which scrolled the pages up to it. The pages never move."""
        fmap = helpers_figure.viewer_map()
        fmap["pages"][1]["verdict"] = False
        helpers_figure.viewer_build(self.fig, helpers_figure.BUILD2, fmap)
        meta = self.call("GET", "/api/meta?doc=fig")[1]
        pg = meta["pages"][1]
        pick = {"doc": "fig", "page": 2, "x0": pg["pt_w"] * 0.3, "y0": pg["pt_h"] * 0.3, "x1": pg["pt_w"] * 0.6,
                "y1": pg["pt_h"] * 0.5, "frac": [0.3, 0.3, 0.3, 0.2]}  # fmt: skip
        code, d = self.call("POST", "/api/pick", {**pick, "pdf_build": meta["pages_build"]})
        self.assertEqual(code, 200, d)
        body = {k: d[k] for k in helpers_figure.SAVE_LINE if d.get(k) is not None}
        body.update(scope=d["default_level"], doc="fig", note="표시", kind_req="fix", assignee="agent")
        code, made = self.call("POST", "/api/pin", body)
        self.assertEqual(code, 200, made)
        page = self.on("fig", n_open=1)
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        page.evaluate(
            "document.querySelector('#left').scrollTop -= 10"
        )  # the mark's number stands 9px over the page's top
        settle(page)
        self.assertEqual(page.evaluate("[pageUnderReadingLine(), readingPageWithLine()]"), [2, 0])
        badge = '.mark[data-pin="%d"] .mark-jump' % made["id"]
        top = page.evaluate("document.querySelector('#left').scrollTop")
        page.focus("#btn-more")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "left")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate("s=>document.activeElement===document.querySelector(s)", badge))
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.id"), "btn-more")
        self.assertEqual(page.evaluate("[document.querySelector('#left').scrollTop, pageUnderReadingLine()]"), [top, 2])


# One row's parts on page n's line as drawn: the figure's name, the dot after it, each part of the state (a display:
# contents span's own children in its place) and each word - with whether each shows, its box, and the line's box.
ROW_PARTS = """n=>{const l=document.querySelector('#doc .pv[data-page="'+n+'"]'),R=e=>{const b=e.getBoundingClientRect(); return {l:b.left,r:b.right,t:b.top,b:b.bottom};};
  const shown=e=>e.getClientRects().length>0&&e.getBoundingClientRect().width>0&&getComputedStyle(e).visibility!=='hidden';
  const t=l.querySelector(':scope>.pv-t'),kids=[...t.children].flatMap(c=>getComputedStyle(c).display==='contents'?[...c.children]:[c]);
  const parts=[l.querySelector(':scope>.pv-fig'),l.querySelector(':scope>.pv-fig-sep'),...kids,...l.querySelectorAll(':scope>.vd-btns>.vd-b')].filter(e=>e&&shown(e));
  const id=l.querySelector(':scope>.pv-fig>.pv-fig-id');
  return {stack:l.classList.contains('pv-stack'),line:R(l),t:R(t),h:Math.round(l.getBoundingClientRect().height),idWhole:!!id&&id.scrollWidth<=id.clientWidth+1,
    parts:parts.map(e=>({c:String(e.className),inT:t.contains(e),cut:e.scrollWidth>e.clientWidth+1,...R(e)})).sort((a,b)=>a.l-b.l)};}"""


def row_overlaps(row):
    """The parts of a line drawn by ROW_PARTS that overlap the part after them or leave the line's box: [] when every
    part stands clear of the next and inside the line."""
    out, ps, line = [], row["parts"], row["line"]
    for a in ps:
        if a["l"] < line["l"] - 0.5 or a["r"] > line["r"] + 0.5:
            out.append(("outside", a["c"]))
    for a, b in zip(ps, ps[1:], strict=False):
        if a["r"] > b["l"] + 0.5:
            out.append((a["c"], b["c"], round(a["r"] - b["l"], 1)))
    return out


def row_clipped(row):
    """The parts of the state drawn by ROW_PARTS that are cut or reach past the state's end - what is meant to give way
    (the reason, the earlier link, a save's words) left out: [] when the state's words and actions are all whole."""
    keep = ("pv-note", "pv-early", "pv-busy")
    return [
        (a["c"], a["cut"], round(a["r"] - row["t"]["r"], 1))
        for a in row["parts"]
        if a["inT"] and not any(k in a["c"] for k in keep) and (a["cut"] or a["r"] > row["t"]["r"] + 0.5)
    ]


def row_says(row):
    """What the state of a line drawn by ROW_PARTS shows, in order: each part by its class ('s' the verdict, 'wait' 처리 대기,
    'st' any other state, 'au at' who and when), '·' for a dot."""
    known = ["arm", "wait", "st", "au", "at", "note", "add", "draft", "cancel", "undo", "early", "busy", "sep", "s"]
    names = [next(k for k in known if "pv-" + k in part["c"].split()) for part in row["parts"] if part["inT"]]
    return " ".join("·" if name == "sep" else name for name in names)


# The least width at which page n's line is one row (pages zoomed 10px at a time down to the first stacked width, then up
# 1px at a time), and the line's width there.
BAR = """async n=>{const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const l=()=>document.querySelector('#doc .pv[data-page="'+n+'"]'),pt=META.pages[n-1].pt_w;
  const stacked=async w=>{setScale(w/pt,false); ZOOMED=true; await frame(); sizePageLines(); return l().classList.contains('pv-stack');};
  let w=760; while(w>300&&!(await stacked(w)))w-=10; while(await stacked(w))if(++w>1200)throw new Error('page '+n+' has no line in one row here');
  return {w,line:l().getBoundingClientRect().width};}"""


# Page 2's width swept 8px at a time (400-720px): for each, page 2's line (its stacking, height, width and how far its state
# stands under its top) while page 1 is read and while page 2 is - the widths where the two differ (bad) and the stackings seen.
SWEEP_READ = """async()=>{const L=document.querySelector('#left'),l2=()=>document.querySelector('#doc .pv[data-page="2"]'),bad=[],seen=new Set();
  const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const read=async n=>{const p=document.getElementById('p'+n); L.scrollTop+=p.getBoundingClientRect().top-L.getBoundingClientRect().top-(n===1?0:2);
    await frame(); stickReadingLine(); await frame(); const b=l2().getBoundingClientRect(),s=l2().querySelector('.pv-s').getBoundingClientRect();
    return [READING_LINE_PAGE,l2().classList.contains('pv-stack'),Math.round(b.height),Math.round(b.width),Math.round(s.top-b.top)];};
  for(let w=400;w<=720;w+=8){setScale(w/META.pages[1].pt_w,false); ZOOMED=true; await frame();
    const a=await read(1),b=await read(2); if(a[0]!==1||b[0]!==2)continue; seen.add(a[1]); if(a.slice(1).join()!==b.slice(1).join())bad.push([w,a,b]);}
  return {bad,seen:[...seen]};}"""
# SWEEP_READ set off without waiting for it, its promise kept as window.__sweep (page.evaluate('()=>window.__sweep') waits for
# what it finds): the pages of a test's subtests sweep at once. A sweep steps on its own page's animation frames, which every
# page has at the same rate however many sweep, and reads only that page's layout - one after another, four sweeps took four
# times as long for the same readings.
SWEEP_START = "()=>{window.__sweep=(" + SWEEP_READ + ")();}"
# Stops the light poll (and waits for one already out): a page that sweeps while the next subtest saves a verdict does not take
# that save into its lines, as it did not when the subtests ran one after another and it was closed before the next save.
NO_POLL = "async()=>{clearInterval(LIGHT_TIMER); if(LIGHT_INFLIGHT)await LIGHT_INFLIGHT;}"


class LinePolish(VerdictBase):
    """#308 items 1-2: a resting stacked line names its page in the row it keeps, and English lines hold one row on a
    desktop."""

    PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
    TITLES = """t=>{META.pages[0].title=t[0]; META.pages[1].title=t[1]; drawPageVerdicts();}"""
    # A figure code as wide as the widest of the pl document (91 pages: 'p. 46 · PL44', 66.8px in English).
    LONG = [
        "[후보] PL444 · A candidate whose long title is cut first",
        "[후보] PL445 · Another candidate with a long title",
    ]

    def test_a_resting_stacked_line_names_its_page_in_the_row_it_keeps(self):
        """390x844 and a desktop whose lines are 360px (a page at a small zoom), both lines stacked, page 1 read: page 2's
        line shows '2쪽 · PL18' in the row the reading line's name takes - shown, clear of the state's text under it, in the line's
        muted text at weight 400 (the reading line's name is the foreground at 600), 4.5:1 and more in both themes, as tall
        as that row so both lines are one height. The row stood empty: 44px between a phone's page and its state (#308
        item 1)."""
        for dev in (self.PHONE, {}):
            with self.subTest(dev=dev.get("viewport")):
                page = self.on("fig", **dev)
                page.evaluate("setSide(false)")
                if dev:
                    page.evaluate("()=>{setScale(PAGE_SCALE*2.5,false); ZOOMED=true;}")
                page.evaluate(
                    self.TITLES, ["[후보] PL17 · 다섯 비교 쌍의 월별 효과", "[후보] PL18 · 다섯 쌍의 월별 중앙값"]
                )
                page.evaluate("document.querySelector('#left').scrollTop=0")
                settle(page)
                page.evaluate("stickReadingLine()")
                settle(page)
                if not dev:  # the desktop's least zoom leaves page 1 wider than this
                    page.evaluate(
                        "()=>{const ls=[...document.querySelectorAll('#doc .pv')]; ls.forEach(l=>{l.style.width='360px';}); fitPageLines(ls);}"
                    )
                got = page.evaluate(
                    """()=>{const l=n=>document.querySelector('#doc .pv[data-page="'+n+'"]'),f=n=>l(n).querySelector(':scope>.pv-fig'),i=f(2).querySelector('.pv-fig-id');
                      const b=i.getBoundingClientRect(),t=l(2).querySelector(':scope>.pv-t>.pv-s').getBoundingClientRect(),cs=getComputedStyle(f(2));
                      return {read:READING_LINE_PAGE,stack:[l(1).classList.contains('pv-stack'),l(2).classList.contains('pv-stack')],text:f(2).textContent,
                        shown:cs.visibility==='visible'&&cs.opacity==='1'&&b.width>0&&b.bottom<=t.top+0.5,muted:cs.color===getComputedStyle(l(2)).color,weights:[getComputedStyle(f(1)).fontWeight,cs.fontWeight],
                        rows:[Math.round(f(1).getBoundingClientRect().height),Math.round(f(2).getBoundingClientRect().height)],
                        heights:[Math.round(l(1).getBoundingClientRect().height),Math.round(l(2).getBoundingClientRect().height)]};}"""
                )
                self.assertEqual((got["read"], got["stack"], got["text"]), (1, [True, True], "2쪽 · PL18"), got)
                self.assertTrue(got["shown"] and got["muted"], got)
                self.assertEqual(got["weights"], ["600", "400"], got)
                self.assertEqual(got["rows"][0], got["rows"][1], got)
                self.assertEqual(got["heights"][0], got["heights"][1], got)
                for theme in ("light", "dark"):
                    page.evaluate("t=>setTheme(t)", theme)
                    settle(page)
                    cr = page.evaluate(CONTRAST, '#doc .pv[data-page="2"] .pv-fig-id')["text"]
                    self.assertGreaterEqual(cr, 4.5, (theme, cr))
                page.context.close()

    def test_english_lines_hold_one_row_on_a_desktop_and_nothing_overlaps(self):
        """The English UI (CI's 1400x850 among them), the panel open, the pages as wide as the room (620px at 1280: the pl
        document's), a figure code as wide as its widest: no line stacks, and on each line the name, the dot, every part of
        the state and every word stand clear of one another inside the line. At 1280 a click save, then two key saves
        keep page 2's line one row with nothing overlapping - the save chip over no part, its words where they were. A
        third of the pl document's resting lines stacked there (the allowance counted the dot as 8px and the press's check
        as nothing), and a key save stacked the rest ('Enter write a reason · Cancel verdict', #308 item 2)."""
        for w, h in ((1280, 800), (1400, 850), (1440, 900)):
            with self.subTest(viewport=(w, h)):
                page = self.on("fig", lang="en", viewport={"width": w, "height": h})
                page.evaluate("setSide(true)")
                settle(page)
                page.evaluate(
                    "()=>{setScale((pdfAreaInnerWidth()-measureInsetRight())/META.pages[1].pt_w,false); ZOOMED=true;}"
                )
                page.evaluate(self.TITLES, self.LONG)
                settle(page)
                if w == 1280:
                    self.assertLessEqual(
                        page.evaluate(ROW_PARTS, 2)["line"]["r"] - page.evaluate(ROW_PARTS, 2)["line"]["l"], 621
                    )
                for n in (1, 2):
                    row = page.evaluate(ROW_PARTS, n)
                    self.assertEqual((row["stack"], row["idWhole"], row_overlaps(row)), (False, True, []), (n, row))
                if w != 1280:
                    page.context.close()
                    continue
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                before = page.evaluate(WORDS_AT, 2)
                self.press_page(page, 2, "보류")
                self.assertIn(page.evaluate(CHIP_OVER, 2), (None, []))
                row = page.evaluate(ROW_PARTS, 2)
                self.assertEqual((row["stack"], row_overlaps(row)), (False, []), row)
                after = page.evaluate(WORDS_AT, 2)
                self.assertEqual([y for _, y in after], [y for _, y in before])
                page.evaluate(END_CHIPS)
                settle(page)
                for i, key in enumerate(
                    "12"
                ):  # 채택, then 보류 again: each a new verdict (the current word takes back)
                    page.keyboard.press(key)
                    page.wait_for_function("n=>OPEN_ALL.length>=n", arg=i + 2)
                    settle(page)
                    page.evaluate(END_CHIPS)
                    settle(page)
                    row = page.evaluate(ROW_PARTS, 2)
                    self.assertEqual((row["stack"], row_overlaps(row)), (False, []), (key, row))
                    self.assertLessEqual(row["h"], 40, row)
                self.assertEqual(page.evaluate(ADD_TEXT, 2), "Enter reason")
                page.context.close()

    def test_a_line_at_its_bar_keeps_one_row_through_held_key_saves(self):
        """Korean: page 2's line as narrow as one row allows (its bar, found 1px at a time) and page 2 read: a key save held
        unanswered, its answer, then a second key save held and answered. Throughout - '· 보류 저장 중…' beside the state,
        'Enter 이유 쓰기' after it - the line is one row with its words where they were, and no word or action of the state is
        cut, over another or past the state's end. With the bar measured on '[이유 추가]' alone a key save stacked the line
        under the press, and a held save's words (6em) pushed [판정 취소] out of the row (#308, review)."""
        self.held_key_saves_at_the_bar("ko")

    def test_an_english_line_at_its_bar_keeps_one_row_through_held_key_saves(self):
        """The same in English ('· Saving 보류…', 'Enter reason')."""
        self.held_key_saves_at_the_bar("en")

    def test_a_line_with_an_earlier_verdict_keeps_its_rows_whichever_page_is_read(self):
        """Page 2 with the person's own open verdict, no reason, and an earlier one (its link), both made elsewhere: read, its
        line's name is bold, at rest it is not. Page 2's width swept across its bar 8px at a time, Korean and English, on the
        wide band and the side-panel band (1000 x 800): the line's rows, its height and where its state stands in it are the
        same while page 1 is read and while page 2 is, and the sweep crosses the bar. Fitted on what it shows at rest, a line
        stacked only while it was read; kept as tall as the reading line's, a resting line's state stood centred in the room,
        40-65px off its identifier (#308 review). The four pages sweep at once (SWEEP_START): nothing here writes to the
        server after the two verdicts."""
        verdict_as(self, self.WHO, 2, "보류")
        verdict_as(self, self.WHO, 2, "채택")
        swept = {}
        for lang in ("ko", "en"):
            for vp in ({"width": 1400, "height": 850}, {"width": 1000, "height": 800}):
                with self.subTest(lang=lang, viewport=vp["width"]):
                    page = self.on("fig", n_open=2, lang=lang, viewport=vp)
                    # Let the stub PDF fall back to PNG before measuring the space beside the floating status.
                    page.wait_for_function("!document.querySelector('#vec-chip').hidden")
                    page.evaluate("setSide(false)")
                    settle(page)
                    page.evaluate(SWEEP_START)
                    swept[lang, vp["width"]] = page
        for (lang, width), page in swept.items():
            with self.subTest(lang=lang, viewport=width):
                got = page.evaluate("()=>window.__sweep")
                self.assertEqual((got["bad"], sorted(got["seen"])), ([], [False, True]), got)
                page.context.close()

    def test_a_key_saved_line_keeps_its_rows_whichever_page_is_read(self):
        """#322 item 2: page 2 with an earlier verdict made elsewhere and the person's own saved here by its key, no reason -
        its line says 'Enter 이유 쓰기' while it is read and [이유 추가] at rest, 40px narrower in Korean, 15px in English, where
        a tight line shows the earlier link beside it. Page 2's width swept across its bar 8px at a time, Korean and English,
        on the wide band and the side-panel band (1000 x 800): the line's rows, its height and where its state stands in it
        are the same while page 1 is read and while page 2 is, and the sweep crosses the bar. Fitted on the look it showed,
        the line stacked or took a second row of its state only while it was read (123 against 91px), or only at rest. Each
        page sweeps while the next one is opened and saves (SWEEP_START), its light poll stopped first (NO_POLL)."""
        verdict_as(self, self.WHO, 2, "보류")
        bands = ({"width": 1400, "height": 850}, {"width": 1000, "height": 800})
        swept = {}
        for i, (lang, vp) in enumerate((lang, vp) for lang in ("ko", "en") for vp in bands):
            with self.subTest(lang=lang, viewport=vp["width"]):
                page = self.on("fig", n_open=1 + i, lang=lang, viewport=vp)
                # Let the stub PDF fall back to PNG before measuring the space beside the floating status.
                page.wait_for_function("!document.querySelector('#vec-chip').hidden")
                page.evaluate("setSide(false)")
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
                page.keyboard.press("12"[i % 2])  # 채택, 보류, ...: each a new verdict over the one before
                page.wait_for_function("n=>OPEN_ALL.length===n&&!SAVING_LINES.size", arg=2 + i)
                settle(page)
                page.evaluate(END_CHIPS)
                settle(page)
                self.assertIn("Enter", page.evaluate(ADD_TEXT, 2))
                page.evaluate(NO_POLL)
                page.evaluate(SWEEP_START)
                swept[lang, vp["width"]] = page
        for (lang, width), page in swept.items():
            with self.subTest(lang=lang, viewport=width):
                got = page.evaluate("()=>window.__sweep")
                self.assertEqual((got["bad"], sorted(got["seen"])), ([], [False, True]), got)
                page.context.close()

    def test_the_earlier_link_is_whole_or_its_count_alone_on_an_english_desktop(self):
        """#322 item 3: English, the panel open, the pages as wide as the room, a figure code as wide as the pl document's
        widest, page 2 with an earlier verdict and the person's own saved by a click: at 1280 x 800 (a 620px line), 1400 x
        850 (CI's) and 1440 x 900 the line is one row with nothing over another part, and its earlier link reads whole -
        '+1 earlier' - or, on a tight line, its count alone - '+1' -, never cut: 0.4.35 cut it to '1 ea…' at 1280. At 1440
        it is whole. A dot sets it off from what is before it, so '+1' never reads as a count of a button's. Its name says
        it all ('1 earlier verdict · replaced'), and its tooltip begins with that. Its press area holds a 24px square
        from its right edge back, and nothing of it lies past its box (scrollWidth): centred on the 15-17px count, the
        area's right part lay past the state's clip and answered 20-21px wide."""
        verdict_as(self, self.WHO, 2, "보류")
        link = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),e=l.querySelector('.pv-early'),w=e.querySelector('.pv-early-w'),b=getComputedStyle(e,'::before').content;
          const words=!!w&&w.getClientRects().length>0,d=e.previousElementSibling,dr=d&&d.getClientRects().length?d.getBoundingClientRect():null;
          const cut=e.getBoundingClientRect().right>l.querySelector(':scope>.pv-t').getBoundingClientRect().right+1;   // past the state's clip (fitPageLines's 1px)
          return {shown:(words?w.textContent:'')+(b&&b!=='none'?b.replace(/"/g,''):''),cut,tight:l.classList.contains('pv-tight'),
            name:e.getAttribute('aria-label'),tip:e.dataset.tip||'',dot:!!dr&&d.textContent==='·'&&dr.right<=e.getBoundingClientRect().left,over:e.scrollWidth-e.clientWidth};}"""
        # Points of a 24 x 24px square from the link's right edge back, every 2px, that do not hit the link.
        area = """()=>{const e=document.querySelector('#doc .pv[data-page="2"] .pv-early'),r=e.getBoundingClientRect(),cy=(r.top+r.bottom)/2,miss=[];
          for(let x=r.right-24;x<=r.right-1;x+=2)for(let y=cy-12;y<=cy+12;y+=2){const h=document.elementFromPoint(x,y); if(!(h&&(h===e||e.contains(h))))miss.push([Math.round(x-r.right),Math.round(y-cy)]);}
          return miss;}"""
        for n, (w, h) in enumerate(((1280, 800), (1400, 850), (1440, 900))):
            with self.subTest(viewport=(w, h)):
                page = self.on("fig", n_open=1 + min(n, 1), lang="en", viewport={"width": w, "height": h})
                page.evaluate("setSide(true)")
                settle(page)
                page.evaluate(
                    "()=>{setScale((pdfAreaInnerWidth()-measureInsetRight())/META.pages[1].pt_w,false); ZOOMED=true;}"
                )
                page.evaluate(self.TITLES, self.LONG)
                settle(page)
                if not n:
                    self.press_page(page, 2, "채택")
                    page.evaluate(END_CHIPS)
                    settle(page)
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                row = page.evaluate(ROW_PARTS, 2)
                self.assertEqual((row["stack"], row_overlaps(row)), (False, []), row)
                got = page.evaluate(link)
                self.assertEqual(got["shown"], "+1" if got["tight"] else "+1 earlier", got)
                self.assertTrue(
                    got["dot"], got
                )  # set off by a dot, as the state's parts are: never read as a button's count
                self.assertFalse(got["cut"], got)
                self.assertLessEqual(got["over"], 1, got)
                self.assertEqual(page.evaluate(area), [])
                self.assertEqual(got["name"], "1 earlier verdict · replaced")
                self.assertTrue(got["tip"].startswith("1 earlier verdict · replaced — "), got)
                if w == 1440:
                    self.assertEqual((got["shown"], got["tight"]), ("+1 earlier", False), got)
                page.context.close()

    def test_a_focused_earlier_link_that_steps_out_hands_the_focus_to_its_line(self):
        """English, the panel open, page 2 with an earlier verdict and the person's own: page 2's width brought down 1px at a
        time to where its line keeps one row only without the earlier link (.pv-early-out). With the keyboard's focus on the
        link at a width that shows it, a zoom to that width moves the focus to the control before it on the line
        ([Retract]), with no scroll, and Tab and Shift+Tab go on from there. Hidden with
        the focus on it, the link took the focus away to nothing."""
        verdict_as(self, self.WHO, 2, "보류")
        page = self.on("fig", n_open=1, lang="en", viewport={"width": 1280, "height": 800})
        page.evaluate("setSide(true)")
        settle(page)
        self.press_page(page, 2, "채택")
        page.evaluate(END_CHIPS)
        settle(page)
        widths = page.evaluate(
            """async()=>{const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
              const l=()=>document.querySelector('#doc .pv[data-page="2"]'),pt=META.pages[1].pt_w; let shown=0;
              for(let w=760;w>300;w-=1){setScale(w/pt,false); ZOOMED=true; await frame(); sizePageLines();
                const c=l().classList; if(c.contains('pv-stack'))return [shown,0];
                if(c.contains('pv-early-out'))return [shown,w]; shown=w;}
              return [shown,0];}"""
        )
        self.assertTrue(widths[0] and widths[1], widths)
        zoom = "w=>{setScale(w/META.pages[1].pt_w,false); ZOOMED=true; sizePageLines();}"
        page.evaluate(zoom, widths[0])
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.focus('#doc .pv[data-page="2"] .pv-early')
        page.evaluate(zoom, widths[1])
        page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        on = """()=>{const a=document.activeElement,l=a&&a.closest?a.closest('#doc .pv'):null;
          return [l?l.dataset.page:null,a&&a.dataset?a.dataset.act||null:null,document.querySelector('#doc .pv[data-page="2"]').classList.contains('pv-early-out')];}"""
        self.assertEqual(page.evaluate(on), ["2", "pv-cancel", True])
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate(on)[0], "2")
        page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate(on), ["2", "pv-cancel", True])

    # Page 2's line: whether its earlier link is drawn, whether it says 'Enter reason', whether it is stacked, and where the
    # focus is (its line's page, its data-act).
    EARLY_STATE = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),e=l.querySelector('.pv-early'),a=document.activeElement,f=a&&a.closest?a.closest('#doc .pv'):null;
      return {hidden:!e.getClientRects().length,kbd:!!l.querySelector('.pv-kbd'),stack:l.classList.contains('pv-stack'),
        page:f?f.dataset.page:null,act:a&&a.dataset?a.dataset.act||null:null,read:READING_LINE_PAGE};}"""

    def key_saved_over_an_earlier_one(self, width):
        """English, width x 1000, the panel open: page 2 with an earlier verdict and the person's own saved by its key, read,
        its save chip gone - its line says 'Enter reason' and '+1 earlier' on a row that is not tight."""
        verdict_as(self, self.WHO, 2, "보류")
        page = self.on("fig", n_open=1, lang="en", viewport={"width": width, "height": 1000})
        page.evaluate("setSide(true)")
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        page.keyboard.press("1")
        page.wait_for_function("()=>OPEN_ALL.length===2&&!SAVING_LINES.size")
        settle(page)
        page.evaluate(END_CHIPS)
        settle(page)
        st = page.evaluate(self.EARLY_STATE)
        self.assertEqual((st["hidden"], st["kbd"], st["stack"], st["read"]), (False, True, False, 2), st)
        return page

    def test_a_focused_earlier_link_beside_enter_reason_keeps_the_focus_on_its_line_as_the_pages_zoom(self):
        """The line of key_saved_over_an_earlier_one at 1920, the pages zoomed down 2px at a time with the keyboard's focus
        on '+1 earlier': where the row turns tight the link steps out beside 'Enter reason' (components.css), and the
        focus moves to [Retract] on the same line - not to nothing, as it did by Ctrl+- in the 0.4.36 RC."""
        page = self.key_saved_over_an_earlier_one(1920)
        got = page.evaluate(
            """async()=>{const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
              const L=document.querySelector('#left'),l=()=>document.querySelector('#doc .pv[data-page="2"]'),pt=META.pages[1].pt_w;
              for(let w=Math.round(document.getElementById('p2').getBoundingClientRect().width);w>300;w-=2){
                const e=l().querySelector('.pv-early'); e.focus({preventScroll:true}); setScale(w/pt,false); ZOOMED=true; await frame();
                const p=document.getElementById('p2'); L.scrollTop+=p.getBoundingClientRect().top-L.getBoundingClientRect().top; stickReadingLine(); await frame(); await frame();
                if(l().classList.contains('pv-stack')||!e.getClientRects().length)return {w,kbd:!!l().querySelector('.pv-kbd'),tight:l().classList.contains('pv-tight'),
                  stack:l().classList.contains('pv-stack'),focus:document.activeElement===document.body?'body':(document.activeElement.dataset||{}).act||null,
                  page:(document.activeElement.closest&&document.activeElement.closest('#doc .pv')||{dataset:{}}).dataset.page||null};}
              return null;}"""
        )
        self.assertIsNotNone(got)
        self.assertEqual(
            (got["kbd"], got["tight"], got["stack"], got["page"], got["focus"]),
            (True, True, False, "2", "pv-cancel"),
            got,
        )

    def test_a_focused_earlier_link_beside_enter_reason_keeps_the_focus_on_its_line_as_the_window_narrows(self):
        """The line of key_saved_over_an_earlier_one at 1920, the window narrowed 20px at a time with the keyboard's focus on
        '+1 earlier' (the pages fitted to it): where the row turns tight the link steps out beside 'Enter reason', and the
        focus moves to [Retract] on the same line - not to nothing, as it did from 1920 to 1320 in the 0.4.36 RC."""
        page = self.key_saved_over_an_earlier_one(1920)
        for w in range(1900, 1000, -20):
            page.focus('#doc .pv[data-page="2"] .pv-early')
            page.set_viewport_size({"width": w, "height": 1000})
            settle(page)
            st = page.evaluate(self.EARLY_STATE)
            self.assertFalse(st["stack"], (w, st))
            if st["hidden"] and st["kbd"]:
                self.assertEqual((st["page"], st["act"]), ("2", "pv-cancel"), (w, st))
                break
            if not st["kbd"]:  # the window's change moved the reading page: page 2 read again
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
        else:
            self.fail("the link never stepped out beside 'Enter reason'")

    def test_a_line_stacks_at_one_width_whichever_page_is_read(self):
        """Desktop, figures with a code in their titles ('2쪽 · PL445'), Alice's verdict on page 2: the width at which page 2's line
        goes from a row to rows, found to a quarter of a px, is the same while page 1 is read and while page 2 is. The reading
        line's name is bold and a resting one's is not: fitted on the name it shows, a line would stack only while it is read and
        move the pages under it."""
        verdict_as(self, self.WHO, 2, "채택")
        page = self.on("fig", n_open=1)
        page.evaluate(self.TITLES, self.LONG)
        settle(page)
        bar = """()=>{const l=document.querySelector('#doc .pv[data-page="2"]'),stacks=w=>{l.style.width=w+'px'; fitPageLines([l]); return l.classList.contains('pv-stack');};
          let low=200,high=1200; const found=stacks(low)&&!stacks(high); while(high-low>.25){const mid=(low+high)/2; if(stacks(mid))low=mid; else high=mid;}
          l.style.width=''; sizePageLines(); return found?high:null;}"""
        bars = []
        for n in (1, 2):
            page.evaluate(SCROLL, [n, "top"])
            settle(page)
            self.assertEqual(page.evaluate("READING_LINE_PAGE"), n)
            bars.append(page.evaluate(bar))
        self.assertNotIn(None, bars)
        self.assertAlmostEqual(*bars, delta=0.5)

    def test_a_phone_line_keeps_its_rows_floating_and_in_place(self):
        """390x664 (a phone with its browser's bars up), Korean and English: page 1 with the person's own open verdict, its
        reason, and an earlier verdict, page 1 zoomed past the PDF area's bottom. Its line is as tall floating over page 1 - where
        [판정 취소] steps out (.pv-lean) and the earlier verdict's link comes up to the one row of its state that shows - as
        standing in its place under it, where the link has a row of its own; and a slow scroll across page 1's end, 6px at a
        time, moves page 2 by the scroll and nothing more. A floating line shorter by that row, 131 against 191px, made page
        2 jump 60px under the finger as it crossed the page's end (0.4.36 RC). The stacked line shows no dot before the link
        in either state: its state wraps, and the dot stood alone at a row's end."""
        verdict_as(self, self.WHO, 1, "보류")
        verdict_as(self, self.WHO, 1, "채택", note="보류: 색 재검토")
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                page = self.on("fig", n_open=2, lang=lang, **{**self.PHONE, "viewport": {"width": 390, "height": 664}})
                page.evaluate("setSide(false)")
                page.evaluate(  # page 1 (landscape) as tall as its zoom goes, up to two and a half areas
                    "()=>{const L=document.querySelector('#left'); setScale(2.5*L.clientHeight/META.pages[0].pt_h,false); ZOOMED=true; L.scrollTop=0;}"
                )
                settle(page)
                page.evaluate("stickReadingLine()")
                settle(page)
                self.assertEqual(
                    page.evaluate(
                        "[READING_LINE_PAGE, document.querySelector('#doc .pv[data-page=\"1\"]').classList.contains('pv-stack')]"
                    ),
                    [1, True],
                )
                got = page.evaluate(
                    """async()=>{const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                      const L=document.querySelector('#left'),l=document.querySelector('#doc .pv[data-page="1"]'),p1=document.getElementById('p1'),p2=document.getElementById('p2');
                      const h=()=>Math.round(l.getBoundingClientRect().height*10)/10; stickReadingLine(); await frame();
                      const dot=()=>{const d=l.querySelector('.pv-ea'); return !!d&&d.getClientRects().length>0;};   // a stacked line has none
                      const link=()=>{const e=l.querySelector('.pv-early').getBoundingClientRect(),s=l.querySelector('.pv-s').getBoundingClientRect(); return e.top<s.top&&e.bottom>s.bottom;};   // on the row of the verdict
                      const floating=[h(),l.classList.contains('stuck'),l.classList.contains('pv-lean'),!!l.querySelector('.pv-early'),dot()],linkFloating=link();
                      const end=L.scrollTop+p1.getBoundingClientRect().bottom-(L.getBoundingClientRect().top+L.clientHeight);   // page 1's end at the area's bottom
                      let worst=0,prev=null;
                      for(let t=end-200;t<=end+400;t+=6){L.scrollTop=t; await frame(); stickReadingLine(); await frame();
                        const at=L.scrollTop+p2.getBoundingClientRect().top; if(prev!==null)worst=Math.max(worst,Math.abs(at-prev)); prev=at;}
                      const p=p1.getBoundingClientRect(),b=l.getBoundingClientRect();
                      return {floating,inPlace:[h(),l.classList.contains('stuck'),l.classList.contains('pv-lean'),b.top>=p.bottom,dot()],worst:Math.round(worst*10)/10,links:[linkFloating,link()]};}"""
                )
                self.assertEqual(got["floating"][1:], [True, True, True, False], got)
                self.assertEqual(got["inPlace"][1:], [False, False, True, False], got)
                self.assertEqual(got["floating"][0], got["inPlace"][0], got)
                self.assertEqual(got["links"], [True, False], got)
                self.assertLessEqual(got["worst"], 1, got)
                page.context.close()

    def test_a_key_saves_focus_raises_no_box_over_the_pressed_words_description(self):
        """English, the panel open, at 1280 x 800 and 1440 x 900, page 2 as wide as the room and read: a digit saves a verdict
        and its focus goes to 'Enter reason'. That focus raises no description box ('Write why for this verdict…'), so nothing lies
        over the pressed word's own description shown over the words ('Current verdict: 보류 · press again to retract it'):
        at 1280 the two boxes overlapped by 39px (#308 review)."""
        for n, (w, h, key) in enumerate(((1280, 800, "2"), (1440, 900, "1")), start=1):  # a new verdict each time
            with self.subTest(viewport=(w, h)):
                page = self.on("fig", lang="en", viewport={"width": w, "height": h})
                page.evaluate("setSide(true)")
                settle(page)
                page.evaluate(
                    "()=>{setScale((pdfAreaInnerWidth()-measureInsetRight())/META.pages[1].pt_w,false); ZOOMED=true;}"
                )
                page.evaluate(self.TITLES, self.LONG)
                settle(page)
                page.evaluate(SCROLL, [2, "top"])
                settle(page)
                page.mouse.move(1, 1)
                page.keyboard.press(key)
                page.wait_for_function("n=>OPEN_ALL.length===n&&!SAVING_LINES.size", arg=n)
                settle(page)
                page.wait_for_timeout(400)  # past the 300ms a focus waits before its box
                got = page.evaluate(
                    """()=>{const t=document.querySelector('#tip'),h=document.querySelector('#doc .pv[data-page="2"] .pv-onhint'),a=document.activeElement;
                      const box=e=>e&&!e.hidden&&e.getClientRects().length?e.getBoundingClientRect():null,T=box(t),H=box(h);
                      return {focus:a&&a.dataset?a.dataset.act:null,hint:!!H,tip:T?t.textContent:null,
                        overlap:T&&H?Math.max(0,Math.min(T.right,H.right)-Math.max(T.left,H.left))*Math.max(0,Math.min(T.bottom,H.bottom)-Math.max(T.top,H.top)):0};}"""
                )
                self.assertEqual(
                    (got["focus"], got["hint"], got["tip"], got["overlap"]), ("pv-reason-open", True, None, 0), got
                )
                page.context.close()

    def held_key_saves_at_the_bar(self, lang):
        page = self.on("fig", lang=lang)
        page.evaluate(self.TITLES, self.LONG)
        settle(page)
        bar = page.evaluate(BAR, 2)
        settle(page)
        page.evaluate(SCROLL, [2, "top"])
        settle(page)
        self.assertEqual(page.evaluate("READING_LINE_PAGE"), 2)
        words = [y for _, y in page.evaluate(WORDS_AT, 2)]

        def holds(when):
            row = page.evaluate(ROW_PARTS, 2)
            got = (row["stack"], row_overlaps(row), row_clipped(row), [y for _, y in page.evaluate(WORDS_AT, 2)])
            self.assertEqual(got, (False, [], [], words), (when, bar, row))

        holds("before")
        for n, key in enumerate("21", start=1):  # 보류, then 채택: two verdicts, each saved by its key
            self.held = []
            page.keyboard.press(key)
            page.wait_for_function(
                "()=>SAVING_LINES.size===1&&!!document.querySelector('#doc .pv[data-page=\"2\"] .pv-busy')"
            )
            page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            holds("saving %s" % key)
            self.release()
            page.wait_for_function("n=>OPEN_ALL.length===n&&!SAVING_LINES.size", arg=n)
            settle(page)
            page.evaluate(END_CHIPS)
            settle(page)
            holds("saved %s" % key)
            self.assertIn("Enter", page.evaluate(ADD_TEXT, 2))


class LineFittedAgain(VerdictBase):
    """A line that is fitted again though nothing about it has changed - a font comes, a poll draws the lines, a reason opens -
    keeps its form and its words' places: a finger may be on its way to one of them."""

    def test_a_line_fitted_again_keeps_its_form_and_its_words(self):
        """1024 x 768 by touch, Korean and English: page 1's line without a verdict and page 2's with Alice's, each made 460 to
        540px wide, 2px at a time, and fitted three times at each width. The three agree on its form and on where its words
        stand, and each line goes from rows to one row on the way. In WebKit the last 7px before that were a row and rows
        by turns, the words going 190px across the screen and back: moved in the document as the line stacked, on a basis of
        100%, they were read without their 44px minimum by the next fit."""
        verdict_as(self, ALICE, 2, "보류")
        fits = """n=>{const line=document.querySelector('#doc .pv[data-page="'+n+'"]'), unsteady=[], forms=new Set();
          for(let width=460;width<=540;width+=2){
            line.style.width=width+'px';
            const seen=new Set();
            for(let i=0;i<3;i++){
              fitPageLines([line]);
              const form=line.classList.contains('pv-stack')?'rows':'row';
              forms.add(form);
              seen.add(form+[...line.querySelectorAll('.vd-b')].map(b=>' '+Math.round(b.getBoundingClientRect().left)).join(''));
            }
            if(seen.size>1) unsteady.push([width,...seen]);
          }
          line.style.width=''; sizePageLines();
          return {unsteady,forms:[...forms].sort()};}"""
        for lang in ("ko", "en"):
            page = self.on(
                "fig", n_open=1, lang=lang, viewport={"width": 1024, "height": 768}, is_mobile=True, has_touch=True
            )
            for n in (1, 2):
                with self.subTest(lang=lang, page=n):
                    self.assertEqual(page.evaluate(fits, n), {"unsteady": [], "forms": ["row", "rows"]})
            page.context.close()

    def test_nothing_moves_at_the_documents_end_as_its_last_line_is_fitted_and_pressed(self):
        """The document scrolled to its very end, the last figure's words in sight: its line is fitted as the pages come to rest
        there, at a redraw and by a press on 보류, and neither the pages nor its words move. The last page alone was not held
        while its line was laid out as one row: for that moment the document was shorter, the area scrolled back, and the
        figure came down with its words by 40 to 63px, from under the finger that pressed one."""
        at_end = """()=>{const area=document.querySelector('#left'),words=document.querySelector('#doc .pv[data-page="2"] .vd-btns');
          return {scroll:area.scrollTop, words:Math.round(words.getBoundingClientRect().top)};}"""
        screens = {**LineBelongsToItsPage.SCREENS, "desktop": {"viewport": {"width": 1440, "height": 900}}}
        for name, device in screens.items():
            with self.subTest(screen=name):
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page = self.on("fig", **device)
                end = page.evaluate(
                    "()=>{const area=document.querySelector('#left'); area.scrollTop=1e6; return area.scrollTop;}"
                )
                settle(page)
                there = page.evaluate(at_end)
                self.assertAlmostEqual(there["scroll"], end, delta=1)
                self.assertGreater(there["words"], 50)  # the last figure's words are in sight there
                page.evaluate("()=>{fitPageLines([...document.querySelectorAll('#doc .pv')]); drawPageVerdicts();}")
                settle(page)
                self.assertEqual(page.evaluate(at_end), there)
                self.press_page(page, 2, "보류")
                self.assertEqual(page.evaluate(at_end), there)
                page.context.close()

    def test_a_failed_saves_row_goes_at_the_documents_end_without_a_scroll(self):
        """The last figure's line at the area's end, where nothing follows the document (the upper pane of a split window ends
        so): a failed save's message of two rows and more stands over its words. It goes with the next press, and the area
        does not scroll: for the moment between the row's going and the line's coming down the document was shorter by the
        row, and WebKit's area scrolled back by it and stayed there."""
        for width, height in ((390, 664), (320, 560)):
            with self.subTest(width=width):
                page = self.on("fig", viewport={"width": width, "height": height}, is_mobile=True, has_touch=True)
                page.evaluate(
                    "()=>{const area=document.querySelector('#left'); area.style.paddingBottom='0px'; area.scrollTop=1e6;}"
                )
                settle(page)
                at = """()=>{const area=document.querySelector('#left'),line=document.querySelector('#doc .pv[data-page="2"]'),
                  error=line.querySelector('.pv-err:not([hidden])'),words=line.querySelector('.vd-btns').getBoundingClientRect();
                  return {scroll:area.scrollTop, words:Math.round(words.top), over:!!error&&error.getBoundingClientRect().bottom<=words.top};}"""
                bare = page.evaluate(at)
                self.assertGreater(bare["scroll"], 40)
                page.evaluate(
                    "text=>{LINE_SAVE_ERROR.set(2,{text,doc:DOC,build:META.pages_build||''}); drawPageVerdicts();}",
                    "판정 저장 실패 — 이 그림의 판정이 그 사이 다른 창에서 바뀌었습니다. 새로 고친 뒤 다시 누르세요.",
                )
                self.assertEqual(page.evaluate(at), {**bare, "over": True})
                page.evaluate("()=>{LINE_SAVE_ERROR.clear(); drawPageVerdicts();}")
                self.assertEqual(page.evaluate(at), bare)
                page.context.close()

    def test_a_reason_opens_and_closes_by_touch_without_a_move(self):
        """Phones 320 and 491 wide, 보류 saved and the line in its place under page 1: [이유 추가] is tapped, and Esc closes the
        field. The figure's name folds away while the field has the focus, and neither the page nor the line's words move,
        on the way in or out. Firefox holds its scroll by the next page there: the fold was laid out before the area had let
        go of that hold, and the figure went 10.6px down as the reason opened and up again as it closed."""
        at = """()=>{const line=document.querySelector('#doc .pv[data-page="1"]'),top=e=>Math.round(e.getBoundingClientRect().top);
          return {page:top(document.getElementById('p1')), words:top(line.querySelector('.vd-btns')), floats:line.classList.contains('stuck')};}"""
        for width, height in ((320, 720), (491, 984)):
            with self.subTest(width=width):
                for made in [n for n, pin in self.pins().items() if pin["state"] == "open"]:
                    self.assertEqual(self.call("POST", "/api/pins/%d/drop" % made, {})[0], 200)
                page = self.on("fig", viewport={"width": width, "height": height}, is_mobile=True, has_touch=True)
                page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
                settle(page)
                page.evaluate(STAND, [1, 60, 0])
                settle(page)
                self.press_page(page, 1, "보류")
                page.evaluate(END_CHIPS)
                settle(page)
                rest = page.evaluate(at)
                self.assertFalse(rest["floats"], rest)
                open_reason(page, 1, tap=True)
                settle(page)
                self.assertTrue(page.evaluate("document.body.classList.contains('pv-typing')"))
                self.assertEqual(page.evaluate(at), rest)
                page.keyboard.press("Escape")
                settle(page)
                self.assertFalse(page.evaluate("document.body.classList.contains('pv-typing')"))
                self.assertEqual(page.evaluate(at), rest)
                page.context.close()


class LineFittedAgainWebKit(LineFittedAgain):
    """The same in WebKit, the engine of Safari on a tablet and a phone (emulated, not a device)."""

    BROWSER_ENGINE = "webkit"


class LineFittedAgainFirefox(LineFittedAgain):
    """The same in Firefox, which may hold its scroll by the page after the one being read."""

    BROWSER_ENGINE = "firefox"


class ChipFontWait(VerdictBase):
    """A save chip with no room on its line while a web font loads waits unseen instead of sending its undo to the status
    line for good: on CI under load a fresh state's new characters were drawn in a fallback face while their Pretendard
    slice loaded, and three browser tests lost the chip that fits once the face swaps."""

    def saved_then_squeezed(self):
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*2,false); ZOOMED=true")
        settle(page)
        page.evaluate(
            "()=>{armNotice=()=>{};}"
        )  # the chip's 6 s are no part of this, and a busy machine spends them first
        page.evaluate(
            "()=>{window.__fs='loaded'; Object.defineProperty(document.fonts,'status',{get:()=>window.__fs,configurable:true});}"
        )
        self.press_page(page, 2, "보류")
        self.assertEqual(page.evaluate(CHIP_AT), [True, False, False])
        # by a rule: a width on the line itself lasts until a redraw, a poll's too, writes its own again (sizePageLines)
        add_test_style(page, 'body.test-narrow #doc .pv[data-page="2"]{width:var(--test-w)!important}')
        w = page.evaluate(
            """()=>{window.__fs='loading'; const l=document.querySelector('#doc .pv[data-page="2"]'); document.body.classList.add('test-narrow');
              for(let w=400;w>=40;w-=10){l.parentElement.style.setProperty('--test-w',w+'px'); fitPageLines([l]);
                if(l.classList.contains('pv-chip-wait'))return w;} return 0;}"""
        )
        self.assertGreater(w, 0)
        self.assertEqual(page.evaluate(CHIP_AT), [True, True, False])  # no room, fonts loading: waits unseen
        return page

    def test_a_chip_with_no_room_waits_for_the_fonts_and_is_placed_when_they_load(self):
        page = self.saved_then_squeezed()
        page.evaluate(
            "()=>{document.body.classList.remove('test-narrow'); window.__fs='loaded'; document.fonts.dispatchEvent(new Event('loading'));}"
        )  # sizePageLines: the line's width again
        settle(page)
        self.assertEqual(page.evaluate(CHIP_AT), [True, False, False])

    def test_a_chip_with_no_room_while_its_save_is_out_is_placed_when_the_save_ends(self):
        """The chip is placed while its save is still out (the list read again redraws the line before the save's end): the
        line shows the new verdict and still '· 보류 저장 중…', and on CI it had 69px for a 72px chip that had 146px a moment
        later - it went to the status line for good. Squeezed to no room while the save is out: it waits; the save's end
        redraws the lines and it is on its line."""
        page = self.on("fig")
        page.evaluate("setScale(POINT_PX*2,false); ZOOMED=true")
        settle(page)
        page.evaluate("()=>{armNotice=()=>{};}")  # the chip's 6 s: a busy machine spends them before the save's end
        self.press_page(page, 2, "보류")
        self.assertEqual(page.evaluate(CHIP_AT), [True, False, False])
        w = page.evaluate(
            """()=>{SAVING_LINES.set(pageLineSlot(2),'보류'); const l=document.querySelector('#doc .pv[data-page="2"]');
              for(let w=400;w>=40;w-=10){l.style.width=w+'px'; fitPageLines([l]); if(l.classList.contains('pv-chip-wait'))return w;} return 0;}"""
        )
        self.assertGreater(w, 0)
        self.assertEqual(page.evaluate(CHIP_AT), [True, True, False])
        page.evaluate("()=>{SAVING_LINES.delete(pageLineSlot(2)); drawPageVerdicts();}")  # as the save's end does
        self.assertEqual(page.evaluate(CHIP_AT), [True, False, False])

    def test_a_chip_whose_fonts_never_load_goes_to_the_status_line_after_3_seconds(self):
        page = self.saved_then_squeezed()
        page.wait_for_function("()=>LINE.some(n=>n.undo&&!!n.act)")  # the timer's own end: on a busy machine past 3.3 s
        self.assertEqual(page.evaluate(CHIP_AT), [False, False, True])


PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
# Scroll the PDF area so page n's end stands at the area's middle: its line in its place under it.
MIDDLE_END = """n=>{const L=document.querySelector('#left'),lr=L.getBoundingClientRect(),r=document.getElementById('p'+n).getBoundingClientRect();
  L.scrollTop+=r.bottom-(lr.top+L.clientHeight/2);}"""
# The centre of selector sel's first match, in the layout's px.
CENTRE = "s=>{const b=document.querySelector(s).getBoundingClientRect(); return [b.left+b.width/2,b.top+b.height/2];}"
# The visual viewport's offset (a pinch zoom's view on the window) and its scale.
VVIEW = "()=>({l:Math.round(visualViewport.offsetLeft),t:Math.round(visualViewport.offsetTop),s:visualViewport.scale})"


class TouchDetails(VerdictBase):
    """A phone's line under touch (#320): a long press is the same in every state of the line, a tap on a word while the
    reason is typed takes that word, and a save in a pinch-zoomed view leaves the view where it is."""

    def phone(self, n=2, in_place=False):
        """The figure document on a phone, its sheet folded, the pages 1.5x: page n's top at the area's top (its line
        floats), or its end at the area's middle (its line in its place under it)."""
        page = self.on("fig", **PHONE)
        page.evaluate("setSide(false)")
        page.evaluate("setScale(POINT_PX*1.5,false); ZOOMED=true")
        settle(page)
        if in_place:
            page.evaluate(MIDDLE_END, n)
        else:
            page.evaluate(SCROLL, [n, "top"])
        settle(page)
        return page

    def hold_finger(self, page, sel, after=None, during=None):
        """A finger held 800ms on sel's centre and lifted, then a pause past the click its release may swallow: the text
        of the description box while it was held, or None - with, given a script `after` (or `during`), its value 200ms after
        the lift (or while it was held)."""
        cdp = page.context.new_cdp_session(page)
        x, y = page.evaluate(CENTRE, sel)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        page.wait_for_timeout(800)
        tip = page.evaluate("()=>{const t=document.getElementById('tip'); return t.hidden?null:t.textContent;}")
        seen = page.evaluate(during) if during else None
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(200)
        got = page.evaluate(after) if after else None
        page.wait_for_timeout(800)
        settle(page)
        return (tip, got) if after else (tip, seen) if during else tip

    def test_a_long_press_shows_the_description_and_presses_nothing_whatever_the_line_holds(self):
        """390x844 touch. With the save chip on the line, a long press on the pressed word shows its description ('… 다시
        누르면 이 판정을 거둡니다') and takes nothing back; so with the reason popover open and typed in (the text stays);
        and a long press on an armed confirm word shows '삭제 확정 — …' and saves nothing. The line drew those words without
        a description (no box over the chip or the popover), so a long press found none, nothing swallowed its release, and
        the click took the verdict back - or saved the armed word."""
        page = self.phone()
        word = WORD % (2, "채택")
        a = self.press_page(page, 2, "채택")
        self.assertTrue(page.evaluate("()=>!!document.querySelector('#doc .pv[data-page=\"2\"]>.nt-chip')"))
        hint = "()=>{const h=document.querySelector('#doc .pv[data-page=\"2\"]>.pv-onhint'); return h&&h.getClientRects().length>0;}"
        self.assertTrue(page.evaluate(hint))  # the press's context stands over the words for a few seconds
        tip, shown = self.hold_finger(page, word, during=hint)
        self.assertIn("다시 누르면 이 판정을 거둡니다", tip or "")
        self.assertFalse(shown)  # the description says it: the context steps aside, not two boxes saying one thing
        self.assertEqual(set(self.pins()), {a})
        open_reason(page, 2, tap=True)
        page.keyboard.type("길게 눌러도 남는 이유")
        settle(page)
        self.assertIn("다시 누르면 이 판정을 거둡니다", self.hold_finger(page, word) or "")
        self.assertEqual(set(self.pins()), {a})
        self.assertEqual(page.input_value('#doc .pv[data-page="2"] .pv-pop .pv-reason'), "길게 눌러도 남는 이유")
        page.keyboard.press("Escape")
        settle(page)
        page.evaluate(END_CHIPS)
        settle(page)
        confirm = WORD % (2, "삭제")
        page.locator(confirm).tap()
        page.wait_for_function("()=>!!ARMED_VERDICT")
        # another word held while 삭제 waits: its description, and the wait holds - the release is no press elsewhere
        tip, armed = self.hold_finger(page, WORD % (2, "보류"), after="()=>!!ARMED_VERDICT")
        self.assertEqual(("누르면 이 쪽의 판정으로 저장합니다" in (tip or ""), armed), (True, True), tip)
        page.keyboard.press("Escape")
        page.wait_for_function("()=>!ARMED_VERDICT")
        page.locator(confirm).tap()
        page.wait_for_function("()=>!!ARMED_VERDICT")
        self.assertIn("삭제 확정", self.hold_finger(page, confirm) or "")
        self.assertEqual(set(self.pins()), {a})

    def test_a_tap_on_a_word_while_the_reason_is_typed_takes_the_first_tap(self):
        """390x844 touch, page 2's line in its place under the page with its own verdict: the reason typed in its popover
        folds the line's figure name (body.pv-typing). A tap on the pressed word takes the verdict back at once - the fold
        holds until the tap's click has run, so the word is where the finger came down. The focus the tap moved to the word
        let the name come back first, the words went 22px down and the click fell on the line."""
        page = self.phone(in_place=True)
        a = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        self.assertFalse(
            page.evaluate("()=>document.querySelector('#doc .pv[data-page=\"2\"]').classList.contains('stuck')")
        )
        open_reason(page, 2, tap=True)
        page.keyboard.type("쓰던 이유")
        settle(page)
        self.assertTrue(page.evaluate("document.body.classList.contains('pv-typing')"))
        wait_out_double_press(page)
        word = WORD % (2, "보류")
        page.evaluate(
            """s=>{window.__at={}; const y=()=>Math.round(document.querySelector(s).getBoundingClientRect().top);
              document.addEventListener('pointerdown',()=>{window.__at.down=y();},true);
              document.addEventListener('click',e=>{window.__at.click=y(); window.__at.on=!!e.target.closest&&!!e.target.closest(s);},true);}""",
            word,
        )
        b = page.locator(word).bounding_box()
        page.touchscreen.tap(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a, timeout=5000)
        at = page.evaluate("window.__at")
        self.assertEqual((at["down"], at["on"]), (at["click"], True), at)
        settle(page)
        self.assertFalse(page.evaluate("document.body.classList.contains('pv-typing')"))  # let go after the click

    def test_a_save_in_a_pinch_zoomed_view_leaves_the_view_where_it_was(self):
        """390x844 touch at page scale 2, the view moved down to the floating line (visualViewport offsetTop > 0): a tap on a
        word saves it and the view stays where it was. Every drawing of the lines measures them with the page above's line
        grown and shrinks it back (#doc.pv-measure); Chromium carried the scroll anchoring of that shrink into the zoomed
        view, which went to the top (422 -> 0 on a 91-page document). Here the measure grows page 1's line by 400px, as the
        identifiers of a long document's lines above the reading page do together."""
        page = self.phone()
        add_test_style(page, "#doc.pv-measure .pv[data-page='1']{padding-bottom:400px}")
        page.context.new_cdp_session(page).send("Emulation.setPageScaleFactor", {"pageScaleFactor": 2})
        settle(page)
        page.evaluate("()=>document.querySelector('#bar1').scrollIntoView({block:'end',inline:'start'})")  # a pan down
        settle(page)
        before = page.evaluate(VVIEW)
        self.assertEqual(before["s"], 2)
        self.assertGreater(before["t"], 100, before)
        word = WORD % (2, "채택")
        x, y = page.evaluate(CENTRE, word)  # in the layout's px (a locator's box is the zoomed view's)
        seen = page.evaluate(
            "()=>[visualViewport.offsetLeft,visualViewport.offsetTop,visualViewport.width,visualViewport.height]"
        )
        self.assertTrue(seen[0] <= x <= seen[0] + seen[2] and seen[1] <= y <= seen[1] + seen[3], (x, y, seen))
        cdp = page.context.new_cdp_session(page)
        # a touch point is in CSS px from the visual viewport's top left here (the view's own offset taken off)
        cdp.send(
            "Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x - seen[0], "y": y - seen[1]}]}
        )
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_function("()=>OPEN_ALL.some(p=>verdictOf(p)==='채택')", timeout=5000)
        settle(page)
        self.assertEqual(page.evaluate(VVIEW), before)

    def test_a_press_right_after_a_long_press_keeps_the_fold_until_its_own_click(self):
        """390x844, the reason typed on page 2's line in its place (the fold on): a long press on the pressed word, then
        within its 500ms wait a second press held 700ms on the same word (a pen or a mouse: its focus moves at the press,
        its click comes at the release). The word stays where the press came down until its click is handled, and the
        click takes the verdict back. The long press's swallowed click left its wait running, which let the fold go under
        the second press - the name came back, the word moved 22px and the click fell on the line."""
        page = self.phone(in_place=True)
        a = self.press_page(page, 2, "보류")
        page.evaluate(END_CHIPS)
        settle(page)
        open_reason(page, 2, tap=True)
        page.keyboard.type("길게 누른 뒤 누름")
        settle(page)
        word = WORD % (2, "보류")
        x, y = page.evaluate(CENTRE, word)
        top = "s=>Math.round(document.querySelector(s).getBoundingClientRect().top)"
        page.evaluate(
            """s=>{window.__at={}; document.addEventListener('click',e=>{window.__at.click=Math.round(document.querySelector(s).getBoundingClientRect().top);
              window.__at.on=!!e.target.closest&&!!e.target.closest(s);},true);}""",
            word,
        )
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        page.wait_for_timeout(800)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(100)
        self.assertEqual(set(self.pins()), {a})  # the long press pressed nothing
        down = page.evaluate(top, word)
        page.mouse.move(x, y)
        page.mouse.down()
        page.wait_for_timeout(700)  # past the long press's 500ms wait
        held = page.evaluate(top, word)
        page.mouse.up()
        page.wait_for_function("id=>!OPEN_ALL.some(p=>p.id===id)", arg=a, timeout=5000)
        at = page.evaluate("window.__at")
        self.assertEqual((held, at["click"], at["on"]), (down, down, True), at)

    def test_a_pass_that_throws_in_a_zoomed_view_gives_the_anchoring_back(self):
        """At page scale 2 the measure pass holds the PDF area's anchoring off (overflow-anchor: none). A step that throws
        inside the pass still gives it back, and the pages are not left measuring (#doc.pv-measure); an area that had a
        value of its own gets that value back. Restored only on the pass's normal end, it stayed off for good."""
        page = self.phone()
        page.context.new_cdp_session(page).send("Emulation.setPageScaleFactor", {"pageScaleFactor": 2})
        settle(page)
        after = """v=>{const L=document.querySelector('#left'); L.style.removeProperty('overflow-anchor'); if(v)L.style.setProperty('overflow-anchor',v);
          const need=window.measureStateNeed; let threw=false; window.measureStateNeed=()=>{throw new Error('a step that throws');};
          try{fitPageLines([...document.querySelectorAll('#doc .pv')]);}catch(e){threw=true;} finally{window.measureStateNeed=need;}
          return [threw,L.style.getPropertyValue('overflow-anchor'),document.querySelector('#doc').classList.contains('pv-measure')];}"""
        self.assertEqual(page.evaluate(after, ""), [True, "", False])
        self.assertEqual(page.evaluate(after, "auto"), [True, "auto", False])

    def test_a_press_whose_window_loses_the_focus_lets_the_fold_go(self):
        """390x844, the reason typed on page 2's line (the fold on): a press held on the line's word while the focus moves
        to the word, then the window loses the focus (or is hidden) and the press is let go outside it - no pointerup or
        pointercancel comes. The fold goes at once (body.pv-typing off, the figure name back); it stayed for good."""
        for how, key in (
            ("blur", "보류"),
            ("hidden", "채택"),
        ):  # a word per run: the line keeps the first run's verdict
            with self.subTest(how=how):
                page = self.phone(in_place=True)
                self.press_page(page, 2, key)
                page.evaluate(END_CHIPS)
                settle(page)
                open_reason(page, 2, tap=True)
                page.keyboard.type("창을 떠난 누름")
                settle(page)
                word = WORD % (2, key)
                x, y = page.evaluate(CENTRE, word)
                page.mouse.move(x, y)
                page.mouse.down()  # the focus moves to the word; the fold holds for the press
                settle(page)
                self.assertTrue(page.evaluate("document.body.classList.contains('pv-typing')"))
                if how == "blur":
                    page.evaluate("()=>window.dispatchEvent(new Event('blur'))")
                else:
                    page.evaluate(
                        """()=>{Object.defineProperty(document,'visibilityState',{get:()=>'hidden',configurable:true});
                          document.dispatchEvent(new Event('visibilitychange'));}"""
                    )
                page.wait_for_function("()=>!document.body.classList.contains('pv-typing')", timeout=3000)

    def test_a_description_wraps_between_korean_words_and_breaks_only_a_token_too_long_for_it(self):
        """390x844: the pressed word's description in Korean wraps between words, never inside one ('판정 취/소)' broke a
        word), at every width the box may have; an English token wider than the box still breaks inside the box rather
        than running past it."""
        page = self.phone()
        # every pair of Hangul syllables side by side stays on one row, at each width the box may have from 120 to 300px
        split = """t=>{const tip=document.getElementById('tip'),el=document.querySelector('#doc .pv .vd-b'),H=/[가-힣]/; let bad=null;
          for(let w=120;w<=300&&!bad;w+=4){tip.style.maxWidth=w+'px'; showTipText(el,t); const n=tip.firstChild,rows=new Set();
            const top=i=>{const r=document.createRange(); r.setStart(n,i); r.setEnd(n,i+1); const y=Math.round(r.getBoundingClientRect().top); rows.add(y); return y;};
            for(let i=0;i+1<t.length&&!bad;i++)if(H.test(t[i])&&H.test(t[i+1])&&top(i)!==top(i+1))bad={w,at:t.slice(Math.max(0,i-2),i+3)};
            if(!bad&&rows.size<2&&w<200)bad={w,rows:rows.size};}
          tip.style.maxWidth=''; hideTip(); return bad;}"""
        ko = "지금 판정입니다 · 다시 누르면 이 판정을 거둡니다(판정 취소) · 처리된 판정은 카드의 [지우기]로 거둡니다"
        self.assertIsNone(page.evaluate(split, ko))
        long = """t=>{const tip=document.getElementById('tip'); showTipText(document.querySelector('#doc .pv .vd-b'),t); const b=tip.getBoundingClientRect();
          const r=document.createRange(); r.selectNodeContents(tip.firstChild); const rows=new Set([...r.getClientRects()].map(x=>Math.round(x.top))).size;
          return {inside:tip.scrollWidth<=tip.clientWidth+1&&b.right<=innerWidth, rows};}"""
        got = page.evaluate(long, "pins/" + "x" * 90 + ".json")
        self.assertTrue(got["inside"] and got["rows"] > 1, got)
