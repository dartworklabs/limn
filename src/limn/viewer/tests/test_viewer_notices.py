"""Messages in context, with no toast (issue #167, docs/handbook/viewer.md §알림 자리).

The viewer has no toast. A success is silent unless it can be undone, and then its undo is where the action was: a chip
'저장됨 [되돌리기]' on the new pin's mark (there with the phone's sheet folded), a row in a deleted card's place. Errors and
conflicts are banners on top of the panel or section concerned, with their action - a failed save right above the save
row, whose button reads [다시 저장]. Background events and first-visit hints go to the status line (on the desktop the
line under the status chips), a background event also with a red dot on the chip that leads to it.

The pure rules run under node with the served functions; the flows run in Chromium against the in-process server
(helpers_browser.BrowserBase) on a phone (411x908, DPR 2.63, touch) and a desktop (1440x900).

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_notices.py
"""

import json
import unittest

from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.listing.projection import pin_state
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, edit_stored, extract_js_fn, find_record, js_i18n, ps, run_node, trash_records
from helpers_access import ALICE, BOB_ACTOR, actor
from helpers_authority import post_authority
from helpers_browser import BrowserBase, settle, until
from helpers_notices import COUNT_CONFIRMS, SCREENS, SEEN, WATCH_TOASTS, node_or_skip

A = actor(ALICE)


class PureRules(unittest.TestCase):
    """The decisions of platform/notices.ts and of the places that call it, run under node with the served functions."""

    def setUp(self):
        """Skip without node."""
        node_or_skip(self)

    def run_js(self, names, body, lang="ko"):
        """Run body after the served functions names (and the Korean or English message functions); its JSON output."""
        return json.loads(run_node("\n".join([js_i18n(lang)] + [extract_js_fn(n) for n in names] + [body])))

    def test_a_message_splits_into_title_and_description_at_the_first_dash_else_the_first_dot(self):
        """'— ' wins over ' · ' (a notification's title keeps its '핀 #10 · 본문'); one without either is all title."""
        got = self.run_js(
            ["splitMessage"],
            "console.log(JSON.stringify(['핀 #3 저장됨 · pins.md 갱신','핀 저장 실패 — 서버에 닿지 않습니다','복사함',"
            "'핀 #10 · 본문 — 서준님이 불렀습니다: 봐 주세요',null].map(splitMessage)));",
        )
        self.assertEqual(
            got,
            [
                ["핀 #3 저장됨", "pins.md 갱신"],
                ["핀 저장 실패", "서버에 닿지 않습니다"],
                ["복사함", ""],
                ["핀 #10 · 본문", "서준님이 불렀습니다: 봐 주세요"],
                ["", ""],
            ],
        )

    def test_one_event_on_two_paths_is_shown_once_and_the_notification_path_wins(self):
        """noticeDupe: a later list-comparison message (rank 1) for an event the notification path (rank 2) already shows
        is suppressed; a notification-path message replaces the list comparison's; the same path's next event, a message
        without keys and one older than 8 seconds are never suppressed."""
        got = self.run_js(
            ["noticeDupe"],
            """const now=100000,m=(keys,rank,at)=>({keys,rank,at:at===undefined?now-1000:at});
            const rv1=m(['review_requested:37'],1),rv2=m(['review_requested:37'],2),old=m(['review_requested:37'],2,now-9000);
            const r=[noticeDupe([rv1],['review_requested:37'],2,now),noticeDupe([rv2],['review_requested:37'],1,now),
              noticeDupe([rv2],['review_requested:37'],2,now),noticeDupe([rv2],[],1,now),noticeDupe([old],['review_requested:37'],1,now),
              noticeDupe([rv2],['reopened:37'],1,now)];
            console.log(JSON.stringify(r.map(x=>[x.skip,x.drop.length])));""",
        )
        self.assertEqual(got, [[False, 1], [True, 0], [False, 0], [False, 0], [False, 0], [False, 0]])

    def test_a_banner_goes_to_the_open_trash_then_its_named_place_then_the_composer_or_the_panel(self):
        """bannerHost: the open Trash takes every banner (the page under it is inert); otherwise the named host; a call
        naming none goes to the composer while one is open, else to the top of the panel."""
        got = self.run_js(
            ["bannerHost"],
            """console.log(JSON.stringify([bannerHost('review',{trashOpen:true,composerOpen:true}),
              bannerHost('review',{trashOpen:false,composerOpen:true}),bannerHost(undefined,{trashOpen:false,composerOpen:true}),
              bannerHost(undefined,{trashOpen:false,composerOpen:false}),bannerHost('line',{trashOpen:false,composerOpen:false})]));""",
        )
        self.assertEqual(got, ["trash", "review", "composer", "list", "line"])

    def test_an_undo_stays_where_it_happened_only_while_that_place_is_on_screen(self):
        """offerSeen: a row or a card note needs the panel open and its section expanded, a Trash row the Trash open; a
        chip is decided by its mark (always true here). Anything else would leave an undo nobody can press."""
        got = self.run_js(
            ["offerSeen"],
            """const v=(s,e,t)=>({sideOpen:s,secOpen:e,trashOpen:t});
            console.log(JSON.stringify([offerSeen('row',v(true,true,false)),offerSeen('row',v(false,true,false)),
              offerSeen('card',v(true,false,false)),offerSeen('trash',v(true,true,false)),offerSeen('trash',v(false,false,true)),
              offerSeen('chip',v(false,false,false))]));""",
        )
        self.assertEqual(got, [True, False, False, False, True, True])

    def test_a_dot_marks_pin_n_only_while_the_panel_is_closed_and_review_m_always(self):
        """noticeDot and notifyDot: [핀 N]'s dot only with the panel closed (an open panel shows the list); [검토 M]'s
        always; a notification's review request marks [검토 M], another event on this document [핀 N], one on another
        document nothing."""
        got = self.run_js(
            ["noticeDot", "notifyDot"],
            """console.log(JSON.stringify([noticeDot('side',true),noticeDot('side',false),noticeDot('rv',true),noticeDot('',false),
              notifyDot('review_requested',false),notifyDot('mention',true),notifyDot('dropped',false)]));""",
        )
        self.assertEqual(got, ["", "side", "rv", "", "rv", "side", ""])

    def test_the_desktop_line_shows_only_messages_and_no_changes(self):
        """statusShown: the compact bands show every status item; the desktop's line only the messages and a rebuild's
        'no changes' - its chips already say the build, connection, sync, staleness and PNG."""
        got = self.run_js(
            ["statusShown"],
            """const L=['notice','failed','building','unchanged','stale','png'].map(kind=>({kind}));
            console.log(JSON.stringify([statusShown(L,false).map(i=>i.kind),statusShown(L,true).map(i=>i.kind)]));""",
        )
        self.assertEqual(got, [["notice", "failed", "building", "unchanged", "stale", "png"], ["notice", "unchanged"]])

    def test_two_boxes_meet_only_when_they_overlap_more_than_an_edge(self):
        """boxesMeet, the test that sends a chip under the select bar to the status line: overlapping boxes meet; boxes
        that only touch along an edge, or lie apart, do not."""
        got = self.run_js(
            ["boxesMeet"],
            """const b=(left,top,right,bottom)=>({left,top,right,bottom}),bar=b(10,10,110,50);
            console.log(JSON.stringify([boxesMeet(b(50,40,90,80),bar),boxesMeet(b(50,50,90,80),bar),boxesMeet(b(110,20,150,40),bar),
              boxesMeet(b(0,0,5,5),bar),boxesMeet(b(0,0,200,200),bar)]));""",
        )
        self.assertEqual(got, [True, False, False, False, True])

    def test_the_line_puts_its_messages_after_a_failure_and_before_the_rest(self):
        """statusList: the line's messages that are not errors (newest first) come after a build failure and a lost
        connection - errors outrank information - and before every other build and sync item."""
        got = self.run_js(
            ["statusProgress", "statusList"],
            """const n1={n:1},n2={n:2};
            const L=statusList({notices:[n2,n1],build:null,buildErr:{state:'fail'},offline:true,sync:null,stale:true,png:false,canRebuild:true,unchanged:null});
            console.log(JSON.stringify(L.map(i=>i.kind+(i.notice?i.notice.n:''))));""",
        )
        self.assertEqual(got, ["failed", "offline", "notice2", "notice1", "stale"])

    def test_a_confirm_conflict_warns_when_closed_again_and_informs_when_already_done(self):
        """confirmConflictKind follows confirmConflictText's rule: a pin still awaiting review (or none, an older server)
        is a warning that asks for a look; a pin a person already closed to done is information with nothing to do."""
        got = self.run_js(
            ["pinState", "confirmConflictText", "confirmConflictKind"],
            """const P=[{id:7,state:'review'},null,{id:7,state:'done'},{id:7,done:true}];
            console.log(JSON.stringify(P.map(p=>[confirmConflictKind(p),confirmConflictText(7,p)])));""",
        )
        self.assertEqual(
            got,
            [
                ["warn", "핀 #7 은 다시 닫혔습니다 — 새 결과를 보고 확인하세요"],
                ["warn", "핀 #7 은 다시 닫혔습니다 — 새 결과를 보고 확인하세요"],
                ["info", "핀 #7 은 이미 완료로 닫혔습니다 — 확인할 것이 없습니다"],
                ["info", "핀 #7 은 이미 완료로 닫혔습니다 — 확인할 것이 없습니다"],
            ],
        )


class NoticeFlows(BrowserBase):
    """Each class of message where it now lives, on the phone and the desktop."""

    WHO = ALICE

    def view(self, screen, init=SEEN, n_open=0):
        """The viewer on screen as Alice, with the toast watch and init (hints seen unless a test passes others)."""
        page = self._page = self.open(n_open, init=WATCH_TOASTS + ";" + init, **SCREENS[screen])
        return page

    def pin(self, lo, note):
        """An open pin by Alice on page 1, lines lo..lo+1, with a box where the mark is drawn; its id."""
        frac = [0.1, 0.05 + 0.1 * (lo % 7), 0.6, 0.03]
        return add_pin(
            {"file": str(self.main), "lo": lo, "hi": lo + 1, "page": 1, "note": note, "frac": frac}, A
        ).record["id"]

    def agent_close(self, pid, reply="고쳤습니다"):
        """The agent closes pin pid (to review) with a reference."""
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.close_pin(
            pid, post_authority(store, dict(LOCAL_ACTOR), "close", pid), CloseRequest(reply=reply, ref="abc1234")
        )

    def state(self, pid):
        """Pin pid's state on the server, or None once it is gone."""
        rec = find_record(ps.APP.snapshot_pins(), pid)
        return pin_state(rec) if rec else None

    def no_toast(self, page):
        """No toast-like element was ever added, and none is on the page."""
        self.assertEqual(page.evaluate("TOASTS_SEEN"), [])
        self.assertFalse(page.evaluate("!!document.querySelector('#toasts,#coach,.toast')"))

    def compose(self, page, note):
        """A selection on page 1 (the test server answers the pick) with note typed in."""
        page.evaluate("LAST_POINTER='mouse'; pick({page:1,x0:10,y0:10,x1:200,y1:60})")
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo", timeout=8000)
        page.fill("#note", note)

    def centred(self, page, sel):
        """The vertical distance between the centres of sel's text block (.nt-t) and its buttons (.nt-acts)."""
        return page.evaluate(
            "(()=>{const e=document.querySelector(%s),t=e.querySelector('.nt-t').getBoundingClientRect(),"
            "a=e.querySelector('.nt-acts').getBoundingClientRect();return Math.abs((t.top+t.bottom)/2-(a.top+a.bottom)/2);})()"
            % json.dumps(sel)
        )

    def hit(self, page, sel):
        """The height of the press area of sel: its own box or its ::after, whichever is taller (touch draws ::after)."""
        return page.evaluate(
            "(()=>{const b=document.querySelector(%s),a=getComputedStyle(b,'::after');"
            "return Math.max(b.getBoundingClientRect().height,a.content!=='none'?parseFloat(a.height)||0:0);})()"
            % json.dumps(sel)
        )

    def test_a_swallowed_click_still_dismisses_the_notice_without_opening_help(self):
        """A long press consumes the control's click after the status line sees the outside press."""
        page = self.view("phone")
        result = page.evaluate("""() => {
          const notice = lineNote('Temporary notice', NOTICE_KIND.INFO, null, {life: NOTICE_LIFE.CLICK});
          setSwallowClick(Date.now() + 900);
          const click = new MouseEvent('click', {bubbles: true, cancelable: true});
          document.querySelector('[data-act="help"]').dispatchEvent(click);
          return [NOTICES.has(notice.n), click.defaultPrevented, document.querySelector('#help').open];
        }""")
        self.assertEqual(result, [False, True, False])

    def test_the_main_flows_never_create_a_toast(self):
        """Red first for #167: saving, its undo, a failed save, deleting, completing, confirming, replying, discarding a
        selection, a background close and the first-visit hint run on both screens, and no #toasts, #coach or .toast
        element is ever added or present."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                keep, rv = self.pin(4, "남길 핀"), self.pin(8, "검토할 핀")
                self.agent_close(rv)
                page = self.view(screen, init="", n_open=1)
                self.compose(page, "첫 메모")
                page.evaluate("savePin()")
                settle(page)
                page.evaluate("dropPin(%d,false)" % keep)
                settle(page)
                page.evaluate("restorePin(%d)" % keep)
                settle(page)
                page.evaluate("closePin(%d)" % keep)
                settle(page)
                page.evaluate("confirmPin(%d)" % rv)
                page.evaluate("flushDeferred()")
                settle(page)
                self.compose(page, "버릴 메모")
                page.evaluate("discardSelection()")
                page.route("**/api/pin", lambda r: r.abort())
                self.compose(page, "실패할 메모")
                page.evaluate("savePin()")
                settle(page)
                other = self.pin(12, "에이전트가 닫을 핀")
                page.evaluate("loadPins()")
                settle(page)
                self.agent_close(other)
                page.evaluate("loadPins()")
                settle(page)
                self.no_toast(page)

    def test_dismiss_or_wait_out_a_hovered_save_chip_without_removing_the_pin(self):
        """A saved mark survives both explicit dismissal and the bounded hover window."""
        for close in (True, False):
            with self.subTest(close=close):
                page = self.view("desktop")
                self.compose(page, "검토해 주세요")
                page.click("#btn-save")
                chip = page.locator(".mark .nt-chip")
                chip.wait_for()
                pid = page.locator(".mark:has(.nt-chip)").get_attribute("data-pin")
                if close:
                    chip.locator(".nt-x").click()
                else:
                    chip.hover()
                    page.evaluate(
                        "()=>NOTICES.forEach(n=>{if(n.place==='chip'){n.at=Date.now()-NOTICE_MS-4100; n.hover=true; armNotice(n);}})"
                    )
                chip.wait_for(state="detached", timeout=2000)
                self.assertTrue(page.is_visible(f'.mark[data-pin="{pid}"]'))
                page.close()

    def test_a_save_offers_its_undo_on_the_new_mark_even_with_the_sheet_folded(self):
        """Saved: a chip '저장됨 [되돌리기]' on the new pin's mark, nothing in the list; on the phone the sheet folds after the
        save and the chip is on screen above it, pressable. It is read out whole, its text and button centred, its
        button a 44px hit on touch. [되돌리기] takes the pin back (to the Trash) and reopens the composer with the note."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                page = self.view(screen)
                self.compose(page, "초록을 줄여 주세요")
                page.click("#btn-save")
                page.wait_for_selector(".mark .nt-chip")
                pid = page.evaluate("+document.querySelector('.mark:has(.nt-chip)').dataset.pin")
                chip = page.locator(".mark .nt-chip")
                self.assertEqual(chip.locator(".nt-ti").inner_text(), "저장됨")
                self.assertEqual(chip.locator("[data-act=notice-act]").inner_text(), "되돌리기")
                self.assertEqual(page.locator("#list .nt").count(), 0)
                self.assertIn("핀 #%d 저장됨" % pid, page.inner_text("#sr-news"))
                self.assertLessEqual(self.centred(page, ".mark .nt-chip"), 0.5)
                if screen == "phone":
                    self.assertFalse(page.evaluate("SIDE_OPEN"))  # the sheet folded after the save
                    self.assertTrue(
                        page.evaluate(
                            "(()=>{const b=document.querySelector('.mark .nt-chip [data-act=notice-act]').getBoundingClientRect();"
                            "const e=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);"
                            "return !!e&&!!e.closest('.nt-chip')&&b.bottom<=document.getElementById('right').getBoundingClientRect().top;})()"
                        )
                    )
                    self.assertGreaterEqual(self.hit(page, ".mark .nt-chip [data-act=notice-act]"), 44)
                    self.assertGreaterEqual(
                        page.evaluate(
                            "parseFloat(getComputedStyle(document.querySelector('.mark .nt-chip')).fontSize)"
                        ),
                        12,
                    )
                chip.locator("[data-act=notice-act]").click()
                page.wait_for_selector("#composer:not([hidden])")
                settle(page)
                self.assertEqual(page.input_value("#note"), "초록을 줄여 주세요")
                self.assertIsNone(self.state(pid))
                self.assertIn(pid, [r["id"] for r in trash_records()])
                self.assertEqual(page.locator(".nt-chip").count(), 0)
                self.no_toast(page)

    def test_a_failed_save_keeps_its_draft_when_another_pin_on_the_page_has_the_same_note(self):
        """A concurrent pin by this author with the same text is never offered for undo."""
        page = self.view("desktop")
        self.compose(page, "Check wording")
        other = []

        def fail_save(route):
            """Let another request save a similar pin before the original fails."""
            other.append(self.pin(12, "Check wording"))
            route.abort()

        page.route("**/api/pin", fail_save, times=1)
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving")
        self.assertTrue(page.is_visible("#composer"))
        self.assertEqual(page.input_value("#note"), "Check wording")
        self.assertTrue(page.inner_text("#btn-save").startswith("다시 저장"))
        self.assertEqual(page.locator(".mark .nt-chip").count(), 0)
        self.assertEqual(self.state(other[0]), "open")

    def test_retry_after_both_answers_were_lost_reuses_only_an_unchanged_request(self):
        """Losing the write and lookup replies cannot duplicate a retry or discard an edited request."""
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.tearDown()
                self.setUp()
                page = self.view("desktop")
                self.compose(page, "Check wording")
                page.evaluate("clearInterval(LIGHT_TIMER)")

                def lose_answer(route):
                    """Deliver both the write and its lookup without returning either answer to the viewer."""
                    self.answer(route.request)
                    route.abort()

                page.route("**/api/pin", lose_answer, times=2)
                page.click("#btn-save")
                page.wait_for_selector("#c-actions .nt-banner.nk-err")
                self.assertEqual(len(ps.APP.snapshot_pins()), 1)
                if changed:
                    page.fill("#note", "Check figures")
                page.click("#btn-save")
                page.wait_for_selector(".mark .nt-chip")
                rows = [pin.record for pin in ps.APP.snapshot_pins()]
                self.assertEqual(
                    [r["note"] for r in rows], ["Check wording", "Check figures"] if changed else ["Check wording"]
                )
                self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(rows[-1]["id"]))

    def test_an_empty_save_answer_recovers_the_write_without_erasing_a_later_edit(self):
        """Even when only a response head arrives, the key recovers the saved pin while newer text stays a draft."""
        page = self.view("desktop")
        self.compose(page, "Check wording")
        pending = []
        page.route("**/api/pin", lambda route: pending.append(route), times=1)
        with page.expect_request("**/api/pin"):
            page.click("#btn-save")
        page.fill("#note", "Check wording and figures")
        route = pending[0]
        saved = json.loads(self.answer(route.request)["body"])["id"]
        route.fulfill(status=200, body="")
        page.wait_for_function("!COMPOSE.saving")
        self.assertEqual(page.input_value("#note"), "Check wording and figures")
        self.assertEqual(page.locator('.mark[data-pin="%d"] .nt-chip' % saved).count(), 1)

    def test_a_lost_answer_offers_undo_only_for_the_pin_the_request_created(self):
        """The original write landed. A concurrent look-alike stays open when the user undoes that write."""
        page = self.view("desktop")
        self.compose(page, "Check wording")
        created = []

        def lose_answer(route):
            """Let another write finish, then deliver the save and lose its response."""
            created.append(self.pin(12, "Check wording"))
            created.append(json.loads(self.answer(route.request)["body"])["id"])
            route.abort()

        page.route("**/api/pin", lose_answer, times=1)
        page.click("#btn-save")
        page.wait_for_selector(".mark .nt-chip")
        other, saved = created
        self.assertEqual(page.get_attribute(".mark:has(.nt-chip)", "data-pin"), str(saved))
        page.click(".mark .nt-chip [data-act=notice-act]")
        settle(page)
        self.assertEqual(self.state(other), "open")
        self.assertIn(saved, [r["id"] for r in trash_records()])
        self.assertEqual(page.input_value("#note"), "Check wording")

    def test_a_failed_save_says_so_above_the_save_row_and_the_button_saves_again(self):
        """The server cannot be reached: an alert banner right above the save row ('핀 저장 실패 · 서버에 닿지 않습니다'),
        the note kept, [핀 저장] reading [다시 저장]. Once the server answers, [다시 저장] saves, the banner goes and the
        button reads [핀 저장] again."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                page = self.view(screen)
                page.route("**/api/pin", lambda r: r.abort())
                self.compose(page, "저장이 실패할 메모")
                page.click("#btn-save")
                banner = page.locator("#c-actions > .nt-banner.nk-err")
                banner.wait_for(state="visible")
                self.assertEqual(banner.get_attribute("role"), "alert")
                self.assertEqual(banner.locator(".nt-ti").inner_text(), "핀 저장 실패")
                self.assertEqual(banner.locator(".nt-d").inner_text(), "서버에 닿지 않습니다")
                self.assertTrue(page.inner_text("#btn-save").startswith("다시 저장"))
                self.assertEqual(page.input_value("#note"), "저장이 실패할 메모")
                geo = page.evaluate(
                    "(()=>{const b=document.querySelector('#c-actions > .nt-banner').getBoundingClientRect(),"
                    "s=document.getElementById('btn-save').getBoundingClientRect();return [b.bottom,s.top,b.left,b.right,innerWidth];})()"
                )
                self.assertLessEqual(geo[0], geo[1])  # right above the save row
                if screen == "phone":
                    self.assertAlmostEqual(geo[2], 12, delta=0.5)  # the phone's 12px edges
                    self.assertAlmostEqual(geo[4] - geo[3], 12, delta=0.5)
                self.assertLessEqual(self.centred(page, "#c-actions > .nt-banner"), 0.5)
                page.unroute("**/api/pin")
                page.click("#btn-save")
                page.wait_for_selector(".mark .nt-chip")
                settle(page)
                self.assertEqual(page.locator(".nt-banner").count(), 0)
                self.assertTrue(page.inner_text("#btn-save").startswith("핀 저장"))
                self.no_toast(page)

    def hold_successful_close(self, page, button, url):
        """Apply the close once and return its intercepted route for the caller to abort after competing writes."""
        held = []
        page.route(url, lambda route: held.append(route), times=1)
        page.click(button)
        # Playwright can emit the request before it dispatches the route. Pump events until the route itself arrives.
        until(page, lambda: page.evaluate("true") and held)
        self.assertEqual(self.answer(held[0].request)["status"], 200)
        return held[0]

    def lose_close_and_hold_lists(self, page, button, url):
        """Apply the close once and lose its answer, with the list read after it held: that list would show the pin
        closed and end the failure (pins/flow-unanswered.ts). Returns what lets the list go, once [다시 시도] is pressed."""
        held, let_go = [], []
        page.route("**/api/pins?**", lambda route: route.fallback() if let_go else held.append(route))
        self.hold_successful_close(page, button, url).abort()
        until(page, lambda: page.evaluate("true") and held)

        def release():
            """Answer the held list and every later one."""
            let_go.append(True)
            for route in held:
                route.fallback()

        return release

    def test_close_and_retry_keep_the_revision_seen_before_another_person_claimed_the_pin(self):
        """An unseen claim blocks the first close. A claim on a reopened pin also blocks a lost close's retry."""
        for retry in (False, True):
            with self.subTest(retry=retry):
                self.tearDown()
                self.setUp()
                self.check_stale_close(retry)

    def check_stale_close(self, retry):
        """For the retry, let the first close land and the new claim reach the card before pressing [다시 시도]."""
        pid = self.pin(6, "Check wording")
        store = ps.APP.pin_claims.context().store
        if retry:
            ps.APP.pin_claims.claim_pin(pid, post_authority(store, A, "claim", pid), 30)
        page = self.view("desktop", n_open=1)
        page.evaluate("clearInterval(LIGHT_TIMER); OPEN_CARDS.add(%d); drawPins()" % pid)
        rev = page.evaluate("OPEN_ALL[0].rev")
        close = '#pins .pin[data-id="%d"] [data-act=close]' % pid
        url = "**/api/pins/%d/close" % pid
        if retry:
            held = self.hold_successful_close(page, close, url)
            self.assertEqual(self.state(pid), "done")
            ps.APP.pin_lifecycle.reopen_pin(pid, post_authority(store, BOB_ACTOR, "reopen", pid))
        ps.APP.pin_claims.claim_pin(pid, post_authority(store, BOB_ACTOR, "claim", pid), 30)
        claimed = find_record(ps.APP.snapshot_pins(), pid)
        self.assertEqual(claimed["claimed_by"]["login"], BOB_ACTOR["login"])
        if retry:
            held.abort()
            page.wait_for_function("rev => OPEN_ALL[0]?.rev === rev", arg=claimed["rev"])
        with page.expect_response(url) as answer:
            page.click('.nt-banner [data-act=notice-act]:has-text("다시 시도")' if retry else close)
        settle(page)
        self.assertEqual(self.state(pid), "open")
        self.assertEqual(find_record(ps.APP.snapshot_pins(), pid), claimed)
        self.assertEqual(answer.value.status, 409)
        self.assertEqual(answer.value.request.post_data_json, {"base_rev": rev})
        if retry:
            self.assertEqual(held.request.post_data_json, {"base_rev": rev})
        self.assertEqual(page.evaluate("OPEN_ALL[0].rev"), claimed["rev"])
        self.assertTrue(page.is_visible("#pins .pin.claimed"))
        self.assertIn("최신 값을 불러왔습니다", page.inner_text(".nt-banner"))
        self.assertEqual(page.locator("#pins .nt-row, .nt-banner [data-act=notice-act]").count(), 0)

    def test_already_closed_answers_only_offer_undo_for_the_original_close(self):
        """A 200 can describe the original close, someone else's close, or a later close by the same account."""
        for case in ("original", "other login", "reclosed by agent", "reclosed by me"):
            with self.subTest(case=case):
                self.tearDown()
                self.setUp()
                self.check_already_closed(case)

    def check_already_closed(self, case):
        """Let the server return a real no-op 200 to a stale card or to a retry after a lost response."""
        pid = self.pin(6, "Check wording")
        store = ps.APP.pin_lifecycle.context().store
        page = self.view("desktop", n_open=1)
        page.evaluate("clearInterval(LIGHT_TIMER); OPEN_CARDS.add(%d); drawPins()" % pid)
        rev = page.evaluate("OPEN_ALL[0].rev")
        button = '#pins .pin[data-id="%d"] [data-act=close]' % pid
        url = "**/api/pins/%d/close" % pid
        if case == "other login":
            ps.APP.pin_lifecycle.close_pin(pid, post_authority(store, BOB_ACTOR, "close", pid), CloseRequest())
        else:
            retry = '.nt-banner [data-act=notice-act]:has-text("다시 시도")'
            if case == "original":
                release = self.lose_close_and_hold_lists(page, button, url)
            else:
                held = self.hold_successful_close(page, button, url)
                ps.APP.pin_lifecycle.reopen_pin(pid, post_authority(store, A, "reopen", pid))
                ps.APP.pin_claims.claim_pin(pid, post_authority(store, BOB_ACTOR, "claim", pid), 30)
                held.abort()
                page.wait_for_selector(retry)
                page.wait_for_function("OPEN_ALL[0]?.claimed_by")
                if case == "reclosed by me":
                    ps.APP.pin_lifecycle.close_pin(pid, post_authority(store, A, "close", pid), CloseRequest())
                else:
                    self.agent_close(pid)
            button = retry
        before = find_record(ps.APP.snapshot_pins(), pid)
        with page.expect_response(url) as answer:
            page.click(button)
        if case == "original":
            release()
        settle(page)
        self.assertEqual(answer.value.status, 200)
        self.assertEqual(answer.value.request.post_data_json, {"base_rev": rev})
        self.assertEqual(find_record(ps.APP.snapshot_pins(), pid), before)
        undo = page.locator('.nt-row [data-act=notice-act]:has-text("되돌리기")')
        if case == "original":
            self.assertEqual(undo.count(), 1)
            undo.click()
            settle(page)
            self.assertEqual(self.state(pid), "open")
        else:
            self.assertEqual(undo.count(), 0)
            self.assertIn("최신 값을 불러왔습니다", page.inner_text(".nt-banner"))
            self.assertEqual(page.evaluate("(REVIEW_ALL[0] || DONE_ALL[0]).rev"), before["rev"])

    def test_undo_reopens_only_the_close_that_created_the_row(self):
        """An undo survives a list refresh and a lost close response, but cannot undo a later close."""
        for case in ("unchanged", "reclosed", "retried and refreshed", "read failed"):
            with self.subTest(case=case):
                self.tearDown()
                self.setUp()
                self.check_close_undo(case)

    def check_close_undo(self, case):
        """Keep the undo row on screen while another writer acts, with or without a subsequent list refresh."""
        pid = self.pin(6, "Check wording")
        page = self.view("desktop", n_open=1)
        page.evaluate("clearInterval(LIGHT_TIMER); OPEN_CARDS.add(%d); drawPins()" % pid)
        button = '#pins .pin[data-id="%d"] [data-act=close]' % pid
        url = "**/api/pins/%d" % pid
        if case == "retried and refreshed":
            release = self.lose_close_and_hold_lists(page, button, url + "/close")
            button = '.nt-banner [data-act=notice-act]:has-text("다시 시도")'
        with page.expect_response(url + "/close") as answer:
            page.click(button)
        if case == "retried and refreshed":
            release()
        settle(page)
        self.assertEqual(answer.value.status, 200)
        closed = answer.value.json()["pin"]
        undo = page.locator('.nt-row [data-act=notice-act]:has-text("되돌리기")')
        self.assertTrue(undo.is_visible())
        if case in ("reclosed", "retried and refreshed"):
            store = ps.APP.pin_lifecycle.context().store
            ps.APP.pin_lifecycle.reopen_pin(pid, post_authority(store, BOB_ACTOR, "reopen", pid))
            ps.APP.pin_lifecycle.close_pin(pid, post_authority(store, BOB_ACTOR, "close", pid), CloseRequest())
            if case == "retried and refreshed":
                page.evaluate("loadPins()")
        elif case == "read failed":
            page.route(url, lambda route: route.abort(), times=1)
        before = find_record(ps.APP.snapshot_pins(), pid)
        shown = before["rev"] if case == "retried and refreshed" else closed["rev"]
        self.assertEqual(page.evaluate("DONE_ALL[0].rev"), shown)
        requests = []
        page.on("request", lambda request: requests.append(request))
        undo.click()
        settle(page)
        self.assertEqual(undo.count(), 0)
        # Servers that ignore base_rev still need the viewer to withhold stale writes.
        sent = [request.post_data_json for request in requests if request.url.endswith("/reopen")]
        self.assertEqual(sent, [{"base_rev": closed["rev"]}] if case == "unchanged" else [])
        if case == "unchanged":
            self.assertEqual(self.state(pid), "open")
            self.assertEqual(page.evaluate("OPEN_ALL[0].rev"), closed["rev"] + 1)
        else:
            self.assertEqual(find_record(ps.APP.snapshot_pins(), pid), before)
            self.assertEqual(page.evaluate("DONE_ALL[0].rev"), before["rev"])
            warning = "서버에 닿지 않습니다" if case == "read failed" else "최신 값을 불러왔습니다"
            self.assertIn(warning, page.inner_text(".nt-banner"))

    def test_undo_preserves_an_agent_close_between_the_pin_read_and_reopen(self):
        """A matching preflight cannot authorize undoing a newer result waiting for review."""
        pid = self.pin(6, "Check wording")
        page = self.view("desktop", n_open=1)
        page.evaluate("clearInterval(LIGHT_TIMER); OPEN_CARDS.add(%d); drawPins()" % pid)
        url = "**/api/pins/%d" % pid
        with page.expect_response(url + "/close") as closed:
            page.click('#pins .pin[data-id="%d"] [data-act=close]' % pid)
        revision = closed.value.json()["pin"]["rev"]
        self.assertEqual(revision, 1)
        settle(page)

        held = []
        page.route(url + "/reopen", lambda route: held.append(route), times=1)
        with page.expect_response(url) as read:
            page.click('.nt-row [data-act=notice-act]:has-text("되돌리기")')
        self.assertEqual(read.value.json()["pin"]["rev"], revision)
        until(page, lambda: page.evaluate("true") and held)
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.reopen_pin(pid, post_authority(store, BOB_ACTOR, "reopen", pid))
        self.agent_close(pid)
        reviewed = find_record(ps.APP.snapshot_pins(), pid)
        self.assertEqual(reviewed["rev"], 3)
        with page.expect_response(url + "/reopen") as answer:
            self.forward(held[0])
        settle(page)

        self.assertEqual(answer.value.request.post_data_json, {"base_rev": revision})
        self.assertEqual(answer.value.status, 409)
        self.assertEqual(find_record(ps.APP.snapshot_pins(), pid), reviewed)
        self.assertEqual(self.state(pid), "review")
        self.assertEqual(page.evaluate("REVIEW_ALL[0].rev"), reviewed["rev"])
        self.assertIn("최신 값을 불러왔습니다", page.inner_text(".nt-banner.nk-warn"))
        self.assertNotIn("완료를 되돌렸습니다", page.text_content("#sr-news"))
        self.assertEqual(page.locator(".nt-row [data-act=notice-act]").count(), 0)

    def conflict(self, screen, person):
        """Alice's [확인] on an agent-closed pin, then - while its undo is up - the pin closed again by the agent or by a
        person straight to done; [x] on the undo sends the confirm now. Returns (page, pin id)."""
        pid = self.pin(6, "D2 추정량을 한 줄로 설명해 주세요")
        self.agent_close(pid)
        # the close the card shows happened long ago, so the close made below (now) is another one (done_at differs)
        edit_stored(lambda rows: [r.update(done_at="2020-01-01 00:00:00") for r in rows if r["id"] == pid])
        page = self.view(screen, init=SEEN + ";" + COUNT_CONFIRMS)
        page.evaluate("setSide(true); selectSection('review'); OPEN_CARDS.add(%d); drawPins()" % pid)
        if screen == "phone":
            page.tap("#sheet-tabs [data-sec=review]")
        settle(page)
        page.click('#review-pins [data-id="%d"] [data-act=confirm]' % pid)
        row = page.locator("#review-pins .nt-row")
        row.wait_for(state="visible")
        self.assertEqual(page.evaluate("CONFIRMS"), [])
        store = ps.APP.pin_lifecycle.context().store
        who = A if person else dict(LOCAL_ACTOR)
        ps.APP.pin_lifecycle.reopen_pin(pid, post_authority(store, who, "reopen", pid))
        ps.APP.pin_lifecycle.close_pin(pid, post_authority(store, who, "close", pid), CloseRequest())
        row.locator("[data-act=notice-x]").click()
        page.wait_for_function("CONFIRMS.length===1")
        page.wait_for_selector(".nt-banner", timeout=10000)
        settle(page)
        return page, pid

    def test_a_confirm_of_a_pin_closed_again_by_the_agent_is_a_warning_on_the_review_section(self):
        """409 conflict with the pin awaiting review again: an alert banner under the review section's head, with the
        closed-again wording and [변경 보기] to look at the new result; the pin is still awaiting review."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                page, pid = self.conflict(screen, person=False)
                banner = page.locator("#sec-review > .nt-banner.nk-warn")
                self.assertEqual(banner.get_attribute("role"), "alert")
                self.assertEqual(banner.locator(".nt-ti").inner_text(), "핀 #%d 은 다시 닫혔습니다" % pid)
                self.assertEqual(banner.locator(".nt-d").inner_text(), "새 결과를 보고 확인하세요")
                self.assertEqual(banner.locator("[data-act=notice-act]").inner_text(), "변경 보기")
                self.assertEqual(self.state(pid), "review")
                self.no_toast(page)

    def test_a_confirm_of_a_pin_a_person_closed_to_done_says_there_is_nothing_to_confirm(self):
        """409 conflict with a done pin: an information banner (read out politely, not an alert) saying it was already
        closed and there is nothing to confirm - with no action - on top of the panel, as the review section is empty;
        nothing is confirmed."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                page, pid = self.conflict(screen, person=True)
                banner = page.locator("#list > .nt-banner.nk-info")
                self.assertIsNone(banner.get_attribute("role"))
                self.assertEqual(banner.locator(".nt-ti").inner_text(), "핀 #%d 은 이미 완료로 닫혔습니다" % pid)
                self.assertEqual(banner.locator(".nt-d").inner_text(), "확인할 것이 없습니다")
                self.assertEqual(banner.locator("[data-act=notice-act]").count(), 0)
                self.assertIn("확인할 것이 없습니다", page.inner_text("#sr-news"))
                self.assertFalse(page.evaluate("document.body.innerText.includes('다시 닫혔습니다')"))
                self.assertIsNone(find_record(ps.APP.snapshot_pins(), pid).get("confirmed_by"))
                self.no_toast(page)

    def test_a_background_close_counts_once_in_the_sheet_and_shows_on_the_desktop_line(self):
        """On the phone the review tab carries the count. The desktop also shows a message and action."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                pid = self.pin(5, "근거 수치를 넣어 주세요")
                page = self.view(screen, n_open=1)
                if screen == "phone":
                    self.assertFalse(page.evaluate("SIDE_OPEN"))
                self.agent_close(pid)
                page.evaluate("loadPins()")
                page.wait_for_function("LINE.length===1")
                settle(page)
                want = "#%d 이 검토 대기로 넘어왔습니다" % pid
                if screen == "phone":
                    self.assertFalse(page.is_visible("#status-dock"))
                    self.assertFalse(page.is_visible("#btn-rv"))
                    page.tap("#btn-side")
                    tab = page.locator("#sheet-tabs [data-sec=review]")
                    self.assertEqual(tab.locator("b").inner_text(), "1")
                    tab.tap()
                else:
                    self.assertIn(want, page.inner_text("#status .st-tx"))
                    self.assertIn(want, page.inner_text("#status .st-sr"))
                    self.assertEqual(page.get_attribute("#status .st-sr", "aria-live"), "polite")
                    geo = page.evaluate(
                        "[document.getElementById('bar2').getBoundingClientRect().bottom,document.getElementById('status-wide').getBoundingClientRect().top,"
                        "document.getElementById('status').closest('#status-wide')!==null]"
                    )
                    self.assertTrue(geo[2])
                    self.assertAlmostEqual(geo[0], geo[1], delta=0.5)  # the line right under the chip row
                    chip = "#sheet-tabs [data-sec=review]"
                    dot = page.evaluate(
                        "(()=>{const s=getComputedStyle(document.querySelector('%s'),'::before'),r=document.createElement('i');"
                        "r.style.background='var(--destructive)';document.body.appendChild(r);const want=getComputedStyle(r).backgroundColor;r.remove();"
                        "return [s.content,s.width,s.backgroundColor===want];})()" % chip
                    )
                    self.assertEqual(dot, ['""', "8px", True])  # a red 8px dot on the chip that leads there
                    self.assertTrue(page.evaluate("document.body.classList.contains('dot-rv')"))
                    page.click("#status [data-act=notice-act]")
                settle(page)
                self.assertFalse(page.evaluate("document.body.classList.contains('dot-rv')"))
                self.assertTrue(page.evaluate("SIDE_OPEN&&!document.getElementById('sec-review').hidden"))
                self.assertEqual(page.evaluate("LINE.length"), 0)
                self.no_toast(page)

    def test_a_delete_leaves_a_row_with_undo_in_the_cards_place(self):
        """[삭제]: the card goes and a row '핀 #N 삭제됨 · 휴지통에 30일 보관 [되돌리기]' takes its place between its
        neighbours, read out politely; its text and buttons centred and, on touch, its buttons 44px hits. [되돌리기]
        brings the pin back and the row goes; a later delete's row stays through a press elsewhere, and [x] takes it."""
        for screen in SCREENS:
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                first, mid, last = self.pin(3, "첫째"), self.pin(9, "둘째"), self.pin(15, "셋째")
                page = self.view(screen, n_open=3)
                page.evaluate("setSide(true); OPEN_CARDS.add(%d); drawPins()" % mid)
                settle(page)
                page.click('#pins .pin[data-id="%d"] [data-act=drop]' % mid)
                row = page.locator("#pins > .nt-row")
                row.wait_for(state="visible")
                settle(page)
                order = page.evaluate(
                    "[...document.querySelectorAll('#pins > :not(.day-line)')].map(e=>e.classList.contains('nt-row')?'row':e.dataset.id)"
                )
                self.assertEqual(order, [str(last), "row", str(first)])  # newest first, the list's default order
                self.assertEqual(row.locator(".nt-ti").inner_text(), "핀 #%d 삭제됨" % mid)
                self.assertEqual(row.locator(".nt-d").inner_text(), "휴지통에 30일 보관")
                self.assertIn("핀 #%d 삭제됨" % mid, page.inner_text("#sr-news"))
                self.assertLessEqual(self.centred(page, "#pins > .nt-row"), 0.5)
                if screen == "phone":
                    self.assertGreaterEqual(self.hit(page, "#pins > .nt-row [data-act=notice-act]"), 44)
                    self.assertGreaterEqual(self.hit(page, "#pins > .nt-row [data-act=notice-x]"), 44)
                self.assertIsNone(self.state(mid))
                row.locator("[data-act=notice-act]").click()
                page.wait_for_function("OPEN_ALL.some(p=>p.id===%d)" % mid)
                settle(page)
                self.assertEqual(self.state(mid), "open")
                self.assertEqual(page.locator(".nt-row").count(), 0)
                page.click('#pins .pin[data-id="%d"] [data-act=drop]' % mid)
                page.locator("#pins > .nt-row").wait_for(state="visible")
                page.evaluate("document.body.click()")  # a press elsewhere
                self.assertEqual(page.locator(".nt-row").count(), 1)
                page.locator("#pins > .nt-row [data-act=notice-x]").click()
                self.assertEqual(page.locator(".nt-row").count(), 0)
                self.no_toast(page)

    def test_a_first_visit_hint_goes_to_the_status_line_until_the_person_picks(self):
        """First visit: the hint for the device (long-press on touch, drag with a mouse) is on the status line, read out
        politely; making a selection does what it says, and it goes."""
        hints = {"phone": "PDF를 길게 누르면 그 문단을 고릅니다", "desktop": "PDF를 끌어서 고칠 곳을 고르세요"}
        for screen in SCREENS:
            with self.subTest(screen=screen):
                page = self.view(screen, init="")
                page.wait_for_selector("#status:not([hidden])")
                self.assertIn(hints[screen], page.inner_text("#status .st-sr"))
                self.assertTrue(page.locator("#status .st-tx").is_visible())
                self.assertEqual(page.evaluate("LINE[0].kind"), "info")
                self.compose(page, "")
                settle(page)
                self.assertEqual(page.evaluate("LINE.length"), 0)
                self.no_toast(page)


# The visible elements whose box meets the select mode's bar (#sel-bar), as 'tag#id.class', or null while the bar is not
# shown. Left out: the bar itself, what it holds and what holds it, the PDF it floats over (the scroller #left, whose top
# padding is the reserve under the bar, and the pages in it, which scroll under the bar by design) - but not a message drawn
# on the PDF (.nt, a save's chip) - and visually hidden live regions (.sr-only).
OVER_SEL_BAR = """() => {
  const bar = document.getElementById('sel-bar');
  if (!bar || !bar.getClientRects().length) return null;
  const b = bar.getBoundingClientRect(), out = [];
  for (const e of document.querySelectorAll('body *')) {
    if (e === bar || bar.contains(e) || e.contains(bar) || e.classList.contains('sr-only')) continue;
    if (e.closest('#left') && !e.closest('.nt')) continue;
    if (!e.getClientRects().length) continue;
    const s = getComputedStyle(e);
    if (s.visibility === 'hidden' || parseFloat(s.opacity) === 0) continue;
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    if (r.left < b.right && b.left < r.right && r.top < b.bottom && b.top < r.bottom)
      out.push(e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className.trim()
        ? '.' + e.className.trim().split(/\\s+/).join('.') : ''));
  }
  return out;
}"""


class SelectBarStaysClear(BrowserBase):
    """Nothing the viewer draws covers the touch select mode's bar (#sel-bar, 0.4.14): on the live 0.4.14 phone the
    first-visit hint chip (#coach) sat at the top of the screen over the bar. Hints now live on the status line at the
    bottom, and a save's chip whose box would meet the bar takes its undo to the status line."""

    WHO = ALICE

    def select_mode_on(self, page):
        """Turns the select mode on with a tap on [⬚ 선택] and waits for its bar."""
        page.locator("#btn-select").tap()
        page.wait_for_function("document.body.classList.contains('selmode')")
        page.wait_for_selector("#sel-bar", state="visible")
        settle(page)

    def test_nothing_covers_the_select_bar_on_a_first_visit_phone(self):
        """411x908 touch, a first visit (fresh storage, so the first-visit hint is due), the select mode turned on: the bar
        shows and no other visible element's box meets it."""
        page = self.open(0, **SCREENS["phone"])
        self.select_mode_on(page)
        self.assertEqual(page.evaluate(OVER_SEL_BAR), [])

    def test_a_save_chip_never_sits_under_the_select_bar(self):
        """A save's chip on the phone, then the select mode on and the page scrolled so the new mark is under the bar: the
        chip leaves the PDF for the status line with its [되돌리기], and nothing meets the bar."""
        page = self.open(0, init=SEEN, **SCREENS["phone"])
        page.evaluate("LAST_POINTER='mouse'; pick({page:1,x0:10,y0:10,x1:200,y1:60})")
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo", timeout=8000)
        page.fill("#note", "선택 막대 아래로 가는 칩")
        page.click("#btn-save")
        page.wait_for_selector(".mark .nt-chip")
        pid = page.evaluate("+document.querySelector('.mark:has(.nt-chip)').dataset.pin")
        self.select_mode_on(page)
        page.evaluate(
            "id=>{const L=document.getElementById('left'),m=document.querySelector('.mark[data-pin=\"'+id+'\"]'),"
            "b=document.getElementById('sel-bar').getBoundingClientRect();"
            "L.scrollTop+=m.getBoundingClientRect().top-(b.top+b.bottom)/2;}",
            pid,
        )
        page.wait_for_function("!document.querySelector('.nt-chip')")
        settle(page)
        self.assertEqual(page.evaluate("LINE.map(n=>n.title)"), ["핀 #%d 저장됨" % pid])
        self.assertEqual(page.evaluate(OVER_SEL_BAR), [])
        page.tap("#status-dock .st-more")
        self.assertEqual(page.locator("#status-list [data-act=notice-act]").inner_text(), "되돌리기")


if __name__ == "__main__":
    unittest.main()
