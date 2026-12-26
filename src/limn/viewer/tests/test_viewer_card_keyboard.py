"""Where the keyboard is after a card's own actions - its editor or reply box closed, the pin done, confirmed or let go.

Each of them draws the lists anew, and the control that had the focus is not in the new drawing: the focus fell to the
page, so the next Tab began at the top of the window and a screen reader lost its place."""

from limn.pins.lifecycle.rules import CloseRequest
from limn.security.access import LOCAL_ACTOR
from limn.viewer.tests.test_viewer_timeline import TimelineFixture

from helpers import ps
from helpers_access import actor
from helpers_authority import post_authority
from helpers_browser import settle

# The focused control's action and the pin of the card or row it is in; on a list tab, the tab's section.
AT = """() => {const e = document.activeElement, card = e.closest('#list [data-id]');
  return [e.dataset.act || e.tagName, card ? Number(card.dataset.id) : e.dataset.sec || null];}"""

# In the open editor: the focused control's action, its place among those that do the same, and its words.
CONTROL = """() => {const e = document.activeElement, act = e.dataset.act, form = e.closest('.edit');
  return [act || e.tagName, form && act ? [...form.querySelectorAll('[data-act="' + act + '"]')].indexOf(e) : -1,
    e.textContent];}"""


class CardKeyboard(TimelineFixture):
    """The focus after a card's action by keyboard, and after the same by mouse."""

    def press(self, page, pid, act, key="Enter"):
        """Press key on the button of pin pid's card or row that does act."""
        page.locator('#list [data-id="%d"] button[data-act="%s"]' % (pid, act)).focus()
        page.keyboard.press(key)
        settle(page)

    def test_a_closed_editor_gives_the_focus_to_the_button_that_opened_it(self):
        """[수정] closed by Escape, by [취소], by a save from the field and by [저장]: the focus is on the card's [수정]."""
        pid = self.pin()
        self.pin()
        page = self.show(2)

        def typed():
            """Words added to the note, so that the save has something to send."""
            page.keyboard.type(" 더")

        ends = {
            "escape": lambda: page.keyboard.press("Escape"),
            "cancel": lambda: self.press(page, pid, "ecancel"),
            "keys": lambda: (typed(), page.keyboard.press("Control+Enter")),
            "save": lambda: (typed(), self.press(page, pid, "esave")),
        }
        for name, end in ends.items():
            with self.subTest(end=name):
                self.press(page, pid, "edit")
                self.assertEqual(page.evaluate("document.activeElement.className"), "e-note")
                end()
                page.wait_for_function("!EDITOR.current")
                settle(page)
                self.assertEqual(page.evaluate(AT), ["edit", pid])

    def test_a_line_range_is_a_button_that_enter_and_space_press(self):
        """The line range of a card, of its editor and of a row in the Trash takes the focus and copies when pressed: it is
        a button to a screen reader too, and Space presses it like any other - it was text without a role, and Space
        scrolled the list."""
        pid, dropped = self.pin(), self.pin()
        ps.APP.pin_trash.drop_pin(
            dropped, post_authority(ps.APP.pin_trash.context().store, actor(self.WHO), "drop", dropped)
        )
        page = self.show(1)
        for case, within in (
            ("card", '#list [data-id="%d"] .head' % pid),
            ("editor", '#list [data-id="%d"] .edit' % pid),
            ("Trash", '#trash-list [data-id="%d"]' % dropped),
        ):
            with self.subTest(place=case):
                if case == "editor":
                    self.press(page, pid, "edit")
                if case == "Trash":
                    page.evaluate("openTrash()")
                    page.wait_for_selector(within + " .loc", timeout=5000)
                place = page.locator(within + " .loc")
                button = page.locator(within).get_by_role("button", name=place.inner_text(), exact=True)
                self.assertEqual(button.count(), 1)
                for key in ("Enter", " "):
                    page.evaluate("document.querySelector('#sr-news').textContent=''")
                    place.focus()
                    page.keyboard.press(key)
                    page.wait_for_function("document.querySelector('#sr-news').textContent.startsWith('복사함')")

    def test_a_save_that_fails_leaves_the_focus_on_its_button(self):
        """[저장] pressed by keyboard while the server does not answer: the card stays open with the focus on [저장], and
        the next Enter saves."""
        pid = self.pin()
        page = self.show(1)
        self.press(page, pid, "edit")
        page.keyboard.type(" 더")
        page.route("**/api/pins/*/edit", lambda route: route.abort("connectionreset"), times=1)
        self.press(page, pid, "esave")
        self.assertEqual(page.evaluate(AT), ["esave", pid])
        page.keyboard.press("Enter")
        page.wait_for_function("!EDITOR.current")
        settle(page)
        self.assertEqual(page.evaluate(AT), ["edit", pid])

    def test_a_list_drawn_anew_leaves_the_focus_in_the_open_editor(self):
        """The list is read again - a poll, another person's change - while the focus is on a control of the open editor
        that is drawn with it, a range or a line of the excerpt: the focus is on the same one after, not on the number of
        the card behind it, pressed by keyboard or by mouse."""
        pid = self.pin()
        page = self.show(1)
        self.press(page, pid, "edit")
        for act in ("level", "xp-to"):
            for hand in ("key", "pointer"):
                with self.subTest(control=act, hand=hand):
                    control = page.locator('#pins .edit [data-act="%s"]' % act).last
                    if hand == "pointer":
                        page.locator("#pins .edit .e-note").click()
                    else:
                        page.keyboard.press("Tab")
                    control.focus()
                    before = page.evaluate(CONTROL)
                    self.assertEqual(before[0], act)
                    page.evaluate("document.activeElement.old = true; drawPins()")
                    settle(page)
                    self.assertFalse(page.evaluate("!!document.activeElement.old"), "the control was not drawn anew")
                    self.assertEqual(page.evaluate(CONTROL), before)

    def test_a_closed_reply_box_gives_the_focus_to_the_button_that_opened_it(self):
        """[답글] closed by Escape and by [취소], on an open card and on a done row: the focus is on its [답글]."""
        pid, done = self.pin(), self.pin()
        ps.APP.pin_lifecycle.close_pin(
            done, post_authority(ps.APP.pin_lifecycle.context().store, actor(self.WHO), "close", done), CloseRequest()
        )
        page = self.show(1)
        for target in (pid, done):
            if target == done:
                page.locator("#sheet-tabs [data-sec=done]").click()
                settle(page)
            for end in ("escape", "cancel"):
                with self.subTest(pin="done" if target == done else "open", end=end):
                    self.press(page, target, "reply-open")
                    self.assertEqual(page.evaluate("document.activeElement.className"), "r-text")
                    if end == "escape":
                        page.keyboard.press("Escape")
                        settle(page)
                    else:
                        self.press(page, target, "reply-cancel")
                    self.assertEqual(page.evaluate(AT), ["reply-open", target])

    def test_a_card_that_leaves_gives_the_focus_to_the_card_beside(self):
        """[완료] on an open card and [확인] on one awaiting review: the focus is on the next card's number, from the last
        card on the one before, and with no card left on the tab of the list."""
        for act, section in (("close", "open"), ("confirm", "review")):
            with self.subTest(act=act):
                self.tearDown()
                self.setUp()
                first, second, third = [self.pin() for _ in range(3)]
                if section == "review":
                    for pid in (first, second, third):
                        self.close(pid)
                page = self.show(0 if section == "review" else 3)
                page.locator("#sheet-tabs [data-sec=%s]" % section).click()
                settle(page)
                # newest first: third, second, first
                self.press(page, second, act)
                self.assertEqual(page.evaluate(AT), ["view", first])
                self.press(page, first, act)
                self.assertEqual(page.evaluate(AT), ["view", third])
                self.press(page, third, act)
                self.assertEqual(page.evaluate(AT), ["sec-toggle", section])

    def test_a_card_closed_by_somebody_else_gives_the_focus_to_the_card_beside(self):
        """The card that has the focus is closed by the agent and leaves with the next list: the focus is on the next
        card's number, where Enter does nothing to that pin."""
        first, second = self.pin(), self.pin()
        page = self.show(2)
        page.locator('#list [data-id="%d"] button[data-act="close"]' % second).focus()
        page.keyboard.press("Shift")
        self.close(second)
        page.evaluate("loadPins()")
        page.wait_for_function("OPEN_ALL.length===1")
        settle(page)
        self.assertEqual(page.evaluate(AT), ["view", first])

    def test_a_button_that_goes_with_its_press_gives_the_focus_to_the_cards_number(self):
        """[풀기] goes with the mark it takes off: the focus is on the same card's number."""
        pid = self.pin()
        self.pin()
        ps.APP.pin_claims.claim_pin(
            pid, post_authority(ps.APP.pin_claims.context().store, dict(LOCAL_ACTOR), "claim", pid), 30
        )
        page = self.show(2)
        self.press(page, pid, "unclaim")
        page.wait_for_function("id => !document.querySelector('#list [data-id=\"'+id+'\"] .b-unclaim')", arg=pid)
        settle(page)
        self.assertEqual(page.evaluate(AT), ["view", pid])

    def test_a_press_with_the_mouse_moves_no_focus(self):
        """[취소] and [완료] clicked: the focus is on no other control, where a key meant for the pages would press it."""
        first, second = self.pin(), self.pin()
        page = self.show(2)
        for act in ("ecancel", "close"):
            with self.subTest(act=act):
                if act == "ecancel":
                    page.locator('#list [data-id="%d"] button[data-act="edit"]' % first).click()
                    settle(page)
                page.locator('#list [data-id="%d"] button[data-act="%s"]' % (first, act)).click()
                settle(page)
                self.assertEqual(page.evaluate(AT), ["BODY", None])
        self.assertEqual(page.evaluate("OPEN_ALL.map(p=>p.id)"), [second])

    def test_an_undo_pressed_in_the_list_gives_the_focus_to_the_card_that_comes_back(self):
        """[되돌리기] on the row that stands in a card's place, after [삭제], [완료] and [확인], by keyboard: the focus is on
        the number of the card that is back. By mouse it is on no other control."""
        for act, section in (("drop", "open"), ("close", "open"), ("confirm", "review")):
            for key in (True, False):
                with self.subTest(act=act, keyboard=key):
                    self.tearDown()
                    self.setUp()
                    pid, other = self.pin(), self.pin()
                    if section == "review":
                        self.close(pid)
                        self.close(other)
                    page = self.show(0 if section == "review" else 2)
                    page.locator("#sheet-tabs [data-sec=%s]" % section).click()
                    settle(page)
                    self.press(page, pid, act)
                    undo = page.locator("#list .nt-row [data-act=notice-act]")
                    undo.wait_for()
                    if key:
                        undo.focus()
                        page.keyboard.press("Enter")
                    else:
                        undo.click()
                    page.locator('#list .pin.card[data-id="%d"]' % pid).wait_for()
                    settle(page)
                    self.assertEqual(page.evaluate(AT), ["view", pid] if key else ["BODY", None])


class CopyInADialog(TimelineFixture):
    """A copy without the Clipboard API, which a plain http address of another host does not have (test pages have none).
    In WebKit, whose copy command says when it copied nothing; Chromium's and Firefox's say it copied."""

    BROWSER_ENGINE = "webkit"

    def test_a_line_range_copied_in_the_trash_is_on_the_clipboard(self):
        """The line range of a row in the Trash, by its button: a paste gives it, and the Trash keeps the focus on the
        button and its scroll. The text was selected outside the modal dialog, where nothing can be: nothing was copied."""
        rows = [self.pin() for _ in range(12)]
        for pid in rows:
            ps.APP.pin_trash.drop_pin(
                pid, post_authority(ps.APP.pin_trash.context().store, actor(self.WHO), "drop", pid)
            )
        page = self.show(0)
        page.evaluate("openTrash()")
        place = page.locator("#trash-list .loc").nth(5)
        place.wait_for()
        place.focus()
        scrolls = "()=>[...document.querySelectorAll('#trash, #trash *')].reduce((sum, e) => sum + e.scrollTop, 0)"
        before = page.evaluate(scrolls)
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#sr-news').textContent.startsWith('복사함')", timeout=5000)
        self.assertTrue(place.evaluate("e=>e===document.activeElement"))
        self.assertEqual(page.evaluate(scrolls), before)
        page.keyboard.press("Escape")
        page.evaluate(
            "()=>{const t=document.createElement('textarea'); t.id='pasted'; document.body.append(t); t.focus();}"
        )
        page.keyboard.press("Control+v")
        page.wait_for_function("document.querySelector('#pasted').value!==''", timeout=5000)
        self.assertRegex(page.input_value("#pasted"), r"^main\.tex L\d+-L\d+$")
