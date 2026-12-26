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

    def cut_off(self, route):
        """The server takes the reply, and the body of its 200 is cut off."""
        self.answer(route.request)
        route.fulfill(status=200, content_type="application/json", body="")

    def arrive(self, pid, text=TEXT):
        """The server handles a request of the page only now: the reply is in the thread."""
        store = ps.APP.pin_lifecycle.context().store
        ps.APP.pin_lifecycle.reply_pin(pid, text, post_authority(store, actor(ALICE), "reply", pid))

    def drop(self, pid):
        """Someone moves the pin to the Trash."""
        store = ps.APP.pin_trash.context().store
        ps.APP.pin_trash.drop_pin(pid, post_authority(store, actor(ALICE), "drop", pid))

    def press_send(self, page, card):
        """Press [보내기] in the open box and end its undo at once."""
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()

    def failed(self, page, pid, text=TEXT):
        """Send a reply that the server never gets, wait until its box says so, and answer the card's selector. The page's
        own polling is off, so that a test decides when the next list comes."""
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.on_reply = [self.lose]
        card = self.send(page, pid, text)
        page.wait_for_selector(card + " .r-err:not([hidden])")
        return card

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
        """Write a reply, send it, and end its undo so that the request goes at once. Where a test set what becomes of the
        reply, wait until that has it: a page closed before would leave it to the next page's first reply."""
        card = self.write(page, pid, text)
        left = len(self.on_reply) - 1
        self.press_send(page, card)
        until(page, lambda: len(self.on_reply) <= max(left, 0))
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
        until(page, lambda: not self.on_reply)  # the request is on its way, and `ignore` has it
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
        self.press_send(page, card)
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
        self.press_send(page, card)
        page.wait_for_selector(card + " .r-err:not([hidden])")
        held[0].fallback()
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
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
            self.press_send(page, card)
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
        self.drop(self.review)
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

    def test_a_reply_handled_after_its_box_came_back_is_found_by_the_next_list(self):
        """The request looked lost and the server handled it later. The next list closes the unchanged box, in which only a
        line break was added, and says that the reply arrived."""
        page = self.open(1)
        card = self.failed(page, self.other)
        page.locator(card + " textarea.r-text").fill(self.TEXT + "\n ")
        self.arrive(self.other)
        page.evaluate("loadPins()")
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual((page.locator(card + " .reply-box").count(), page.evaluate(STORE)), (0, {}))

    def test_a_box_with_other_words_keeps_them_without_the_failure(self):
        """The first words arrived after all: the box keeps what was written since, and no longer says it was not sent."""
        page = self.open(1)
        card = self.failed(page, self.other)
        page.locator(card + " textarea.r-text").fill("고쳐 쓴 글")
        self.arrive(self.other)
        page.evaluate("loadPins()")
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(page.input_value(card + " textarea.r-text"), "고쳐 쓴 글")
        self.assertEqual(page.locator(card + " .r-err:not([hidden])").count(), 0)

    def test_a_reply_that_arrives_while_its_second_sending_waits_is_not_sent_twice(self):
        """[보내기] again, and the first request is handled during the undo: the second one is never made."""
        page = self.open(1)
        card = self.failed(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        self.arrive(self.other)
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        settle(page)
        self.assertEqual((self.said(self.other), page.evaluate(STORE)), ([self.TEXT], {}))

    def test_a_second_sending_goes_at_once_when_the_page_is_left(self):
        """A page that goes has no time to ask the server first: its request is made before the page is gone."""
        page = self.open(1)
        card = self.failed(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        sent = page.evaluate(
            """()=>{const sent=[],ask=window.fetch;window.fetch=(url,init)=>{sent.push(String(url));return ask(url,init);};
            window.dispatchEvent(new Event('pagehide'));window.fetch=ask;return sent;}"""
        )
        self.assertTrue(any(url.endswith("/reply") for url in sent), sent)

    def test_a_page_left_while_the_list_is_asked_sends_the_reply_at_once(self):
        """The undo of a second [보내기] is over and the server's list is on its way: a page that goes now still sends."""
        page = self.open(1)
        card = self.failed(page, self.other)
        page.route("**/api/pins?all=1", lambda _route: None)
        with page.expect_request("**/api/pins?all=1"):
            self.press_send(page, card)
        self.assertTrue(page.evaluate("changesDeferred()"))
        with page.expect_request("**/reply"):
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        until(page, "Object.keys(%s).length===0" % STORE)
        self.assertEqual(self.said(self.other), [self.TEXT])

    def test_a_second_sending_waits_for_the_list_and_is_not_made_without_it(self):
        """The first request arrived after all. The list that would say so is late, past every wait of the undo, and then
        lost: the reply is not sent again, and its box is back with the reason. The next list closes the box."""
        page = self.open(1)
        card = self.failed(page, self.other)
        self.arrive(self.other)
        held = []
        page.route("**/api/pins?all=1", lambda route: held.append(route), times=1)
        with page.expect_request("**/api/pins?all=1"):
            self.press_send(page, card)
        page.evaluate("Array.from(DEFERRED).forEach(send=>send.run())")
        until(page, lambda: self.said(self.other))
        self.assertEqual(self.said(self.other), [self.TEXT])
        held[0].abort("connectionreset")
        page.wait_for_selector(card + " .r-err:not([hidden])")
        self.assertEqual(page.locator(card + " .r-err").inner_text(), NOT_SENT)
        page.evaluate("loadPins()")
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual((self.said(self.other), page.evaluate(STORE)), ([self.TEXT], {}))

    def test_the_failure_on_the_status_line_goes_when_the_reply_arrives(self):
        """The box came back in a list that is not on screen, so the line says it. The reply arrives: only that is said."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        card = self.write(page, self.other)
        self.on_reply = [self.lose]
        page.locator(card + ' [data-act="reply-send"]').click()
        page.evaluate("()=>{selectSection('review');drawPins();DEFERRED.forEach(send=>send.run());}")
        self.wait_said(page, NOT_SENT)
        self.arrive(self.other)
        page.evaluate("loadPins()")
        arrived = "#%d 답글은 전해졌습니다" % self.other
        self.wait_said(page, arrived)
        self.assertNotIn(NOT_SENT, self.line(page))

    def test_the_arrival_of_one_reply_leaves_the_message_of_another(self):
        """Two replies to one pin are said to be unsent. The first arrives: the message of the second stays."""
        page = self.open(1)
        self.on_reply = [self.ignore, self.ignore]
        self.send(page, self.other, "첫 글")
        self.send(page, self.other, "둘째 글")
        page = self.next_page(page)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        message = "보내지 못한 답글이 있습니다 — #%d" % self.other
        self.wait_said(page, message)
        self.arrive(self.other, "첫 글")
        page.evaluate("loadPins()")
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(self.line(page).count(message), 1)
        self.act(page, message)
        until(page, "REPLY&&REPLY.el.querySelector('textarea').value==='둘째 글'")

    def test_a_reply_is_neither_said_nor_let_go_once_someone_else_is_signed_in(self):
        """The login of the page changes while a reply is unsent: its arrival is not told to the next person."""
        page = self.open(1)
        self.failed(page, self.other)
        page.evaluate("META.me.login='bob@example.com'")
        self.arrive(self.other)
        page.evaluate("loadPins()")
        until(page, "(findAnyPin(%d).thread||[]).length>0" % self.other)
        settle(page)
        self.assertEqual([said for said in self.line(page) if "답글" in said], [])
        self.assertEqual(len(page.evaluate(STORE)), 1)

    def test_a_reply_that_arrived_before_its_pin_was_deleted_is_not_called_unsent(self):
        """The pin is in the Trash with the reply in its thread: this page says it arrived, and the next one nothing."""
        page = self.open(1)
        self.failed(page, self.review)
        kept = page.evaluate("localStorage.getItem('limnUnsentReplies')")
        self.arrive(self.review)
        self.drop(self.review)
        page.evaluate("loadPins()")
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.review)
        page.evaluate("kept=>localStorage.setItem('limnUnsentReplies',kept)", kept)
        page = self.next_page(page)
        until(page, "Object.keys(%s).length===0" % STORE)
        self.assertEqual([said for said in self.line(page) if "답글" in said], [])

    def test_the_box_knows_its_reply_when_another_tab_let_its_stored_copy_go(self):
        """The stored copy is gone while the box is open. The box still tells its own reply from a new one."""
        page = self.open(1)
        card = self.failed(page, self.other)
        page.evaluate("localStorage.removeItem('limnUnsentReplies')")
        self.arrive(self.other)
        self.press_send(page, card)
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(self.said(self.other), [self.TEXT])

    def test_an_answer_whose_body_is_cut_off_is_no_answer(self):
        """The body of the 200 is lost: the thread says that the reply arrived. When the list is lost too, the text comes
        back and stays stored."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.on_reply = [self.cut_off]
        self.send(page, self.other)
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(page.evaluate(STORE), {})
        self.on_reply = [self.cut_off]
        card = self.write(page, self.review)
        page.route("**/api/pins?all=1", lambda route: route.abort("connectionreset"), times=1)
        self.press_send(page, card)
        page.wait_for_selector(".reply-box .r-err:not([hidden])")
        self.assertEqual(len(page.evaluate(STORE)), 1)

    def test_a_browser_that_refuses_storage_still_asks_whether_the_reply_arrived(self):
        """Nothing can be stored: a reply whose answer is lost is still found in the thread."""
        page = self.open(1)
        page.evaluate("()=>{Storage.prototype.setItem=()=>{throw new Error('refused')};}")
        self.on_reply = [self.lose_answer]
        card = self.send(page, self.other)
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual((page.locator(card + " .reply-box").count(), self.said(self.other)), (0, [self.TEXT]))

    def test_a_browser_that_refuses_storage_gives_an_unsent_reply_to_the_next_box(self):
        """Nothing can be stored, and a newer box is in use when the reply fails: the next box of the pin has the text."""
        page = self.open(1)
        page.evaluate("()=>{clearInterval(LIGHT_TIMER);Storage.prototype.setItem=()=>{throw new Error('refused')};}")
        held = []
        self.on_reply = [lambda route: held.append(route)]
        with page.expect_request("**/reply"):
            card = self.send(page, self.other)
        page.locator(card + ' .acts [data-act="reply-open"]').click()
        page.locator(card + " textarea.r-text").fill("다른 글")
        held[0].abort("connectionreset")
        until(page, "LINE.some(note=>note.alert)")
        page.locator(card + " textarea.r-text").fill("")
        page.locator(card + ' [data-act="reply-cancel"]').click()
        page.locator(card + ' .acts [data-act="reply-open"]').click()
        self.assertEqual(page.input_value(card + " textarea.r-text"), self.TEXT)

    def test_control_characters_the_server_drops_do_not_hide_a_reply(self):
        """A pasted C1 character is not in the stored reply, and the reply is recognised all the same."""
        page = self.open(1)
        self.on_reply = [self.lose_answer]
        self.send(page, self.other, "식 3의\u0085 부호\u009f 확인")
        self.wait_said(page, "#%d 답글은 전해졌습니다" % self.other)
        self.assertEqual(self.said(self.other), ["식 3의 부호 확인"])

    def test_the_message_gives_the_reply_to_an_open_box_and_waits_for_one_in_use(self):
        """The pin's box is open. With words of its own it keeps them, and the message stays; empty, it takes the reply."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.other)
        page = self.next_page(page)
        message = "보내지 못한 답글이 있습니다 — #%d" % self.other
        self.wait_said(page, message)
        # A new box would take the reply itself: this one is opened while the store has nothing to give.
        kept = page.evaluate("localStorage.getItem('limnUnsentReplies')")
        page.evaluate("localStorage.removeItem('limnUnsentReplies')")
        card = self.write(page, self.other, "새로 쓰는 글")
        page.evaluate("kept=>localStorage.setItem('limnUnsentReplies',kept)", kept)
        self.act(page, message)
        settle(page)
        self.assertEqual(page.input_value(card + " textarea.r-text"), "새로 쓰는 글")
        self.assertEqual(self.line(page), [message])
        page.locator(card + " textarea.r-text").fill("")
        self.act(page, message)
        until(page, "REPLY&&REPLY.el.querySelector('textarea').value===%s" % json.dumps(self.TEXT))
        self.assertEqual((page.locator(card + " .r-err").inner_text(), self.line(page)), (NOT_SENT, []))

    def test_the_message_goes_when_the_reply_arrives_after_all(self):
        """The next page said that a reply was not sent, and the server handles it then: the message is replaced."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.other)
        page = self.next_page(page)
        self.wait_said(page, "보내지 못한 답글이 있습니다 — #%d" % self.other)
        self.arrive(self.other)
        page.evaluate("loadPins()")
        arrived = "#%d 답글은 전해졌습니다" % self.other
        self.wait_said(page, arrived)
        self.assertEqual((self.line(page), page.evaluate(STORE)), ([arrived], {}))

    def test_an_account_that_may_only_look_is_given_the_text_to_copy(self):
        """The writer's role is viewer by the next visit: no box can send the reply, so the message offers its text."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.other)
        page = self.next_page(page, before="")
        page.evaluate("META.me.role='viewer'")
        page.evaluate(FREED)
        message = "보내지 못한 답글이 있습니다 — #%d" % self.other
        self.wait_said(page, message)
        self.assertEqual(page.evaluate("LINE[0].act.label"), "글 복사")

    def test_a_reply_to_a_pin_that_went_meanwhile_leaves_its_text(self):
        """The pin is deleted elsewhere while the undo is up. The server has no pin to reply to, and the text is kept to
        copy."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        card = self.write(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        self.drop(self.other)
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        self.wait_said(page, "보내지 못한 답글이 있습니다 — #%d 핀은 휴지통에 있습니다" % self.other)
        self.assertEqual([reply["text"] for reply in page.evaluate("Object.values(%s)" % STORE)], [self.TEXT])

    def test_a_reply_without_an_answer_to_a_pin_that_went_is_offered_to_copy(self):
        """The request is lost and the pin is deleted meanwhile: there is no box to go back to, so the line has the text."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        card = self.write(page, self.other)
        self.on_reply = [self.lose]
        page.locator(card + ' [data-act="reply-send"]').click()
        self.drop(self.other)
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        self.wait_said(page, "보내지 못한 답글이 있습니다 — #%d 핀은 휴지통에 있습니다" % self.other)
        self.assertEqual((page.evaluate("LINE[0].act.label"), page.evaluate("REPLY")), ("글 복사", None))

    def test_a_stored_list_does_not_call_a_reply_unsent(self):
        """Without a connection the page has only a stored list: the box has the text, and no word on its sending."""
        page = self.open(1)
        self.on_reply = [self.ignore]
        self.send(page, self.other)
        page = self.next_page(page, before="")
        page.evaluate("setPollFails(2)")
        page.evaluate(FREED)
        card = self.card(page, self.other)
        page.locator(card + ' .acts [data-act="reply-open"]').click()
        self.assertEqual(page.input_value(card + " textarea.r-text"), self.TEXT)
        self.assertEqual(page.locator(card + " .r-err:not([hidden])").count(), 0)

    def assert_closed_after_the_reply(self, page):
        """The other pin's thread has the reply, then the close; the pin is done, and the close can still be undone."""

        def record():
            """The pin as the server has it."""
            return find_record(ps.APP.snapshot_pins(), self.other)

        until(page, lambda: len(record().get("thread", [])) > 1)
        settle(page)
        self.assertEqual([entry.get("ev", "reply") for entry in record()["thread"]], ["reply", "close"])
        self.assertEqual((pin_state(record()), page.evaluate("BANNERS.size")), ("done", 0))
        page.locator('#pins .nt-row [data-act="notice-act"]').click()
        until(page, lambda: pin_state(record()) == "open")

    def test_a_pin_closed_while_its_reply_waits_stays_closed(self):
        """[완료] is pressed while the reply to the same pin still waits behind its undo: the reply goes first. Sent after
        the close, it would open the pin again."""
        page = self.open(1)
        card = self.write(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .acts [data-act="close"]').click()
        self.assert_closed_after_the_reply(page)

    def test_a_pin_closed_while_its_reply_is_on_its_way_stays_closed(self):
        """[완료] is pressed before the server has answered the reply to the same pin: the close waits for that answer."""
        page, late = self.open(1), []
        self.on_reply = [late.append]
        card = self.send(page, self.other)
        page.locator(card + ' .acts [data-act="close"]').click()
        # Requests are handled in turn: a close that did not wait is handled before this one's answer.
        page.evaluate("fetch('/api/meta').then(answer=>answer.text())")
        super().route(late[0])
        self.assert_closed_after_the_reply(page)

    def test_a_close_after_a_reply_does_not_pass_over_another_persons_change(self):
        """The reply raises the pin's revision, and the close follows it. A change by someone else in between still stops
        the close: the card that was closed did not show it."""
        page = self.open(1)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        card = self.write(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        self.arrive(self.other, "먼저 쓴 답글")
        page.locator(card + ' .acts [data-act="close"]').click()
        until(page, "BANNERS.size>0")
        self.assertEqual(page.evaluate("[...BANNERS.values()].map(n=>n.title)"), ["다른 쪽이 이 핀을 먼저 바꿨습니다"])
        until(page, lambda: self.TEXT in self.said(self.other))
        settle(page)
        self.assertEqual(pin_state(find_record(ps.APP.snapshot_pins(), self.other)), "open")

    def test_a_reply_that_fails_before_a_close_leaves_its_text(self):
        """The reply is refused by the connection and the close goes through: the pin is closed, and the words are kept."""
        page = self.open(1)
        card = self.write(page, self.other)
        self.on_reply = [self.lose]
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .acts [data-act="close"]').click()
        until(page, lambda: pin_state(find_record(ps.APP.snapshot_pins(), self.other)) == "done")
        until(page, "!!REPLY&&REPLY.id===%d" % self.other)
        self.assertEqual(page.evaluate("REPLY.el.querySelector('textarea.r-text').value"), self.TEXT)
        self.assertNotIn(self.TEXT, self.said(self.other))

    def edit_over_a_reply(self, page, between):
        """Reply to the other pin, open its edit card while the reply waits, let the reply go after `between`, then save
        the note with one word more. Answers the banners' titles."""
        page.evaluate("clearInterval(LIGHT_TIMER)")
        card = self.write(page, self.other)
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .acts [data-act="edit"]').click()
        page.locator(card + " textarea.e-note").press_sequentially(" 꼭")
        between()
        page.locator(card + ' .nt-note [data-act="notice-x"]').click()
        until(page, lambda: self.TEXT in self.said(self.other))
        settle(page)
        page.locator(card + ' [data-act="esave"]').click()
        settle(page)
        return page.evaluate("[...BANNERS.values()].map(notice=>notice.title)")

    def test_a_reply_does_not_refuse_its_writers_own_edit(self):
        """The reply raises the pin's revision under the open edit card: the note is saved at the first [저장]."""
        page = self.open(1)
        self.assertEqual(self.edit_over_a_reply(page, lambda: None), [])
        self.assertEqual(find_record(ps.APP.snapshot_pins(), self.other)["note"], "확인 꼭")

    def test_a_reply_does_not_hide_another_persons_change_from_the_edit(self):
        """Someone else changed the pin before the reply went: the edit is refused as before, and nothing is written."""
        page = self.open(1)
        titles = self.edit_over_a_reply(page, lambda: self.arrive(self.other, "먼저 쓴 답글"))
        self.assertEqual(titles, ["다른 쪽(에이전트나 자동 줄 맞춤)이 이 핀을 먼저 바꿨습니다"])
        self.assertEqual(find_record(ps.APP.snapshot_pins(), self.other)["note"], "확인")

    def test_a_confirm_sent_early_does_not_pass_the_reply_before_it(self):
        """A reply that opens the pin again still waits when the pin is confirmed, and [x] sends the confirm at once: the
        reply goes first, and the confirm is refused aloud. The other way round the pin would open again without a word."""
        page = self.open(1)
        card = self.write(page, self.review)
        page.locator(card + ' [data-act="reply-send"]').click()
        page.locator(card + ' .acts [data-act="confirm"]').click()
        page.locator('#review-pins .nt-row [data-act="notice-x"]').click()
        until(page, lambda: self.TEXT in self.said(self.review))
        settle(page)
        self.assertEqual(
            page.evaluate("[...BANNERS.values()].map(notice=>notice.title)"),
            ["핀 #%d 은 이미 다시 열렸습니다" % self.review],
        )
        record = find_record(ps.APP.snapshot_pins(), self.review)
        self.assertEqual([entry["ev"] for entry in record["thread"]], ["close", "reopen"])
