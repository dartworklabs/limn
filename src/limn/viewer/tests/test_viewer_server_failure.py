"""A write that the server answers with a failure (5xx): the words stay in the page, and in the end they are saved once
(docs/handbook/viewer.md §알림, docs/handbook/domain.md §저장소 안전성).

A 500 of Limn means that nothing changed, but the page cannot tell it from the 502 or 504 of a proxy whose server went
down after the write, nor from the one 500 that leaves the change in place. So the page asks the server's own list
before it calls a write failed, and before it sends one again."""

from limn.pins.lifecycle.rules import CloseRequest

from helpers import add_pin, find_record, ps
from helpers_access import ALICE, BOB, actor
from helpers_authority import post_authority
from helpers_browser import BrowserBase, settle

# What the page is told, and whether the server had made the change before it: a proxy that lost its server, Limn itself,
# a proxy whose own disk is full.
FAILURES = (
    (True, (502, "text/html", "<h1>Bad Gateway</h1>")),
    (False, (500, "application/json", '{"error":"서버 내부 오류: OSError","reason":"internal"}')),
    (False, (507, "text/plain", "Insufficient Storage")),
)
ALERTS = "[...BANNERS.values()].filter(Boolean).map(b=>b.kind).concat(LINE.map(n=>n.kind))"


class AnsweredWithAFailure(BrowserBase):
    """One open pin and one that waits for review."""

    WHO = ALICE
    WORDS = "식 3의 부호를 확인해 주세요"

    def setUp(self):
        """Alice's open pin on line 5 and Bob's reviewed one on line 9."""
        super().setUp()
        self.open_pin, self.review_pin = (
            add_pin({"file": str(self.main), "lo": lo, "hi": lo, "page": 1, "note": "Look"}, actor(who)).record["id"]
            for lo, who in ((5, ALICE), (9, BOB))
        )
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.close_pin(
            self.review_pin,
            post_authority(store, actor(BOB), "close", self.review_pin),
            CloseRequest(reply="Done", review=True),
        )

    def answer_failure(self, page, path, failure, done, times=1):
        """Answer the next writes to path with failure, each after the server did it when done."""

        def route(route):
            """Let the server take the write or not, and give the page the failure."""
            if route.request.method != "POST":
                return route.fallback()
            if done:
                self.answer(route.request)
            status, kind, body = failure
            route.fulfill(status=status, content_type=kind, body=body)

        page.route("**" + path, route, times=times)

    def page_at(self, n=1):
        """The viewer with its own polling off, so that only the write under test asks for a list."""
        page = self.open(n)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        return page

    def card(self, page, pid):
        """Open the card of pin pid and answer its selector."""
        page.evaluate("id=>{OPEN_CARDS.add(id);selectSection(pinState(findAnyPin(id)));drawPins();}", pid)
        return '#list .pin[data-id="%d"]' % pid

    def texts(self, pid):
        """What the thread of pin pid says on the server."""
        return [message["text"] for message in find_record(ps.APP.snapshot_pins(), pid).get("thread", ())]

    def send(self, page, card):
        """Press [보내기] and end its undo at once."""
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()

    def test_a_reply_is_there_once_whether_or_not_the_server_had_taken_it(self):
        """Taken: the page finds it in the thread and says nothing failed. Not taken: the words are back in the box, and
        sent again they are there once."""
        for done, failure in FAILURES:
            with self.subTest(done=done, status=failure[0]):
                self.tearDown()
                self.setUp()
                page = self.page_at()
                card = self.card(page, self.open_pin)
                page.locator(card + ' .acts [data-act="reply-open"]').click()
                page.locator(card + " textarea.r-text").fill(self.WORDS)
                self.answer_failure(page, "/api/pins/%d/reply" % self.open_pin, failure, done)
                self.send(page, card)
                if done:
                    page.wait_for_function("LINE.some(n=>n.title.includes('전해졌습니다'))")
                    self.assertEqual(page.locator("textarea.r-text").count(), 0)
                else:
                    page.wait_for_selector(card + " .r-err:not([hidden])")
                    self.assertEqual(page.input_value(card + " textarea.r-text"), self.WORDS)
                    self.send(page, card)
                    page.wait_for_function("!document.querySelector('textarea.r-text')&&!WAITING_REPLIES.size")
                settle(page)
                self.assertEqual(self.texts(self.open_pin), [self.WORDS])

    def test_a_new_pin_is_there_once_whether_or_not_the_server_had_taken_it(self):
        """The key of the request finds the pin that was made; without one the note stays and saves once."""
        for done, failure in FAILURES:
            with self.subTest(done=done, status=failure[0]):
                self.tearDown()
                self.setUp()
                page = self.page_at()
                self.open_composer(page)
                page.fill("#note", self.WORDS)
                self.answer_failure(page, "/api/pin", failure, done, times=2)
                page.click("#btn-save")
                page.wait_for_function("!COMPOSE.saving")
                self.assertEqual(page.input_value("#note"), self.WORDS)
                page.click("#btn-save")
                page.wait_for_selector(".mark .nt-chip")
                settle(page)
                self.assertEqual([pin.core.note for pin in ps.APP.snapshot_pins()].count(self.WORDS), 1)

    def test_an_added_note_is_in_the_pin_once_whether_or_not_the_server_had_taken_it(self):
        """An append and an edit find their words in the pin they are sent to again."""
        for done, failure in FAILURES:
            with self.subTest(done=done, status=failure[0]):
                self.tearDown()
                self.setUp()
                page = self.page_at()
                self.open_composer(page)
                page.fill("#note", self.WORDS)
                self.answer_failure(page, "/api/pins/%d/edit" % self.open_pin, failure, done)
                page.locator('[data-act="overlap-append"]').click()
                page.wait_for_function("!COMPOSE.saving")
                if page.is_visible("#composer"):
                    self.assertEqual(page.input_value("#note"), self.WORDS)
                    page.locator('[data-act="overlap-append"]').click()
                    page.wait_for_function("!COMPOSE.saving")
                settle(page)
                note = find_record(ps.APP.snapshot_pins(), self.open_pin)["note"]
                self.assertEqual(note.count(self.WORDS), 1)
                self.assertFalse(page.is_visible("#composer"))

    def test_a_change_that_was_made_is_not_called_a_failure(self):
        """Closed, deleted, confirmed, though the answer was a failure: the list says so, and no error with a
        [다시 시도] stays that would find nothing to do."""
        for act, reviewed in (("close", False), ("drop", False), ("confirm", True)):
            with self.subTest(act):
                self.tearDown()
                self.setUp()
                pid = self.review_pin if reviewed else self.open_pin
                page = self.page_at()
                self.answer_failure(page, "/api/pins/%d/%s" % (pid, act), FAILURES[0][1], True)
                page.locator(self.card(page, pid) + ' [data-act="%s"]' % act).first.click()
                page.wait_for_function("id=>DONE.concat(DROPPED).some(p=>p.id===id)", arg=pid)
                settle(page)
                self.assertNotIn("err", page.evaluate(ALERTS))
