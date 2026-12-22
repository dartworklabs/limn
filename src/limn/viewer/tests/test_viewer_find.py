"""Finding a pin in the list (docs/handbook/viewer.md §핀 찾기).

The magnifier in the list's row of tools, or '/', opens a field in that row; what is typed there narrows the three tabs to
the pins that hold it. FindFlows drives it in the real viewer against the in-process server as a person (Alice): what is
found and where it is shown, what the tabs and the empty tab say, what keeps the find, how it ends, and Hangul being
composed. FindDocuments looks past the open document. FindLayout measures the row on the four device classes. The words
themselves are tools/tests/pin_find.test.mjs's.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_find.py
"""

import json

from limn.pins.lifecycle.rules import CloseRequest
from limn.security.access import LOCAL_ACTOR

import helpers_figure
from helpers import add_pin, ps
from helpers_access import ALICE, BOB, actor
from helpers_authority import post_authority
from helpers_browser import (
    BrowserBase,
    fonts_ready,
    ime_commit_ended,
    ime_compose,
    ime_end_with,
    settle,
    until,
)

A, B = actor(ALICE), actor(BOB)
SEEN = "try{localStorage.setItem('pinPrefs',%s);}catch(e){}" % json.dumps(
    json.dumps({"coach": {"touch": 1, "mouse": 1, "sel": 1, "side": 1}})
)
# The device classes a screen change is shown on (docs/handbook/workflow.md §화면 변경은 PoC를 먼저 보인다).
DEVICES = {
    "desktop": {"viewport": {"width": 1440, "height": 900}},
    "tablet-wide": {"viewport": {"width": 1024, "height": 768}, "is_mobile": True, "has_touch": True},
    "tablet": {"viewport": {"width": 768, "height": 1024}, "is_mobile": True, "has_touch": True},
    "fold": {"viewport": {"width": 673, "height": 841}, "is_mobile": True, "has_touch": True},
    "fold-wide": {"viewport": {"width": 841, "height": 673}, "is_mobile": True, "has_touch": True},
    "fold-shut": {"viewport": {"width": 344, "height": 882}, "is_mobile": True, "has_touch": True},
    "phone": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
    "phone-small": {"viewport": {"width": 320, "height": 720}, "is_mobile": True, "has_touch": True},
}
# The text under the find's wash, as the browser holds it: every range of the highlight, in the order it was added.
WASHED = "() => [...(CSS.highlights.get('limn-pin-find') || [])].map(String)"
LONG = "앞의 문단에서 이미 말한 내용이라 여기서는 줄여도 됩니다. " * 12


class FindBase(BrowserBase):
    """Four open pins (one with Bob's replies, one Bob's, one whose word stands late in a long note), one awaiting review
    whose result alone says a word, and one done."""

    def setUp(self):
        """The six pins, and the viewer's identity Alice in the people directory."""
        super().setUp()
        ps.APP.people_directory.record(A)
        self.serve_documents()
        self.store = ps.APP.pin_lifecycle.context().store
        self.plain = self.pin(4, "유사도 지표를 다시 계산해 주세요")
        self.talked = self.pin(8, "이 문장이 무엇을 가리키는지 분명하지 않습니다")
        for text in ("밀도 이야기인가요", "아니면 유사도 이야기인가요", "둘째 문장입니다", "셋째", "넷째"):
            ps.APP.pin_lifecycle.reply_pin(self.talked, text, post_authority(self.store, B, "reply", self.talked))
        self.long = self.pin(12, LONG + "\n마지막 줄의 온도")
        self.bobs = self.pin(16, "표 제목을 고쳐 주세요", B)
        self.waiting = self.pin(20, "한계를 더 적어 주세요")
        self.close(self.waiting, "표본이 적다는 한계를 적었습니다")
        self.done = self.pin(24, "그림 번호가 틀렸습니다")
        self.close(self.done, "유사도 그림의 번호를 고쳤습니다")
        ps.APP.pin_lifecycle.confirm_pin(self.done, post_authority(self.store, A, "confirm", self.done))

    def serve_documents(self):
        """The one manuscript BrowserBase serves; FindDocuments adds another before the pins are made."""

    def pin(self, line, note, who=A):
        """One pin on that line of the manuscript; returns its number."""
        return add_pin({"file": str(self.main), "lo": line, "hi": line, "page": 1, "note": note}, who).record["id"]

    def close(self, pid, reply):
        """Close pin pid as the agent would, so it awaits review."""
        ps.APP.pin_lifecycle.close_pin(
            pid, post_authority(self.store, dict(LOCAL_ACTOR), "close", pid), CloseRequest(reply=reply)
        )

    def show(self, device="desktop", lang="ko"):
        """The viewer with the pin list open."""
        page = self.open(3, init=SEEN, lang=lang, **DEVICES[device])
        page.set_default_timeout(8000)
        page.evaluate("setSide(true)")
        page.wait_for_selector("#pins .pin.card")
        settle(page)
        return page

    def find(self, page, words):
        """Open the find where it is not open, and type words in place of what it holds."""
        if page.locator("#find-open").is_visible():
            page.click("#find-open")
        page.click("#find-q")
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type(words)
        settle(page)

    def tabs(self, page):
        """What the three tabs count; None for one that says no number."""
        return page.evaluate(
            "() => [...document.querySelectorAll('#sheet-tabs b')].map(b => b.hidden ? null : +b.textContent)"
        )

    def listed(self, page):
        """The pins in the tab on screen, sorted by number."""
        return page.evaluate(
            """() => [...document.querySelectorAll('#list :is(.pin.card,.arc-row,.rv-row)[data-id]')]
              .filter(e => e.getClientRects().length).map(e => +e.dataset.id).sort((a, b) => a - b)"""
        )

    def query(self, page):
        """What the field says, or None while the find is closed."""
        return page.evaluate("() => document.querySelector('#list-find').hidden ? null : $('#find-q').value")


class FindFlows(FindBase):
    """What the find keeps, says and survives, in the real viewer."""

    def test_the_words_narrow_every_tab_and_the_list_comes_back(self):
        """A word of notes, replies and results leaves the pins that hold it, with each tab's count; the done tab says a
        number only while finding. [x] brings the whole list back and gives the magnifier the focus."""
        page = self.show()
        self.assertEqual(self.tabs(page), [4, 1, None])
        self.find(page, "유사도")
        self.assertEqual((self.tabs(page), self.listed(page)), ([2, 0, 1], sorted([self.plain, self.talked])))
        self.assertTrue(set(page.evaluate(WASHED)) == {"유사도"})
        page.click("#sheet-tabs [data-sec=done]")
        settle(page)
        self.assertEqual(self.listed(page), [self.done])
        page.click("#find-close")
        settle(page)
        self.assertEqual((self.tabs(page), self.query(page)), ([4, 1, None], None))
        self.assertEqual(page.evaluate("document.activeElement.id"), "find-open")
        self.assertEqual(page.evaluate(WASHED), [])

    def test_a_number_an_author_and_words_together(self):
        """'#N' finds that pin, a name the pins that person made, two words the pins that hold both, and one syllable will do."""
        page = self.show()
        for words, found in (
            ("#%d" % self.long, [self.long]),
            ("Bob", [self.bobs]),
            ("bob 제목", [self.bobs]),
            ("넷", [self.talked]),
        ):
            with self.subTest(words=words):
                self.find(page, words)
                self.assertEqual(self.listed(page), sorted(found))

    def test_a_word_out_of_view_is_said_on_the_card_and_opens_in_its_place(self):
        """A word in a reply folded away is quoted on the card with whose it is; a press opens the thread at that reply and
        the line goes, as the word is in view."""
        page = self.show("phone")
        self.find(page, "밀도")
        card = '#pins .pin[data-id="%d"]' % self.talked
        line = page.locator(card + " .find-in")
        self.assertEqual(line.inner_text().split("\n")[0].split()[0], "Bob")
        self.assertEqual(line.locator("mark").inner_text(), "밀도")
        line.tap()
        settle(page)
        self.assertEqual(page.locator(card + " .find-in").count(), 0)
        self.assertTrue(page.locator(card + " .msg-t", has_text="밀도 이야기인가요").is_visible())
        self.assertEqual(self.query(page), "밀도")
        self.assertIn("밀도", page.evaluate(WASHED))

    def test_no_result_here_says_where_there_is_one(self):
        """A word only the review tab holds: the open tab says it has none and leads there. A word no pin holds offers to
        clear the field, which keeps it open for other words."""
        page = self.show()
        self.find(page, "표본")
        self.assertEqual(self.tabs(page), [0, 1, 0])
        self.assertIn("열린 핀에 ‘표본’ 없음", page.inner_text("#find-none"))
        page.click("#find-none >> text=검토 대기 1건 보기")
        settle(page)
        self.assertEqual((self.listed(page), page.is_visible("#find-none")), ([self.waiting], False))
        self.find(page, "없는말")
        self.assertIn("‘없는말’ 없음", page.inner_text("#find-none"))
        self.assertEqual(page.locator("#find-none button").all_inner_texts(), ["찾기 지우기"])
        page.click("#find-none >> text=찾기 지우기")
        settle(page)
        self.assertEqual((self.query(page), self.tabs(page)), ("", [4, 1, None]))
        self.assertEqual(page.evaluate("document.activeElement.id"), "find-q")

    def test_the_counts_are_read_out_once_the_typing_rests(self):
        """A screen reader hears what the tabs' numbers show, one time for the word and not for each key."""
        page = self.show()
        page.evaluate(
            """() => {window.SAID = []; new MutationObserver(() => SAID.push($('#sr-news').textContent))
              .observe($('#sr-news'), {childList: true, characterData: true, subtree: true});}"""
        )
        self.find(page, "유사도")
        until(page, "SAID.length > 0")
        self.assertEqual(page.evaluate("SAID"), ["찾은 핀: 열린 핀 2 · 검토 대기 0 · 완료 1"])
        self.find(page, "없는말")
        until(page, "SAID.length > 1")
        self.assertEqual(page.evaluate("SAID.slice(1)"), ["‘없는말’ 없음"])

    def test_a_poll_keeps_the_words_the_focus_and_the_caret(self):
        """Pins read again while the field is typed in: another's new pin that holds the word comes in, and the field keeps
        its text, its focus and where the caret stands."""
        page = self.show()
        self.find(page, "유사도")
        page.evaluate("$('#find-q').setSelectionRange(1, 2)")
        added = self.pin(28, "여기도 유사도", B)
        page.evaluate("async () => {await loadPins();}")
        settle(page)
        self.assertEqual(self.listed(page), sorted([self.plain, self.talked, added]))
        self.assertEqual(
            page.evaluate("[document.activeElement.id, $('#find-q').selectionStart, $('#find-q').selectionEnd]"),
            ["find-q", 1, 2],
        )

    def test_a_reply_an_edit_and_a_close_keep_the_find(self):
        """A reply written on a found pin, its note edited so it no longer holds the word while the card is open, and a
        confirm: the words stay, and only what they find is listed after."""
        page = self.show()
        self.find(page, "유사도")
        card = '#pins .pin[data-id="%d"]' % self.plain
        page.click(card + " .acts [data-act=reply-open]")
        page.wait_for_selector(card + " textarea.r-text")
        page.fill(card + " textarea.r-text", "확인했습니다")
        page.evaluate("async () => {await loadPins();}")
        self.assertEqual(page.input_value(card + " textarea.r-text"), "확인했습니다")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(self.query(page), "유사도")
        page.click(card + " button[data-act=edit]")
        page.wait_for_selector("#pins textarea.e-note")
        page.fill("#pins textarea.e-note", "지표를 다시 계산해 주세요")
        page.keyboard.press("ControlOrMeta+Enter")
        until(page, "!document.querySelector('#pins textarea.e-note')")
        settle(page)
        self.assertEqual((self.query(page), self.listed(page)), ("유사도", [self.talked]))

    def test_a_pin_gone_to_from_outside_joins_the_results(self):
        """The page's number badge of a pin the words do not find goes to that pin's card, among the results, until the words
        change; the tabs count only what was found."""
        page = self.show()
        self.find(page, "유사도")
        page.evaluate("id => gotoPinRef(id)", self.bobs)
        settle(page)
        self.assertEqual(self.listed(page), sorted([self.plain, self.talked, self.bobs]))
        self.assertEqual((self.tabs(page), self.query(page)), ([2, 0, 1], "유사도"))
        self.find(page, "유사")
        self.assertEqual(self.listed(page), sorted([self.plain, self.talked]))

    def test_picking_reads_only_the_results(self):
        """[골라서 확인] over a find lists the found rows, though a pick needs more than one row to start: a find that leaves
        one does not end it, and Esc ends the pick before the find."""
        other = self.pin(30, "표를 고쳐 주세요")
        self.close(other, "표를 고쳤습니다")
        page = self.show()
        page.click("#sheet-tabs [data-sec=review]")
        self.find(page, "표")
        page.click("#review-pick")
        page.wait_for_selector("#rv-bar:not([hidden])")
        self.assertEqual(self.listed(page), sorted([self.waiting, other]))
        self.find(page, "표본")
        self.assertEqual((self.listed(page), page.is_visible("#rv-bar")), ([self.waiting], True))
        page.evaluate("document.activeElement.blur()")  # what a press on a row's text leaves
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual((page.is_visible("#rv-bar"), self.query(page)), (False, "표본"))
        page.evaluate(
            "document.activeElement.blur()"
        )  # [골라서 확인] has the focus back, and its tooltip would go first
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual((self.query(page), self.tabs(page)), (None, [4, 2, None]))

    def test_a_pick_confirms_only_the_rows_on_screen(self):
        """Two rows are ticked and the words then change to what one of them holds: the other's tick goes with its row, so
        [1건 확인] confirms the one on screen and the other still awaits review, unticked."""
        other = self.pin(30, "표를 고쳐 주세요")
        self.close(other, "표를 고쳤습니다")
        page = self.show()
        page.click("#sheet-tabs [data-sec=review]")
        self.find(page, "표")
        page.click("#review-pick")
        for pid in (self.waiting, other):
            page.check('.rv-row[data-id="%d"] input' % pid)
        self.find(page, "표본")
        self.find(page, "표")
        ticked = (
            "() => [...document.querySelectorAll('.rv-row input:checked')].map(e => +e.closest('.rv-row').dataset.id)"
        )
        self.assertEqual(page.evaluate(ticked), [self.waiting])
        page.click("#rv-go")
        page.evaluate("dispatchEvent(new Event('pagehide'))")  # the undo's time is over: what was confirmed is sent
        until(page, "async () => {await loadPins(); return DONE_ALL.length === 2;}")
        self.assertEqual(
            page.evaluate("[REVIEW_ALL, DONE_ALL].map(l => l.map(p => p.id).sort((a, b) => a - b))"),
            [[other], [self.waiting, self.done]],
        )

    def test_a_pin_gone_to_is_no_result(self):
        """A review pin the words did not find, reached from the page while picking: [모두 고르기] leaves it out though its
        row stands there, and Enter in the field passes it by."""
        other = self.pin(2, "표를 고쳐 주세요")
        self.close(other, "고쳤습니다")
        page = self.show()
        page.click("#sheet-tabs [data-sec=review]")
        self.find(page, "표본")
        page.click("#review-pick")
        page.evaluate("id => gotoPinRef(id)", other)
        settle(page)
        self.assertEqual(self.listed(page), sorted([self.waiting, other]))
        page.click("#rv-bar .rv-all")
        self.assertEqual(page.evaluate("[...REVIEW_PICK.keys()]"), [self.waiting])
        rows = "[...document.querySelectorAll('#list .rv-row')].map(r => +r.dataset.id)"
        self.assertEqual(page.evaluate(rows), [other, self.waiting])
        page.focus("#find-q")
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("+document.activeElement.closest('[data-id]').dataset.id"), self.waiting)
        self.find(page, "없는말")
        page.evaluate("id => gotoPinRef(id)", other)
        settle(page)
        page.focus("#find-q")
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("document.activeElement.id"), "find-q")

    def test_a_word_under_the_cut_of_an_explanation_is_said(self):
        """Six short lines, or six full ones, and then the word: the row cuts the explanation before it, so it quotes it,
        and pressing the quote keeps the focus on that row."""
        long = self.pin(6, "줄마다 적어 주세요")
        self.close(long, "하나\n둘\n셋\n넷\n다섯\n여섯\n바늘")
        full = self.pin(2, "이어서 적어 주세요")
        self.close(full, "가" * 144 + "바늘" + "나" * 150)
        page = self.show()
        page.click("#sheet-tabs [data-sec=review]")
        self.find(page, "바늘")
        page.click("#review-pick")
        line = page.locator('.rv-row[data-id="%d"] .find-in' % long)
        self.assertEqual(line.locator("mark").inner_text(), "바늘")
        self.assertEqual(page.locator('.rv-row[data-id="%d"] .find-in mark' % full).inner_text(), "바늘")
        line.click()
        settle(page)
        self.assertEqual(line.count(), 0)
        self.assertEqual(page.evaluate("+document.activeElement.closest('[data-id]').dataset.id"), long)

    def test_enter_goes_to_the_first_result_of_the_tab_on_screen(self):
        """Enter reaches a card of the review tab though the open tab holds the word too, and a compact card in a narrow
        window, whose link stands in place of its number."""
        focused = "+(document.activeElement.closest('[data-id]') || {dataset: {}}).dataset.id"
        page = self.show()
        page.click("#sheet-tabs [data-sec=review]")
        self.find(page, "요")
        self.assertGreater(self.tabs(page)[0], 0)
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate(focused), self.waiting)
        page.set_viewport_size({"width": 760, "height": 900})
        until(page, "document.body.classList.contains('compact')")
        page.evaluate("setSide(true)")
        settle(page)
        page.click("#sheet-tabs [data-sec=open]")
        settle(page)
        self.find(page, "유사도")
        page.keyboard.press("Enter")
        self.assertIn(page.evaluate(focused), [self.plain, self.talked])

    def test_the_focus_stays_in_the_list(self):
        """By keyboard: a found line opens the explanation of a pin closed without review and hands the focus to its row; a
        way out of an empty tab hands it to the tab it opens; a poll leaves it on such a button."""
        own = self.pin(30, "그림 크기")
        reply = "처음부터 다시 그려서 크기와 위치를 모두 맞추고 마지막에 범례를 옮겼습니다"
        ps.APP.pin_lifecycle.close_pin(own, post_authority(self.store, A, "close", own), CloseRequest(reply=reply))
        page = self.show()
        page.click("#sheet-tabs [data-sec=done]")
        self.find(page, "범례")
        line = page.locator('.arc-row[data-id="%d"] .find-in' % own)
        line.focus()
        page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(line.count(), 0)
        self.assertEqual(page.evaluate("+document.activeElement.closest('.arc-row').dataset.id"), own)
        self.find(page, "표본")
        page.focus("#find-none [data-sec=review]")
        page.evaluate("async () => {await loadPins();}")
        self.assertEqual(page.evaluate("document.activeElement.dataset.sec"), "review")
        page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(
            page.evaluate("[document.activeElement.dataset.sec, document.activeElement.role]"), ["review", "radio"]
        )

    def test_another_tab_opens_at_its_first_result(self):
        """A list left far down is read from its top once the words change, though another tab was on screen then."""
        for n in range(20):
            self.pin(4 + n, "%d번째 유사도" % n)
        page = self.show()
        page.evaluate("listScroller().scrollTop = 1500")
        page.click("#sheet-tabs [data-sec=review]")
        self.find(page, "유사도")
        page.click("#sheet-tabs [data-sec=open]")
        settle(page)
        self.assertEqual(page.evaluate("listScroller().scrollTop"), 0)

    def test_the_keys(self):
        """'/' opens the find outside a text field and types itself in one; Enter goes to the first result, and Esc from
        there closes the find; an empty field folds away when it is left."""
        page = self.show()
        page.keyboard.press("/")
        self.assertEqual((page.evaluate("document.activeElement.id"), self.query(page)), ("find-q", ""))
        page.keyboard.type("유사도/")
        self.assertEqual(self.query(page), "유사도/")
        page.keyboard.press("Backspace")
        page.keyboard.press("Enter")
        self.assertIn(
            page.evaluate("+(document.activeElement.closest('.pin') || {dataset: {}}).dataset.id"),
            [self.plain, self.talked],
        )
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual((self.query(page), self.tabs(page)), (None, [4, 1, None]))
        page.keyboard.press("/")
        page.keyboard.press("Tab")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "find-close")
        page.keyboard.press("Tab")
        until(page, "$('#list-find').hidden")

    def test_a_composition_is_the_input_methods(self):
        """Hangul being composed narrows the list as it stands and is not broken by a poll; the Enter and the Esc that end it
        do only that, and the next Esc closes the find."""
        page = self.show()
        cdp = page.context.new_cdp_session(page)
        page.click("#find-open")
        ime_compose(cdp, "ㅇ", "유")
        settle(page)
        self.assertEqual(self.listed(page), sorted([self.plain, self.talked]))
        page.evaluate("async () => {await loadPins();}")
        ime_end_with(cdp, "Enter", "유")
        settle(page)
        self.assertEqual((page.evaluate("document.activeElement.id"), self.query(page)), ("find-q", "유"))
        ime_compose(cdp, "ㅅ", "사", "삳")
        settle(page)
        self.assertEqual(self.listed(page), sorted([self.plain, self.talked]))  # 삳 is on its way to 사도
        ime_commit_ended(cdp, "사")
        ime_compose(cdp, "ㄷ", "도")
        ime_end_with(cdp, "Escape", "도")
        settle(page)
        self.assertEqual((page.evaluate("document.activeElement.id"), self.query(page)), ("find-q", "유사도"))
        page.wait_for_timeout(400)
        page.keyboard.press("Escape")
        settle(page)
        self.assertIsNone(self.query(page))

    def test_the_key_brings_the_list_back_beside_a_note_being_written(self):
        """With the list closed and its panel lent to a note, '/' shows the list with the field open; the note stays."""
        page = self.show()
        page.evaluate("setSide(false)")
        self.open_composer(page)
        page.evaluate("showComposerPanel()")
        page.wait_for_selector("#list", state="hidden")
        page.evaluate("$('#note').value = '쓰던 글'; document.activeElement.blur()")
        page.keyboard.press("/")
        settle(page)
        self.assertEqual((page.is_visible("#find-q"), page.evaluate("document.activeElement.id")), (True, "find-q"))
        self.assertEqual(page.input_value("#note"), "쓰던 글")

    def test_no_pin_no_find(self):
        """A list without a pin offers no magnifier, and '/' does nothing."""
        for pid in (self.plain, self.talked, self.long, self.bobs, self.waiting, self.done):
            ps.APP.pin_trash.drop_pin(pid, post_authority(ps.APP.pin_trash.context().store, A, "drop", pid))
        page = self.open(0, init=SEEN, **DEVICES["desktop"])
        page.evaluate("setSide(true)")
        settle(page)
        page.keyboard.press("/")
        self.assertEqual((page.is_visible("#find-open"), self.query(page)), (False, None))

    def test_a_result_is_pressed_with_the_keyboard_up(self):
        """On a phone the sheet stands higher while the field is typed in; a press on a result opens it there, though the
        press takes the focus from the field and the sheet comes down. The card is in view after."""
        page = self.show("phone")
        page.locator("#find-open").tap()
        page.set_viewport_size({"width": 390, "height": 508})
        page.keyboard.type("유사도")
        settle(page)
        tall = page.evaluate("$('#right').getBoundingClientRect().height")
        card = '#pins .pin[data-id="%d"]' % self.plain
        page.locator(card + " .b-fold").tap()
        page.set_viewport_size({"width": 390, "height": 844})
        settle(page)
        self.assertFalse(page.evaluate("document.body.classList.contains('find-typing')"))
        self.assertGreater(tall, 400)
        self.assertEqual(page.get_attribute(card + " .b-fold", "aria-expanded"), "true")
        top = page.locator(card).bounding_box()["y"]
        self.assertTrue(422 <= top < 844, top)

    def test_english(self):
        """The find's own words in English."""
        page = self.show(lang="en")
        page.click("#find-open")
        self.assertEqual(page.get_attribute("#find-q", "placeholder"), "Note, reply, number, author")
        self.find(page, "표본")
        self.assertIn("Nothing in Open pins for ‘표본’", page.inner_text("#find-none"))
        self.assertEqual(
            page.locator("#find-none button").all_inner_texts(), ["Show 1 in Awaiting review", "Clear find"]
        )


class FindDocuments(FindBase):
    """The find past the open document and past [나를 부른 핀]."""

    def serve_documents(self):
        """The manuscript, a figure document and a reviewer's PDF."""
        _ms, _fig, self.review = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        self.addCleanup(lambda: ps.APP.set_docs(None))

    def setUp(self):
        """A pin of the reviewer's PDF that calls Alice."""
        super().setUp()
        self.other = add_pin(
            {
                "page": 1,
                "frac": [0.1, 0.1, 0.3, 0.1],
                "note": "@Alice Kim 심사위원의 말인가요?",
                "kind_req": "question",
                "mentions": [ALICE["Tailscale-User-Login"]],
            },
            B,
            doc=self.review,
        ).record["id"]

    def test_other_documents_say_what_they_hold(self):
        """A word only another document's pin holds is said with the way there: [모든 문서] lists it, with the find kept."""
        page = self.show()
        self.find(page, "심사위원")
        page.click("#find-none >> text=다른 문서 1건 보기")
        settle(page)
        self.assertEqual((self.listed(page), self.query(page)), ([self.other], "심사위원"))
        self.assertEqual(page.get_attribute("#all-docs", "aria-pressed"), "true")

    def test_a_letter_being_composed_is_read_for_the_document_on_screen(self):
        """원 stands in the other document's pin (심사위원); here it is on its way to 워낙, whose pin stays listed."""
        far = self.pin(6, "워낙 깁니다")
        page = self.show()
        self.find(page, "원")
        self.assertEqual(self.listed(page), [far])

    def test_pins_that_call_me_lead_out_to_the_rest(self):
        """Over [나를 부른 핀] the way out is of that filter, not of the document."""
        page = self.show()
        page.click("#mention-filter")
        self.find(page, "심사위원")
        self.assertEqual(self.listed(page), [self.other])
        self.find(page, "유사도")
        page.click("#find-none >> text=나를 부른 핀 밖에서 찾기")
        settle(page)
        self.assertEqual(self.listed(page), sorted([self.plain, self.talked]))


class FindLayout(FindBase):
    """The row on every device class: nothing moves at rest, and the field and the first result stand over the keyboard."""

    # What is left of each height over an on-screen keyboard.
    KEYBOARD = {
        "tablet-wide": 430,
        "tablet": 680,
        "fold": 520,
        "fold-wide": 340,
        "fold-shut": 540,
        "phone": 508,
        "phone-small": 420,
    }

    def test_the_magnifier_takes_no_height(self):
        """The first card stands where it would with no magnifier in the row."""
        for name in DEVICES:
            with self.subTest(device=name):
                page = self.show(name)
                fonts_ready(page)
                top = "() => document.querySelector('#pins .pin.card').getBoundingClientRect().top"
                with_it = page.evaluate(top)
                page.evaluate("() => {$('#find-open').style.display = 'none';}")
                self.assertEqual(page.evaluate(top), with_it)
                page.context.close()

    def test_field_and_result_stand_over_the_keyboard(self):
        """With the keyboard up the field and the head of the first result are in view, nothing runs past the panel's
        sides, and the field is 16px so iOS does not zoom; left with words in it the row holds one line."""
        for name, left in self.KEYBOARD.items():
            with self.subTest(device=name):
                page = self.show(name)
                size = DEVICES[name]["viewport"]
                page.locator("#find-open").tap()
                page.set_viewport_size({"width": size["width"], "height": left})
                page.keyboard.type("유사도")
                settle(page)
                box = page.evaluate(
                    """() => {const r = s => document.querySelector(s).getBoundingClientRect(), q = $('#find-q'),
                      card = r('#pins .pin.card .head'), close = r('#find-close');
                      return {field: r('#list-find').toJSON(), card: card.bottom, font: getComputedStyle(q).fontSize,
                        close: [close.width, close.height], over: $('#list').scrollWidth - $('#list').clientWidth};}"""
                )
                self.assertGreaterEqual(box["field"]["top"], 0)
                self.assertLessEqual(box["field"]["right"], size["width"])
                self.assertLess(box["card"], left)
                self.assertEqual((box["font"], box["over"]), ("16px", 0))
                self.assertGreaterEqual(box["close"][0], 43.5)
                page.keyboard.press("Enter")  # puts the keyboard away
                page.set_viewport_size(size)
                page.locator("#sheet-tabs [data-sec=done]").tap()
                settle(page)
                self.assertEqual(self.query(page), "유사도")
                row = page.evaluate("$('#list-tools').getBoundingClientRect().height")
                self.assertLess(row, 60)
                page.context.close()
