"""A composer draft across documents and in a browser whose storage refuses it.

Handbook §패널 정리 (쓰던 초안은 탭에 남는다). The draft of one document over a reload of the page is in
``test_viewer_input.DraftPersistence``; here a person writes in one document, goes to another and comes back.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_drafts.py
"""

from limn.administration import serve_documents as startup_documents

from helpers import add_pin, blank_png, ps
from helpers_access import ALICE, actor
from helpers_browser import BrowserBase, settle, until

DESK = {"viewport": {"width": 1440, "height": 900}}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
NO_SELECTION = "COMPOSE.current===null&&!COMPOSE.picking&&document.querySelector('#composer').hidden"
# The note, whether the composer is open, and the titles of the messages standing.
SCREEN = "() => [$('#note').value, !$('#composer').hidden, LINE.map(n => n.title)]"
RESTORED = "작성 중이던 메모를 되살렸습니다"


class TwoDocuments(BrowserBase):
    """The manuscript and a reply letter in one instance, each with a build on screen (holds no test)."""

    WHO = ALICE

    def setUp(self):
        """BrowserBase's instance with a second LaTeX document beside the manuscript."""
        super().setUp()
        src = ps.APP.C.src
        (src / "reply.tex").write_text(self.main.read_text(encoding="utf-8"), encoding="utf-8")
        ps.APP.set_docs(startup_documents.make_docs(["ms=본문:main.tex", "rr=답변서:reply.tex"], src, ps.APP.C.paths))
        self.addCleanup(ps.APP.set_docs, None)
        for doc in ps.APP.docs:
            pages = doc.dir / "pages-20260925100000"
            pages.mkdir(parents=True, exist_ok=True)
            for number in (1, 2):
                (pages / ("page-%d.png" % number)).write_bytes(blank_png(1275, 1650))
            (doc.dir / "pages.cur").write_text(pages.name)
            (doc.dir / "built_at.txt").write_text("2026-09-25 10:00:00")
            (doc.dir / "head.txt").write_text("abc1234")

    def write(self, page, note):
        """Pick lines on page 1 and type note into the composer."""
        self.open_composer(page)
        page.evaluate(
            "note => {$('#note').value = note; $('#note').dispatchEvent(new Event('input',{bubbles:true}));}", note
        )

    def go(self, page, doc):
        """Switch to doc as the keyboard and an address do, without a press on the page, and wait for it."""
        self.assertTrue(page.evaluate("doc => switchDoc(doc)", doc))
        settle(page)


class DraftsOfTwoDocuments(TwoDocuments):
    """What a person wrote in one document is there when they come back to it, and is said on that document alone."""

    def test_a_note_comes_back_in_a_browser_whose_storage_refuses_it(self):
        """With the tab's storage full or blocked the note is kept while the page is open: another document and back, and
        it is there with its selection; once saved it does not come back."""
        for refusal in ("setItem", "getItem,setItem,removeItem"):
            with self.subTest(refuses=refusal):
                page = self.open(0, **DESK)
                page.evaluate(
                    "names => names.split(',').forEach(name => {Storage.prototype[name] = "
                    "() => {throw new DOMException('no room', 'QuotaExceededError');};})",
                    refusal,
                )
                before = len(ps.APP.snapshot_pins())
                self.write(page, "저장소가 막혀도 남는 메모")
                self.go(page, "rr")
                self.assertEqual(page.evaluate(SCREEN), ["", False, []])
                self.go(page, "ms")
                self.assertEqual(page.evaluate(SCREEN)[:2], ["저장소가 막혀도 남는 메모", True])
                page.evaluate("savePin()")
                page.wait_for_function("!COMPOSE.saving&&" + NO_SELECTION, timeout=8000)
                self.assertEqual(len(ps.APP.snapshot_pins()), before + 1)
                self.go(page, "rr")
                self.go(page, "ms")
                self.assertEqual(page.evaluate(SCREEN)[:2], ["", False])
                page.context.close()

    def test_a_newer_note_the_storage_refuses_is_the_one_that_comes_back(self):
        """The storage takes the first words and is full for the rest: what comes back is the whole note."""
        page = self.open(0, **DESK)
        self.write(page, "처음")
        page.evaluate("syncDraft()")
        page.evaluate(
            "() => {Storage.prototype.setItem = () => {throw new DOMException('no room', 'QuotaExceededError');};}"
        )
        page.evaluate("() => {$('#note').value = '처음부터 끝까지'; $('#note').dispatchEvent(new Event('input'));}")
        self.go(page, "rr")
        self.go(page, "ms")
        self.assertEqual(page.evaluate(SCREEN)[:2], ["처음부터 끝까지", True])

    def test_leaving_the_page_asks_about_a_note_only_this_page_has(self):
        """The storage refuses the note: [새로 고침] of a newer Limn asks before it reloads, and staying keeps the note,
        also from another document. A note the storage has, and one saved as a pin, are left without a question."""
        page = self.open(0, **DESK)
        asked = []
        page.on("dialog", lambda dialog: (asked.append(dialog.type), dialog.dismiss()))
        page.mouse.click(5, 5)  # a browser asks only on a page a person has used
        self.write(page, "저장소에 있는 메모")
        page.evaluate("() => {window.stayed = true; setTimeout(reloadForUpdate);}")
        page.wait_for_function("window.stayed === undefined && typeof COMPOSE !== 'undefined' && !!COMPOSE.current")
        self.assertEqual([page.evaluate(SCREEN)[0], asked], ["저장소에 있는 메모", []])
        page.evaluate(
            "() => {Storage.prototype.setItem = () => {throw new DOMException('no room', 'QuotaExceededError');};"
            "window.stayed = true;}"
        )
        page.mouse.click(5, 5)
        self.write(page, "이 페이지에만 있는 메모")
        page.evaluate("() => {setTimeout(reloadForUpdate);}")
        until(page, lambda: asked)
        self.assertEqual([page.evaluate(SCREEN)[0], asked], ["이 페이지에만 있는 메모", ["beforeunload"]])
        self.go(page, "rr")
        page.evaluate("() => {setTimeout(reloadForUpdate);}")
        until(page, lambda: len(asked) > 1)
        self.assertEqual([page.evaluate("window.stayed"), len(asked)], [True, 2])
        self.go(page, "ms")
        page.evaluate("savePin()")
        page.wait_for_function("!COMPOSE.saving&&" + NO_SELECTION, timeout=8000)
        page.evaluate("() => {setTimeout(reloadForUpdate);}")
        page.wait_for_function("window.stayed === undefined")
        self.assertEqual(len(asked), 2)

    def test_a_note_the_storage_has_room_for_again_is_left_without_a_question(self):
        """The storage was full when the note was written and is not any more when the page is left from another
        document: the note is put there, nothing is asked, and it is there after the reload."""
        page = self.open(0, **DESK)
        asked = []
        page.on("dialog", lambda dialog: (asked.append(dialog.type), dialog.accept()))
        page.mouse.click(5, 5)  # a browser asks only on a page a person has used
        page.evaluate(
            "() => {window.put = Storage.prototype.setItem;"
            "Storage.prototype.setItem = () => {throw new DOMException('no room', 'QuotaExceededError');};}"
        )
        self.write(page, "자리가 다시 난 메모")
        self.go(page, "rr")
        page.evaluate("() => {Storage.prototype.setItem = window.put; setTimeout(reloadForUpdate);}")
        page.wait_for_function("window.put === undefined && typeof COMPOSE !== 'undefined' && DOC === 'rr'")
        settle(page)
        self.go(page, "ms")
        self.assertEqual([page.evaluate(SCREEN)[:2], asked], [["자리가 다시 난 메모", True], []])

    def test_the_message_about_a_restored_note_stays_with_its_document(self):
        """'작성 중이던 메모를 되살렸습니다 [버리기]' is about the note on screen: it is gone on the next document, where
        its button would discard nothing, and is said once when the first one is open again."""
        page = self.open(0, **DESK)
        self.write(page, "본문 메모")
        self.go(page, "rr")
        self.go(page, "ms")
        self.assertEqual(page.evaluate(SCREEN), ["본문 메모", True, [RESTORED]])
        self.go(page, "rr")
        self.assertEqual(page.evaluate(SCREEN), ["", False, []])
        self.go(page, "ms")
        self.assertEqual(page.evaluate(SCREEN), ["본문 메모", True, [RESTORED]])

    def test_the_message_about_a_restored_note_goes_with_the_note(self):
        """Saved with the keyboard, the restored note is a pin: nothing is left for [버리기] to discard."""
        page = self.open(0, **DESK)
        self.write(page, "저장할 메모")
        self.go(page, "rr")
        self.go(page, "ms")
        page.focus("#note")
        page.keyboard.press("Control+Enter")
        page.wait_for_function("!COMPOSE.saving&&" + NO_SELECTION, timeout=8000)
        settle(page)
        self.assertNotIn(RESTORED, page.evaluate(SCREEN)[2])


class WritingWhileADocumentOpens(TwoDocuments):
    """The document on screen stays in use until the next one's answer comes; what is written in it meanwhile is kept."""

    def hold(self, page):
        """Hold every answer about the reply from now on; returns the held requests."""
        held = []
        page.route("**/api/meta?doc=rr*", lambda route: held.append(route))
        return held

    def leave(self, page):
        """Switch to the reply and hold its answer; returns the held requests."""
        held = self.hold(page)
        page.evaluate("() => {window.switched = switchDoc('rr');}")
        page.wait_for_function("switchPending('rr')")
        return held

    def arrive(self, page, held):
        """Let the reply's answer through and wait until the switch has ended."""
        page.unroute("**/api/meta?doc=rr*")
        for route in held:
            route.fallback()
        page.evaluate("window.switched")
        settle(page)

    def test_a_note_written_meanwhile_is_there_on_the_way_back(self):
        """On a slow connection a person goes on picking and writing until the other document opens."""
        for name, device in (("desktop", DESK), ("phone", PHONE)):
            with self.subTest(device=name):
                page = self.open(0, **device)
                held = self.leave(page)
                self.write(page, "기다리는 동안 쓴 메모")
                self.arrive(page, held)
                self.assertEqual([page.evaluate("DOC"), *page.evaluate(SCREEN)[:2]], ["rr", "", False])
                self.go(page, "ms")
                self.assertEqual(page.evaluate(SCREEN)[:2], ["기다리는 동안 쓴 메모", True])
                page.context.close()

    def test_a_pin_saved_meanwhile_leaves_no_note_behind(self):
        """A note left with the switch is picked up again and saved while the other document is still on its way: it is a
        pin, and does not come back as a draft."""
        page = self.open(0, **DESK)
        self.write(page, "쓰다 만 메모")
        held = self.leave(page)
        self.write(page, "기다리며 저장한 메모")
        page.evaluate("savePin()")
        page.wait_for_function("!COMPOSE.saving&&" + NO_SELECTION, timeout=8000)
        self.arrive(page, held)
        self.go(page, "ms")
        self.assertEqual(page.evaluate(SCREEN)[:2], ["", False])
        self.assertEqual([pin.record["note"] for pin in ps.APP.snapshot_pins()], ["기다리며 저장한 메모"])

    def test_a_pin_whose_save_answers_meanwhile_leaves_no_note_behind(self):
        """[저장] and at once another document: the save answers while that one is still on its way, also after lines were
        picked and let go of in the meantime. The note is a pin and does not come back as a draft."""
        for picks_again in (False, True):
            with self.subTest(picks_again=picks_again):
                page, saves = self.open(0, **DESK), []
                before = len(ps.APP.snapshot_pins())
                page.route("**/api/pin", lambda route, _, saves=saves: saves.append(route))
                self.write(page, "저장하고 떠난 메모")
                page.evaluate("() => {savePin();}")
                until(page, lambda saves=saves: len(saves) == 1)
                held = self.leave(page)
                if picks_again:
                    self.open_composer(page)
                    page.evaluate("cancelSelection(true)")
                page.unroute("**/api/pin")
                for route in saves:
                    route.fallback()
                until(page, "!COMPOSE.saving")
                self.arrive(page, held)
                self.go(page, "ms")
                self.assertEqual(page.evaluate(SCREEN)[:2], ["", False])
                self.assertEqual(len(ps.APP.snapshot_pins()), before + 1)
                page.context.close()

    def test_choosing_the_document_on_screen_ends_the_wait(self):
        """A person who chooses another document and, as it does not come, the one on screen again - by its number, or on
        a phone in the navigation sheet - stays there: the note comes back at once, and the late answer neither changes
        the document nor the address."""
        for name, device in (("desktop", DESK), ("phone", PHONE)):
            with self.subTest(device=name):
                page = self.open(0, **device)
                self.write(page, "두고 가려던 메모")

                def choose(doc, page=page, phone=name == "phone"):
                    """Choose doc by its number, or on a phone by its row in the navigation sheet."""
                    if phone:
                        page.evaluate("openNavigationSheet()")
                        page.click("#ns-docs-list [data-act=doc][data-doc=%s]" % doc)
                    else:
                        page.locator("#left").focus()
                        page.keyboard.press("Alt+%d" % (1 + page.evaluate("DOCS.map(d => d.key)").index(doc)))

                held = self.hold(page)
                choose("rr")
                page.wait_for_function("switchPending('rr')")
                choose("ms")
                self.assertEqual(page.evaluate(SCREEN)[:2], ["두고 가려던 메모", True])
                with page.expect_response("**/api/meta?doc=rr*"):
                    self.arrive(page, held)
                settle(page)
                self.assertEqual(page.evaluate("[DOC, hashDoc(), META.doc]"), ["ms", "ms", "ms"])
                self.assertEqual(page.evaluate(SCREEN)[:2], ["두고 가려던 메모", True])
                page.context.close()

    def test_the_note_left_with_the_switch_keeps_its_selection(self):
        """A note already written when the switch began, untouched meanwhile, comes back with the place it was picked."""
        page = self.open(0, **DESK)
        self.write(page, "먼저 쓴 메모")
        held = self.leave(page)
        page.evaluate("syncDraft()")  # as when the page hides meanwhile
        self.arrive(page, held)
        self.go(page, "ms")
        self.assertEqual(page.evaluate(SCREEN)[:2], ["먼저 쓴 메모", True])


class SourceReadsOfASelection(TwoDocuments):
    """What the composer says about a failed read of the lines it shows is true as long as it is said."""

    FAILED = "() => [...NOTICES.values()].filter(n => n.title.startsWith('원문 읽기 실패')).length"

    def widen(self, page, times=1):
        """Press the dimmed line under the range, one after another, and wait for the reads that follow."""
        for _ in range(times):
            page.evaluate("[...document.querySelectorAll('#c-xp [data-act=xp-to]')].pop().click()")
        page.wait_for_timeout(600)  # refetchSnip waits 250ms for the range to rest
        settle(page)

    def test_a_failed_read_is_over_once_the_lines_are_read(self):
        """One read of the lines fails and is said once; the next range is read and shown, and the message goes."""
        for name, device in (("desktop", DESK), ("phone", PHONE)):
            with self.subTest(device=name):
                page = self.open(0, **device)
                self.write(page, "범위를 고치는 메모")
                page.route("**/api/snippet?*", lambda route: route.fulfill(status=500, json={"error": "잠깐 못 읽음"}))
                self.widen(page)
                self.assertEqual(page.evaluate(self.FAILED), 1)
                page.unroute("**/api/snippet?*")
                self.widen(page)
                self.assertEqual(page.evaluate(self.FAILED), 0)
                page.context.close()

    # The excerpt's lines whose text nobody gave; the row of folded lines ('… 35줄') is none of them.
    UNREAD = "[...document.querySelectorAll('#c-xp .xp-row .tx')].filter(text => text.textContent === '…').length"

    def lose(self, page):
        """The server cannot be reached from now on, for any request."""
        page.route("**/api/**", lambda route: route.abort())

    def back(self, page):
        """The server answers again, and the page asks it for its state."""
        page.unroute("**/api/**")
        page.evaluate("() => { pollLight() }")

    def test_a_range_widened_while_cut_off_is_read_once_the_server_answers_again(self):
        """The range was widened with the server gone: the excerpt has '…' for the lines nobody gave it and the message
        says so. The first poll the server answers brings the lines, the range's own answer and the end of the message."""
        page = self.open(0, **DESK)
        self.write(page, "범위를 고치는 메모")
        self.lose(page)
        self.widen(page, 2)
        self.assertEqual(page.evaluate(self.FAILED), 1)
        self.assertGreater(page.evaluate(self.UNREAD), 0)
        with page.expect_response(lambda answer: "/api/snippet" in answer.url and "boxes=1" in answer.url):
            self.back(page)
        page.wait_for_function(self.FAILED.replace("() => ", "() => 0 === "))
        self.assertEqual(page.evaluate(self.UNREAD), 0)

    def test_an_edit_card_opened_while_cut_off_reads_its_lines_once_the_server_answers_again(self):
        """A pin was opened for editing with the server gone. The card stays open: the first poll the server answers
        reads its lines and its rungs."""
        pin = add_pin({"file": str(self.main), "lo": 3, "hi": 3, "note": "핀"}, actor(ALICE))
        page = self.open(1, **DESK)
        self.lose(page)
        page.click('#list .pin.card[data-id="%d"] [data-act=edit]' % pin.record["id"])
        page.wait_for_function(self.FAILED.replace("() => ", "() => 1 === "))
        self.back(page)
        page.wait_for_function("() => !!EDITOR.current.snippet && EDITOR.current.levels.length > 0")
        page.wait_for_function(self.FAILED.replace("() => ", "() => 0 === "))

    def test_the_message_of_a_closed_edit_card_ends_once_the_server_answers_again(self):
        """The card whose lines could not be read is closed: nothing on screen needs them, so nothing asks for them, and
        the message does not stay on when the server answers again."""
        pin = add_pin({"file": str(self.main), "lo": 3, "hi": 3, "note": "핀"}, actor(ALICE))
        page = self.open(1, **DESK)
        self.lose(page)
        page.click('#list .pin.card[data-id="%d"] [data-act=edit]' % pin.record["id"])
        page.wait_for_function(self.FAILED.replace("() => ", "() => 1 === "))
        settle(page)
        page.click("#list .edit [data-act=ecancel]")
        asked = []
        page.on("request", lambda request: asked.append(request.url) if "/api/snippet" in request.url else None)
        self.back(page)
        page.wait_for_function(self.FAILED.replace("() => ", "() => 0 === "))
        self.assertEqual(asked, [])

    def test_an_edit_cards_failed_read_is_over_once_its_file_is_read(self):
        """The lines of a pin opened for editing could not be read, and it is closed. Another pin of that file is
        opened and its lines come: the message about the file is gone."""
        first, second = (
            add_pin({"file": str(self.main), "lo": n, "hi": n, "note": "핀"}, actor(ALICE)) for n in (3, 8)
        )
        page = self.open(2, **DESK)
        page.route("**/api/snippet?*", lambda route: route.fulfill(status=500, json={"error": "잠깐 못 읽음"}))
        page.click('#list .pin.card[data-id="%d"] [data-act=edit]' % first.record["id"])
        page.wait_for_function(self.FAILED.replace("() => ", "() => 1 === "))
        page.unroute("**/api/snippet?*")
        page.click("#list .edit [data-act=ecancel]")
        page.click('#list .pin.card[data-id="%d"] [data-act=edit]' % second.record["id"])
        page.wait_for_function("() => !!EDITOR.current.snippet")
        self.assertEqual(page.evaluate(self.FAILED), 0)
