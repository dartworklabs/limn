"""A person's own purple badge opens card actions and a short comparison over the manuscript."""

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
            page.click("#review-pins [data-act=notice-x]")
        self.assertEqual(
            sent.value.post_data_json, {"done_at": record["done_at"], "close_id": record["thread"][-1]["id"]}
        )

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
        page.tap("#review-pins .nt-act", timeout=4000)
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
