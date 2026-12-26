"""A pending review badge opens card actions and a short comparison over the manuscript."""

from urllib.parse import urlparse

from limn.pins.lifecycle.rules import CloseRequest
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, find_record, ps
from helpers_access import ALICE, actor
from helpers_authority import post_authority
from helpers_browser import BrowserBase, settle

COMMIT = "a" * 40
NO_COACH = """localStorage.setItem('pinPrefs',JSON.stringify({coach:{touch:1,mouse:1,sel:1,side:1}}));"""


class ReviewOnMark(BrowserBase):
    """Drive the badge and its shared editor against the real server, with only the historical diff supplied."""

    def setUp(self):
        super().setUp()
        author = actor(ALICE)
        ps.APP.people_directory.record(author)
        self.pid = add_pin(
            {
                "file": str(self.main),
                "page": 1,
                "lo": 4,
                "hi": 5,
                "note": "관측 시각을 명시해 주세요.",
                "frac": [0.15, 0.22, 0.65, 0.045],
            },
            author,
        ).record["id"]
        lifecycle = ps.APP.pin_lifecycle
        lifecycle.close_pin(
            self.pid,
            post_authority(lifecycle.context().store, dict(LOCAL_ACTOR), "close", self.pid),
            CloseRequest(reply="두 지점에서 같은 시각에 관측한 값임을 명시했습니다.", ref=COMMIT),
        )
        self.badge = f'.mark-jump[data-id="{self.pid}"]'
        self.card = f'#review-pins .pin[data-id="{self.pid}"]'
        self.reads = []

    def route(self, route):
        if urlparse(route.request.url).path == "/api/revision-diff":
            self.reads.append(route.request.url)
            return route.fulfill(
                json={
                    "id": COMMIT,
                    "scope": {"pin": self.pid, "mode": "commit", "source": "changes", "hunks": 1, "other": 0},
                    "truncated": False,
                    "diff": "@@ -4 +4 @@\n-두 지점의 기온 차이를 계산했다.\n+같은 시각에 관측한 두 지점의 기온 차이를 계산했다.\n",
                }
            )
        return super().route(route)

    def test_the_reply_uses_available_space_and_scrolls_without_losing_the_actions(self):
        for width, height in ((1440, 900), (344, 882)):
            with self.subTest(width=width):
                page = self.open(0, init=NO_COACH, viewport={"width": width, "height": height}, has_touch=width < 600)
                page.evaluate("setSide(false)")
                settle(page)
                page.click(self.badge)
                result = page.locator(".mark-result")
                result.evaluate("e=>e.textContent='두 지점의 관측 시각과 측정 위치를 본문에 추가했습니다. '.repeat(7)")
                settle(page)
                self.assertTrue(result.evaluate("e=>e.scrollHeight<=e.clientHeight+1"))
                result.evaluate("e=>e.textContent=e.textContent.repeat(20)")
                settle(page)
                self.assertTrue(
                    result.evaluate("""e=>{
                    e.scrollTop=e.scrollHeight;
                    const panel=e.closest('.mark-review'), bar=panel.querySelector('.mark-review-bar');
                    const box=panel.getBoundingClientRect();
                    return e.scrollTop>0 && box.top>=0 && box.bottom<=innerHeight &&
                        bar.getBoundingClientRect().top>=box.top && panel.scrollWidth<=panel.clientWidth;
                }""")
                )

    def test_changes_stay_in_the_document_and_confirmation_names_the_close(self):
        page = self.open(0, init=NO_COACH)
        page.click(self.badge, timeout=4000)
        self.assertTrue(page.is_visible(self.card))
        self.assertFalse(self.reads)
        page.click(".mark-review .mark-change", timeout=4000)
        page.wait_for_selector(".mark-review .review-change-after mark", timeout=4000)
        self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        self.assertIn("같은 시각", page.inner_text(".mark-review .review-change-after"))
        page.click(".mark-change")
        page.click(".mark-change")
        self.assertEqual(len(self.reads), 1)
        self.assertIn(f"pin={self.pid}", self.reads[0])
        record = find_record(ps.APP.snapshot_pins(), self.pid)
        page.click(".mark-confirm")
        self.assertFalse(page.is_visible(".mark-review"))
        with page.expect_request(f"**/api/pins/{self.pid}/confirm", timeout=8000) as sent:
            page.click("#sel-mode .nt-chip [data-act=notice-x]")
        self.assertEqual(
            sent.value.post_data_json, {"done_at": record["done_at"], "close_id": record["thread"][-1]["id"]}
        )

    def test_overlapping_review_numbers_can_each_be_tapped_without_moving_the_mark(self):
        page = self.open(0, init=NO_COACH, viewport={"width": 344, "height": 882}, has_touch=True)
        page.set_default_timeout(4000)
        page.evaluate("""()=>{
          setSide(false);
          const pin=REVIEW_ALL[0];
          setReviewAll([502,505,1006].map(id=>({...pin,id})));
          drawPins();marks();
        }""")
        settle(page)
        original = page.locator(".mark.rv").evaluate_all("marks=>marks.map(m=>m.style.top)")
        self.assertEqual(len(set(original)), 1)
        for pin_id in (502, 505, 1006):
            badge = page.locator(f'.mark-jump[data-id="{pin_id}"]')
            before = badge.bounding_box()
            page.evaluate("markBadgeSides()")
            self.assertEqual(before, badge.bounding_box())
            # The enlarged touch target is a pseudo-element outside the badge. Measure only the digits.
            self.assertTrue(
                badge.evaluate("""e=>{
                const range=document.createRange(); range.selectNodeContents(e);
                const ink=range.getBoundingClientRect(), box=e.getBoundingClientRect();
                return ink.left>=box.left+3 && ink.right<=box.right-3;
            }""")
            )
            badge.tap()
            self.assertTrue(page.is_visible(f'.mark-review[data-id="{pin_id}"] .mark-reply'))
            page.tap(".mark-dismiss")
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertEqual(original, page.locator(".mark.rv").evaluate_all("marks=>marks.map(m=>m.style.top)"))

    def test_the_review_stays_beside_its_mark_through_a_zoom_that_scrolls_nothing(self):
        """A page that fits in the area scrolls nowhere as it is zoomed out: the mark moves up and the review goes with
        it. It stood where the mark had been, 88px below it."""
        page = self.open(0, init=NO_COACH, viewport={"width": 1440, "height": 900})
        page.evaluate("()=>{setSide(false);setScale(1.3,false);document.querySelector('#left').scrollTop=0;}")
        settle(page)
        page.click(self.badge)
        gap = f"""()=>{{const mark=document.querySelector('{self.badge}').closest('.mark').getBoundingClientRect(),
            box=document.querySelector('.mark-review').getBoundingClientRect();
            return [Math.round(box.top-mark.bottom),Math.round(mark.top),document.querySelector('#left').scrollTop];}}"""
        gap_before, top, _ = page.evaluate(gap)
        page.keyboard.press("Control+-")
        settle(page)
        gap_after, moved, scrolled = page.evaluate(gap)
        self.assertEqual(scrolled, 0)
        self.assertLess(moved, top - 20)
        self.assertAlmostEqual(gap_after, gap_before, delta=1)

    def test_open_sidebar_does_not_replace_the_review_or_lose_its_draft(self):
        page = self.open(0, init=NO_COACH)
        page.set_default_timeout(4000)
        page.evaluate("""() => {
            setSide(true);
            const pin=REVIEW_ALL[0];
            pin.author={login:'another'};
            pin.id=502;
            pin.quote='Rewritten selection';
            pin.est=true;
            pin.kind='paragraph';
            pin.scope='para';
            pin.via='synctex';
            pin.boxes=[{page:1,frac:[0.1,0.2,0.6,0.1]}];
            selectSection('review');drawPins();marks();
        }""")
        settle(page)
        badge = page.locator('.mark.range-only.rv [data-id="502"]')
        self.assertTrue(
            badge.evaluate("""e=>{
            const range=document.createRange(); range.selectNodeContents(e);
            const ink=range.getBoundingClientRect(), box=e.getBoundingClientRect();
            const css=getComputedStyle(e.parentElement);
            return ink.left>=box.left+3 && ink.right<=box.right-3 && css.borderStyle==='dashed' &&
                css.borderColor!=='rgba(0, 0, 0, 0)' && css.backgroundColor==='rgba(0, 0, 0, 0)';
        }""")
        )
        box = page.locator('.mark[data-pin="502"]').bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        self.assertTrue(page.is_visible(".mark-review .mark-change"))
        self.assertTrue(page.is_visible(".mark-review .mark-confirm"))
        page.click(".mark-dismiss")
        page.click('#review-pins [data-id="502"] .b-reply')
        page.fill("#review-pins .r-text", "기존 답글 초안")
        badge.click()
        page.click(".mark-reply")
        self.assertEqual(page.input_value(".mark-review .r-text"), "기존 답글 초안")
        self.assertEqual(page.locator(".reply-box").count(), 1)
        page.click(".mark-dismiss")
        badge.click()
        page.click(".mark-change")
        self.assertTrue(page.is_visible(".mark-changes"))
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        page.click(".mark-reply")
        self.assertEqual(page.input_value(".mark-review .r-text"), "기존 답글 초안")

    def test_document_undo_restores_the_mark_without_opening_the_list_or_sending(self):
        for width, height in ((1440, 900), (841, 673), (390, 844)):
            with self.subTest(width=width):
                page = self.open(0, init=NO_COACH, viewport={"width": width, "height": height}, has_touch=width < 1000)
                page.evaluate("setSide(false)")
                settle(page)
                sent = []
                page.on("request", lambda r, sent=sent: sent.append(r.url) if r.url.endswith("/confirm") else None)
                press = page.tap if width < 1000 else page.click
                press(self.badge, timeout=4000)
                self.assertFalse(page.evaluate("SIDE_OPEN"))
                press(".mark-confirm", timeout=4000)
                page.evaluate("drawPins(); marks()")
                self.assertFalse(page.evaluate("SIDE_OPEN"))
                self.assertFalse(page.is_visible(self.badge))
                undo = "#sel-mode .nt-chip .nt-act"
                self.assertTrue(page.is_visible(undo))
                press(undo, timeout=4000)
                page.evaluate("flushDeferred()")
                settle(page)
                self.assertFalse(page.evaluate("SIDE_OPEN"))
                self.assertTrue(page.is_visible(self.badge))
                self.assertFalse(page.is_visible(undo))
                self.assertEqual(sent, [])
                page.close()

    def test_touch_reply_survives_redraw_and_returns_to_the_card_on_undo(self):
        page = self.open(0, init=NO_COACH, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        page.tap(self.badge, timeout=4000)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        page.tap(".mark-reply", timeout=4000)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        field = ".mark-review .r-text"
        page.fill(field, "확인했습니다")
        page.evaluate("drawPins(); marks()")
        settle(page)
        self.assertEqual(page.locator(".reply-box").count(), 1)
        self.assertEqual(page.input_value(field), "확인했습니다")
        page.tap(".mark-review [data-act=reply-flip]")
        self.assertEqual(page.get_attribute(".mark-review .r-keep", "aria-checked"), "true")
        page.tap(".mark-review [data-act=reply-send]")
        self.assertFalse(page.is_visible(".mark-review"))
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        page.tap("#sel-mode .nt-chip .nt-act", timeout=4000)
        self.assertEqual(page.input_value(self.card + " .r-text"), "확인했습니다")

    def test_folded_sheet_stays_folded_and_the_number_leads_to_the_card(self):
        page = self.open(
            0, lang="en", init=NO_COACH, viewport={"width": 320, "height": 720}, has_touch=True, is_mobile=True
        )
        page.tap(self.badge)
        page.tap(".mark-change")
        page.wait_for_selector(".review-change-detail")
        settle(page)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertEqual(page.inner_text(".mark-confirm"), "Confirm")
        self.assertTrue(
            page.locator(".mark-review").evaluate("""el => {
              const r=el.getBoundingClientRect(), area=document.querySelector('#sel-mode').getBoundingClientRect();
              return r.top>=area.top && r.bottom<=area.bottom && r.left>=area.left && r.right<=area.right &&
                     el.scrollWidth===el.clientWidth && el.scrollHeight===el.clientHeight;
            }""")
        )
        page.tap(".mark-card")
        self.assertFalse(page.is_visible(".mark-review"))
        self.assertTrue(page.is_visible(self.card))

    def test_keyboard_dismissal_and_refresh_or_permission_changes(self):
        page = self.open(0, init=NO_COACH)
        page.focus(self.badge)
        page.keyboard.press("Enter")
        self.assertTrue(page.evaluate("document.activeElement.matches('.mark-review button')"))
        page.keyboard.press("Escape")
        self.assertFalse(page.is_visible(".mark-review"))
        self.assertTrue(page.evaluate("document.activeElement.matches('.mark-jump')"))
        page.click(self.badge)
        page.evaluate("REVIEW_ALL[0].thread.at(-1).id++; drawPins()")
        self.assertFalse(page.is_visible(".mark-review"))
        page.evaluate("META.me.role='viewer'")
        page.click(self.badge)
        self.assertTrue(page.is_visible(self.card))
        self.assertFalse(page.is_visible(".mark-review"))
