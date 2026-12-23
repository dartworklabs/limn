"""A reply whose sending gets no answer is never lost: this browser keeps it until the server has it or its writer lets it
go (docs/handbook/viewer.md §스레드와 검토)."""

import json
from urllib.parse import urlparse

from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.listing.projection import pin_state
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, find_record, ps
from helpers_access import ALICE, actor
from helpers_authority import post_authority
from helpers_browser import BrowserBase, booted, settle, until, watch_idle

STORE = "JSON.parse(localStorage.getItem('limnUnsentReplies')||'{}')"
# Another page may ask about a reply only once its own page can no longer get an answer; this lets that time pass.
FREED = (
    """(()=>{const kept=%s;for(const key in kept)kept[key].free=0;
if(Object.keys(kept).length)localStorage.setItem('limnUnsentReplies',JSON.stringify(kept));})()"""
    % STORE
)
# The status line's messages, each with its second part.
LINE = "LINE.map(n=>[n.title,n.desc].filter(Boolean).join(' — '))"
NOT_SENT = "보내지 못했습니다 — 글은 그대로 두었습니다. 연결을 확인하고 다시 보내세요"


class UnsentReply(BrowserBase):
    """One review pin and one open pin, and a server that gets, loses or ignores the replies sent to them."""

    WHO = ALICE
    TEXT = "식 3의 부호를 확인해 주세요"

    def setUp(self):
        """Prepare the two pins; `on_reply` answers the next replies, in order, instead of the handler."""
        super().setUp()
        author = actor(ALICE)
        ids = []
        for line in (5, 9):
            pin = {"file": str(self.main), "lo": line, "hi": line, "page": 1, "note": "확인"}
            ids.append(add_pin(pin, author).record["id"])
        self.review, self.other = ids
        ps.APP.pin_lifecycle.close_pin(
            self.review,
            post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", self.review),
            CloseRequest(reply="고침"),
        )
        self.on_reply = []

    def route(self, route):
        """Hand a reply to the next function a test set for it."""
        if urlparse(route.request.url).path.endswith("/reply") and self.on_reply:
            return self.on_reply.pop(0)(route)
        return super().route(route)

    @staticmethod
    def lose(route):
        """The request never reaches the server."""
        route.abort("connectionreset")

    def lose_answer(self, route):
        """The server takes the reply, and its answer is lost."""
        self.answer(route.request)
        route.abort("connectionreset")

    @staticmethod
    def ignore(_route):
        """The request is never answered."""

    def next_page(self, page, before=FREED):
        """Close `page` and open the viewer again in the same browser, `before` run first."""
        context = page.context
        page.close()
        again = context.new_page()
        watch_idle(context)
        again.add_init_script(before)
        again.route("**/*", self.route)
        again.goto("http://viewer.test/?lang=ko")
        again.wait_for_function(booted(1), timeout=20000)
        settle(again)
        return again

    def card(self, page, pid):
        """Open a pin's card, whichever list it is in, and answer its selector."""
        page.evaluate("id=>{OPEN_CARDS.add(id);selectSection(pinState(findAnyPin(id)));drawPins();}", pid)
        return '#list .pin[data-id="%d"]' % pid

    def write(self, page, pid, text=TEXT):
        """Open the pin's reply box, write text and answer the card's selector."""
        card = self.card(page, pid)
        page.locator(card + ' .acts [data-act="reply-open"]').click()
        page.locator(card + " textarea.r-text").fill(text)
        return card

    def send(self, page, pid, text=TEXT):
        """Write a reply, send it, and end its undo so that the request goes at once."""
        card = self.write(page, pid, text)
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        return card

    def said(self, pid):
        """The texts people wrote in the pin's thread, as the server has them."""
        thread = find_record(ps.APP.snapshot_pins(), pid)["thread"]
        return [entry["text"] for entry in thread if entry["by"]["login"] == ALICE["Tailscale-User-Login"]]

    def line(self, page):
        """The status line's messages."""
        return page.evaluate(LINE)

    def wait_said(self, page, message):
        """Wait until the status line says message."""
        until(page, "%s.includes(%s)" % (LINE, json.dumps(message)))

    def act(self, page, message):
        """Press the button of the status line's message."""
        page.evaluate("m=>{LINE.find(n=>[n.title,n.desc].filter(Boolean).join(' — ')===m).act.fn();}", message)

    def test_a_reply_lost_with_its_page_is_said_and_given_back_by_the_next_page(self):
        """The page goes while its reply is on its way and unanswered. The next page says which pin it was for; [답글 열기]
        opens the box with the text, the kept [상태 유지] and the reason. Sent again it arrives once, as pressed, and
        nothing stays stored."""
        page = self.open(1)
        card = self.write(page, self.review)
        page.locator(card + ' [data-act="reply-flip"]').click()
        self.on_reply = [self.ignore]
        page.locator(card + ' [data-act="reply-send"]').click()
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        [kept] = page.evaluate("Object.values(%s)" % STORE)
        self.assertLessEqual(kept["free"] - page.evaluate("Date.now()"), 10000)
        page = self.next_page(page)
        message = "보내지 못한 답글이 있습니다 — #%d" % self.review
        self.wait_said(page, message)
        self.act(page, message)
        card = '#list .pin[data-id="%d"]' % self.review
        page.wait_for_selector(card + " textarea.r-text")
        settle(page)
        self.assertEqual(page.input_value(card + " textarea.r-text"), self.TEXT)
        self.assertEqual(page.locator(card + " .r-err").inner_text(), NOT_SENT)
        self.assertEqual(page.get_attribute(card + ' [data-act="reply-flip"]', "aria-checked"), "true")
        self.assertEqual(self.line(page), [])
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        settle(page)
        self.assertEqual(self.said(self.review), [self.TEXT])
        self.assertEqual(pin_state(find_record(ps.APP.snapshot_pins(), self.review)), "review")
        self.assertEqual(page.evaluate(STORE), {})

    def test_the_next_page_says_nothing_of_a_reply_that_arrived(self):
        """The server took the reply although its page was gone before the answer: the next page finds it in the thread,
        forgets it and says nothing."""
        page = self.open(1)
        self.on_reply = [lambda route: self.answer(route.request)]
        self.send(page, self.other)
        until(page, "Object.keys(%s).length===1" % STORE)
        page = self.next_page(page)
        until(page, "Object.keys(%s).length===0" % STORE)
        self.assertEqual((self.said(self.other), self.line(page)), ([self.TEXT], []))

    def test_the_page_that_is_still_sending_is_not_spoken_for(self):
        """While the page that sent the reply may still get its answer, another page keeps it and says nothing."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.other)
        page = self.next_page(page, before="")
        self.assertEqual((self.line(page), len(page.evaluate(STORE))), ([], 1))

    def test_a_server_that_does_not_answer_gives_the_text_back_with_the_failure(self):
        """The request is ended at its wait: the box opens again with the text and the reason. Closed, that box and its
        edited text are given back by the next page too."""
        page = self.open(1)
        page.evaluate("API_WAIT.SAVE=200")
        self.on_reply = [self.ignore]
        card = self.send(page, self.other)
        page.wait_for_selector(card + " .r-err:not([hidden])")
        self.assertEqual(page.locator(card + " .r-err").inner_text(), NOT_SENT)
        page.locator(card + " textarea.r-text").fill("고쳐 쓴 글")
        page.locator(card + ' [data-act="reply-cancel"]').click()
        page = self.next_page(page)
        card = self.card(page, self.other)
        page.locator(card + ' .acts [data-act="reply-open"]').click()
        self.assertEqual(page.input_value(card + " textarea.r-text"), "고쳐 쓴 글")
        page.locator(card + " textarea.r-text").fill("")
        page.locator(card + ' [data-act="reply-cancel"]').click()
        self.assertEqual(page.evaluate(STORE), {})

    def test_a_reply_that_arrived_without_an_answer_is_not_called_unsent(self):
        """The answer is lost but the thread has the reply: no box comes back, and the line says it arrived."""
        page = self.open(1)
        self.on_reply = [self.lose_answer]
        card = self.send(page, self.other)
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(page.locator(card + " .reply-box").count(), 0)
        self.assertEqual((self.said(self.other), page.evaluate(STORE)), ([self.TEXT], {}))

    def test_a_late_list_takes_back_the_failure(self):
        """The answer is lost and the list that would show the reply is late: the text comes back as unsent. When the
        list comes, the unchanged box goes and the line says the reply arrived."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        held = []
        self.on_reply = [self.lose_answer]
        card = self.write(page, self.other)
        page.route("**/api/pins?all=1", lambda route: held.append(route), times=1)
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        page.wait_for_selector(card + " .r-err:not([hidden])")
        held[0].fallback()
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(page.locator(card + " .reply-box").count(), 0)
        self.assertEqual((self.said(self.other), page.evaluate(STORE)), ([self.TEXT], {}))

    def test_sending_again_what_the_thread_has_meanwhile_says_so_instead(self):
        """The answer and the list after it are lost, so the text comes back as unsent. A later poll brings the thread
        with the reply; [보내기] on the same words sends nothing and says the reply arrived."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.on_reply = [self.lose_answer]
        card = self.write(page, self.other)
        page.route("**/api/pins?all=1", lambda route: route.abort("connectionreset"), times=1)
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        page.wait_for_selector(card + " .r-err:not([hidden])")
        page.evaluate("loadPins()")
        settle(page)
        page.locator(card + ' [data-act="reply-send"]').click()
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        settle(page)
        self.assertEqual(page.locator(card + " .reply-box").count(), 0)
        self.assertEqual((self.said(self.other), page.evaluate(STORE)), ([self.TEXT], {}))

    def test_a_taken_back_reply_is_not_kept(self):
        """[되돌리기] puts the text back in the box and nothing in the store."""
        page = self.open(1)
        card = self.write(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        self.assertEqual(len(page.evaluate(STORE)), 1)
        page.locator(card + ' .nt-note [data-act="notice-act"]').click()
        self.assertEqual(page.input_value(card + " textarea.r-text"), self.TEXT)
        self.assertEqual(page.evaluate(STORE), {})

    def test_two_lost_replies_to_one_pin_come_back_one_after_the_other(self):
        """Neither replaces the other: the older opens first, and the other once that one was sent."""
        page = self.open(1)
        for text in ("먼저 쓴 글", "나중에 쓴 글"):
            self.on_reply = [self.ignore]
            self.send(page, self.other, text)
        page = self.next_page(page)
        for text in ("먼저 쓴 글", "나중에 쓴 글"):
            card = self.card(page, self.other)
            page.locator(card + ' .acts [data-act="reply-open"]').click()
            self.assertEqual(page.input_value(card + " textarea.r-text"), text)
            page.locator(card + ' [data-act="reply-send"]').click()
            page.locator(card + ' .nt-note [data-act="notice-x"]').click()
            settle(page)
        self.assertEqual(self.said(self.other), ["먼저 쓴 글", "나중에 쓴 글"])
        self.assertEqual(page.evaluate(STORE), {})

    def test_another_persons_unsent_reply_is_neither_shown_nor_thrown_away(self):
        """The browser is used by someone else next: they see nothing of it, and it stays for its writer."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.other)
        theirs = FREED.replace("kept[key].free=0", "Object.assign(kept[key],{free:0,by:'bob@example.com'})")
        page = self.next_page(page, before=theirs)
        card = self.card(page, self.other)
        page.locator(card + ' .acts [data-act="reply-open"]').click()
        self.assertEqual(page.input_value(card + " textarea.r-text"), "")
        self.assertEqual((self.line(page), len(page.evaluate(STORE))), ([], 1))

    def test_an_unsent_reply_to_a_deleted_pin_leaves_its_text_to_copy(self):
        """The pin is in the Trash when the next page opens: the line says so and [글 복사] copies the text."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.review)
        store = ps.APP.pin_trash.context().store
        ps.APP.pin_trash.drop_pin(self.review, post_authority(store, actor(ALICE), "drop", self.review))
        page = self.next_page(page)
        message = "보내지 못한 답글이 있습니다 — #%d 핀은 휴지통에 있습니다" % self.review
        self.wait_said(page, message)
        page.evaluate("Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.COPIED=t;}}})")
        self.act(page, message)
        until(page, "window.COPIED!==undefined&&Object.keys(%s).length===0" % STORE)
        self.assertEqual(page.evaluate("COPIED"), self.TEXT)

    def test_a_reply_sent_while_disconnected_is_not_said_to_have_been_left(self):
        """The viewer knows the connection is gone: the card says it tries, not that the reply was left."""
        page = self.open(1)
        card = self.write(page, self.other)
        page.evaluate("setPollFails(2)")
        page.locator(card + ' [data-act="reply-send"]').click()
        note = page.locator(card + " .nt-note").inner_text()
        self.assertIn("연결이 끊겨 있습니다", note)
        self.assertEqual(page.locator(".nt-note.nk-warn").count(), 1)
        self.assertIn("#%d 답글을 보내 봅니다" % self.other, note)
