"""What a pin's write does when no answer comes: it ends after a save's wait and says so, and what the server did all the
same is not called a failure.

A connection that dies without a word (a tunnel, a train) refuses nothing: a request without an end of its own stood for a
minute and more, and [완료] or [저장] said nothing the while (docs/handbook/viewer.md §끊긴 채 보기와 핀 쌓기)."""

from limn.security.access import LOCAL_ACTOR
from limn.viewer.tests.test_viewer_timeline import TimelineFixture

from helpers import find_record, ps, trash_records
from helpers_access import actor
from helpers_authority import post_authority
from helpers_browser import settle, until

# The failures said anywhere in the viewer.
FAILED = "[...NOTICES.values()].filter(n=>n.kind===NOTICE_KIND.ERR).map(n=>n.title+' — '+n.desc)"
UNREACHED = " 실패 — 서버에 닿지 않습니다"


class PinWritesWithoutAnswer(TimelineFixture):
    """[완료], [풀기], [수정]'s save, [확인], [다시 열기] and [되살리기] on a connection that answers nothing."""

    def claim(self, pid):
        """The agent takes the pin."""
        ps.APP.pin_claims.claim_pin(
            pid, post_authority(ps.APP.pin_claims.context().store, dict(LOCAL_ACTOR), "claim", pid), 30
        )

    def drop(self, pid):
        """Alice deletes the pin."""
        ps.APP.pin_trash.drop_pin(pid, post_authority(ps.APP.pin_trash.context().store, actor(self.WHO), "drop", pid))

    def ready(self, act):
        """A page at a pin in the state that act is for, with a short wait and no polls between: (page, pin, a function that
        starts act)."""
        pid = self.pin()
        self.pin()
        if act == "unclaim":
            self.claim(pid)
        if act == "confirm":
            self.close(pid)
        if act == "restore":
            self.drop(pid)
        page = self.show(1 if act in ("confirm", "restore") else 2)
        page.evaluate("()=>{clearInterval(LIGHT_TIMER);API_WAIT.SAVE=400;}")
        if act == "edit":
            page.locator('#list [data-id="%d"] button[data-act=edit]' % pid).click()
            page.locator("#list .edit .e-note").fill("다른 요청")
        if act == "reopen":
            page.locator('#list [data-id="%d"] [data-act=close]' % pid).click()
            page.wait_for_selector("#list .nt-row [data-act=notice-act]")
            settle(page)
        start = {
            "close": '#list [data-id="%d"] [data-act=close]' % pid,
            "unclaim": '#list [data-id="%d"] [data-act=unclaim]' % pid,
            "edit": "#list .edit [data-act=esave]",
            "reopen": "#list .nt-row [data-act=notice-act]",
        }
        run = {
            "confirm": "id=>{confirmPin(id);flushDeferred();}",
            "restore": "id=>{restorePin(id);}",
        }
        if act in start:
            return page, pid, lambda: page.locator(start[act]).click()
        return page, pid, lambda: page.evaluate(run[act], pid)

    NAMES = {
        "close": "완료",
        "unclaim": "처리 중 풀기",
        "edit": "핀 수정",
        "confirm": "확인",
        "reopen": "다시 열기",
        "restore": "되살리기",
    }

    def test_a_write_the_server_never_got_is_said_to_have_failed(self):
        """The request goes into nothing: after the wait the failure names the action, and the pin stays as it was."""
        for act, name in self.NAMES.items():
            with self.subTest(act=act):
                self.tearDown()
                self.setUp()
                page, _, start = self.ready(act)
                page.route("**/api/pins/*/" + act, lambda route: None)
                start()
                until(page, FAILED + ".length>0")
                self.assertEqual(page.evaluate(FAILED), [name + UNREACHED])

    def test_a_write_done_without_its_answer_is_not_called_a_failure(self):
        """The server does it and only the answer is lost: the lists read after it show it done, so no failure stands. The
        close still offers its undo."""
        for act in self.NAMES:
            if act == "edit":
                continue  # its card stays open with the text, and the next save finds it stored (test_viewer_save_integrity)
            with self.subTest(act=act):
                self.tearDown()
                self.setUp()
                page, pid, start = self.ready(act)
                took = []
                page.route("**/api/pins/*/" + act, lambda route, _, took=took: took.append(self.answer(route.request)))
                start()
                until(page, lambda took=took: took)
                until(page, "API_OUT===false&&!pendingWrites")
                settle(page)
                self.assertEqual(page.evaluate(FAILED), [])
                self.assertNotIn(pid, [row["id"] for row in trash_records()])
                state = find_record(ps.APP.snapshot_pins(), pid)
                self.assertEqual(bool(state.get("done")), act in ("close", "confirm"))
                if act == "close":
                    self.assertEqual(page.locator("#list .nt-row [data-act=notice-act]").count(), 1)
