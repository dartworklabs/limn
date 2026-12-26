"""Individual commits, two snapshots and the last-seen range in the changes view.
Exercise desktop and phone layouts against real Git history with the comparison build faked.

The pure rules (rangePress, rangeRequest, rangeMode, seenCount) run under node from the served source; the rest drives
Chromium.

Run: LIMN_TEST_REQUIRE_BROWSER=1 uv run pytest -q src/limn/viewer/tests/test_revision_range.py
"""

import json
import os
import subprocess
import unittest
from unittest import mock

from limn.revisions import comparison, execution as revision_execution, refusal_values, window_service
from limn.security.access import LOCAL_ACTOR

from helpers import add_pin, extract_js_fn, jreq, ps, run_node
from helpers_browser import BrowserBase, clock_still, nothing_follows, settle, until
from helpers_focus import FOCUS_RING

PHONE = {"viewport": {"width": 411, "height": 908}, "is_mobile": True, "has_touch": True}
DESKTOP = {"viewport": {"width": 1440, "height": 900}}
DEFERRED_CLIPBOARD = """window.finishCopy = [];
    Object.defineProperty(navigator, 'clipboard', {
      value: {writeText: () => new Promise(done => window.finishCopy.push(done))}
    });"""


def fake_compile(spec, jobdir, timeout):
    """A comparison build that writes a minimal one-page PDF instead of running latexdiff and latexmk."""
    pdf = (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
    )
    (jobdir / "revision.pdf").write_bytes(pdf)
    return comparison.ComparisonBuilt([])


class RangeRules(unittest.TestCase):
    """The picker's rules as pure functions of the loaded rows (newest first)."""

    ROWS = [
        {"id": "c4", "parents": ["c3"]},
        {"id": "c3", "parents": ["c2", "x9"]},
        {"id": "c2", "parents": ["c1"]},
        {"id": "c1", "parents": []},
    ]

    def run_rules(self, expr: str):
        """Evaluate expr under node with the served rule functions and ROWS defined; its JSON value."""
        js = "".join(extract_js_fn(n) + "\n" for n in ("rangePress", "rangeRequest", "rangeMode", "paintedIds"))
        out = run_node(js + "const ROWS=%s;\nconsole.log(JSON.stringify(%s));" % (json.dumps(self.ROWS), expr))
        if out is None:
            self.skipTest("node not available")
        return json.loads(out)

    def test_comparison_uses_the_same_two_snapshots_in_either_order(self):
        for a, b in (("c1", "c3"), ("c3", "c1")):
            pair = self.run_rules(f"rangePress(ROWS,'{a}','{b}')")
            self.assertEqual((pair["base"], pair["end"]), ("c1", "c3"))
            self.assertTrue(pair["endSet"])
        for anchor in ("", "c2", "missing"):
            self.assertEqual(self.run_rules(f"rangePress(ROWS,'{anchor}','c2')")["mode"], "one")

    def test_the_request_of_each_mode(self):
        """A single change uses the parent. A pair compares the actual selected versions."""
        req = self.run_rules(
            "[rangeRequest({mode:'one',start:'c3',end:'c3'},null),"
            "rangeRequest({mode:'from',start:'c1',base:'c1',end:'c3'},null),"
            "rangeRequest({mode:'last',end:'c4'},{id:'c2'})]"
        )
        self.assertEqual(
            req, [{"commit": "c3", "base": ""}, {"commit": "c3", "base": "c1"}, {"commit": "c4", "base": "c2"}]
        )

    def test_the_rows_painted_are_the_servers(self):
        """A range paints the commits the server's answer names (commit_ids), nothing while it is unknown; one commit
        paints itself."""
        painted = self.run_rules(
            "[paintedIds({commit:'c4',base:'c1'},['c4','x9','c3']),paintedIds({commit:'c4',base:'c1'},null),"
            "paintedIds({commit:'c3',base:''},null)]"
        )
        self.assertEqual(painted, [["c4", "x9", "c3"], [], ["c3"]])


class SideRows(unittest.TestCase):
    """A merged line's commits are drawn as a side line under their merge."""

    def test_rows_between_a_merge_and_its_first_parent_are_its_side_line(self):
        """Pages come in ancestry order, so the rows between a merge and its first parent are the merged line; a merge
        whose first parent is not loaded marks nothing."""
        rows = [
            {"id": "m", "parents": ["t", "s2"]},
            {"id": "s2", "parents": ["s1"]},
            {"id": "s1", "parents": ["t"]},
            {"id": "t", "parents": ["r"]},
            {"id": "m2", "parents": ["gone", "x"]},
            {"id": "x", "parents": ["r"]},
        ]
        out = run_node(extract_js_fn("sideRows") + "console.log(JSON.stringify([...sideRows(%s)]));" % json.dumps(rows))
        if out is None:
            self.skipTest("node not available")
        self.assertEqual(json.loads(out), ["s2", "s1"])


class PickerBase(BrowserBase):
    """The picker's helpers in Chromium: opening the changes view, its segments, the last-seen record; the comparison
    build faked."""

    def fake_builds(self) -> None:
        """Answer every comparison build with fake_compile for this test."""
        patcher = mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *args: str) -> str:
        """Run Git in the manuscript folder; its stdout, stripped."""
        return subprocess.check_output(["git", *args], cwd=self.main.parent, text=True).strip()

    def seen_script(self, commit: str) -> str:
        """An init script that records commit as last seen for the document (the viewer's localStorage form)."""
        record = {ps.APP.docs[0].key: {"id": commit, "at": "2026-10-05 14:10"}}
        return "localStorage.setItem('limnRevSeen',%s)" % json.dumps(json.dumps(record))

    def changes(self, page, phone=False):
        """Open the changes view (the nav bar's tab, or the phone's navigation sheet) and wait until this visit has read
        the commit list and shown a commit."""
        if phone:
            page.click("#btn-pos")
            page.locator("#nav-sheet [data-mode=revisions]").click()
        else:
            page.click("#view-revisions")
        page.wait_for_function("REVISION_VIEW.rowsDoc===DOC&&REVISION_VIEW.commit!==''", timeout=15000)
        page.wait_for_selector("#revision-commits .rc-row", timeout=15000)
        return page

    def segment(self, page, mode: str):
        """Direct actions are always available above the list."""
        return page.locator("#revision-range [data-range=%s]" % mode)

    def hold_range(self, page, earlier):
        """Select a comparison partner and hold the real range response until the caller forwards it."""
        held = []

        def hold(route):
            """Leave single-commit and other revision requests on their usual paths."""
            if "base=" in route.request.url:
                held.append(route)
            else:
                route.fallback()

        page.route("**/api/revision-diff?**", hold)
        self.segment(page, "from").click()
        with page.expect_request(lambda request: "/api/revision-diff?" in request.url and "base=" in request.url):
            page.locator(f'.rc-row[data-commit="{earlier}"]').click()
        return held


class RangePicker(PickerBase):
    """The picker against a real eight-commit history (c0 oldest .. c7 newest)."""

    def setUp(self):
        """Eight commits, each adding a line 'Change n' to main.tex, by two authors; the comparison build faked."""
        super().setUp()
        self.commits = []
        for n in range(8):
            with self.main.open("a", encoding="utf-8") as stream:
                stream.write("%% Change %d\n" % n)
            if n == 0:
                self.git("init", "-q")
            self.git("add", "main.tex")
            self.git(
                "-c",
                "user.name=%s" % ("Alice Kim" if n % 2 else "Bob Park"),
                "-c",
                "user.email=a@example.com",
                "commit",
                "-qm",
                "Change %d" % n,
            )
            self.commits.append(self.git("rev-parse", "HEAD"))
        self.fake_builds()

    def test_without_a_record_the_newest_commit_opens_alone(self):
        """No last-seen record: [마지막으로 본 뒤] is hidden, the compare action is visible and the newest commit opens alone (its
        comparison PDF first, as before); the list shows every loaded commit with author and short hash."""
        page = self.changes(self.open(0))
        self.assertFalse(self.segment(page, "last").is_visible())
        self.assertTrue(self.segment(page, "from").is_visible())
        self.assertEqual(
            page.evaluate("[REVISION_VIEW.commit,REVISION_VIEW.base,REVISION_VIEW.format]"),
            [self.commits[-1], "", "pdf"],
        )
        self.assertEqual(page.locator("#revision-commits .rc-row").count(), 8)
        top = page.locator("#revision-commits .rc-row").first.inner_text()
        self.assertIn("Change 7", top)
        self.assertIn("Alice Kim", top)
        self.assertIn(self.commits[-1][:7], top)

    def test_copying_a_commit_id_keeps_the_comparison_and_picker_open(self):
        """Click, Enter and Space copy the full ID of either row while the comparison waits for a partner."""
        page = self.open(0, permissions=["clipboard-read", "clipboard-write"], **DESKTOP)
        # The viewer's normal fake HTTP origin has only the legacy copy path. HTTPS exercises the browser clipboard.
        page.goto("https://viewer.test/?lang=ko")
        page.wait_for_function("LIGHT_TIMER")
        self.changes(page)
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')  # its build asks and says no more
        self.segment(page, "from").click()
        requests = []
        page.on("request", lambda request: requests.append(request.url) if "/api/revision-" in request.url else None)
        for commit, key in ((self.commits[5], "Enter"), (self.commits[-1], "Space"), (self.commits[4], None)):
            copy = page.get_by_role("button", name=f"커밋 해시 복사 · {commit[:7]}", exact=True)
            self.assertTrue(copy.is_visible(), f"Missing copy control for commit {commit}")
            if key is None:
                copy.click()
            else:
                copy.press(key)
            copy.locator(".ic-check").wait_for()
            self.assertEqual(page.evaluate("navigator.clipboard.readText()"), commit)
            self.assertTrue(page.locator("#revision-note").is_visible())
            self.assertTrue(page.locator("#revision-commits").is_visible())
            self.assertEqual(
                page.locator(f'.rc-row[data-commit="{self.commits[-1]}"]').get_attribute("aria-pressed"), "true"
            )
            self.assertEqual(copy.get_attribute("data-tip"), f"커밋 해시 복사 · {commit[:7]}")
        self.assertEqual(requests, [])

    def test_copying_a_commit_id_fits_a_320_pixel_touch_screen(self):
        """The English control is reachable by touch at 320px, with stable width through its success feedback."""
        page = self.open(0, lang="en", viewport={"width": 320, "height": 720}, is_mobile=True, has_touch=True)
        self.changes(page, phone=True)
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')  # its build asks and says no more
        commit = self.commits[-1]
        self.segment(page, "from").tap()
        copy = page.get_by_role("button", name=f"Copy commit hash · {commit[:7]}", exact=True)
        self.assertTrue(copy.is_visible(), "Missing copy control at 320px")
        row = page.locator(f'.rc-row[data-commit="{commit}"]')
        self.assertTrue(row.locator(".rc-endpoint").is_visible())
        self.assertTrue(
            row.locator(".rc-code").evaluate(
                "hash => hash.getBoundingClientRect().right <= hash.parentElement.getBoundingClientRect().right"
            )
        )
        box = copy.bounding_box()
        self.assertGreaterEqual(box["width"], 44)
        self.assertGreaterEqual(box["height"], 44)
        self.assertLessEqual(box["x"] + box["width"], 320)
        copy.tap()
        copy.locator(".ic-check").wait_for()
        self.assertEqual(copy.bounding_box(), box)
        self.assertTrue(copy.evaluate("button => button.scrollWidth <= button.clientWidth"))
        self.assertTrue(page.locator("#revision-commits").is_visible())

    def test_copy_focus_returns_when_the_comparison_response_redraws_history(self):
        """A late range response preserves focus on the same copy button in the redrawn rows."""
        page = self.changes(self.open(0, **DESKTOP))
        earlier = self.commits[4]
        held = self.hold_range(page, earlier)
        copy = page.get_by_role("button", name=f"커밋 해시 복사 · {earlier[:7]}", exact=True)
        self.assertTrue(copy.is_visible(), "Missing copy control for the comparison base")
        copy.focus()
        original = page.locator(f'.rc-row[data-commit="{earlier}"]').element_handle()
        self.forward(held.pop())
        page.wait_for_selector(".rc-row.in:not(.end)")
        self.assertFalse(original.evaluate("row => row.isConnected"))
        self.assertTrue(copy.evaluate("button => button === document.activeElement"))

    def test_copy_confirmation_survives_redrawing_history(self):
        """An in-flight copy and a visible check both survive a late comparison response for their own commit."""
        for confirmed_before in (False, True):
            with self.subTest(confirmed_before=confirmed_before):
                page = self.changes(self.open(0, init=DEFERRED_CLIPBOARD, **DESKTOP))
                held = self.hold_range(page, self.commits[4])
                page.clock.install()
                clock_still(page)
                commit = self.commits[-1]
                copy = page.get_by_role("button", name=f"커밋 해시 복사 · {commit[:7]}", exact=True)
                copy.press("Enter")
                if confirmed_before:
                    page.evaluate("window.finishCopy.shift()()")
                    self.assertTrue(copy.locator(".ic-check").is_visible())
                    page.clock.run_for(700)

                self.forward(held.pop())
                page.wait_for_selector(".rc-row.in:not(.end)")
                if not confirmed_before:
                    page.evaluate("window.finishCopy.shift()()")
                self.assertTrue(copy.locator(".ic-check").is_visible(), "The check belongs to the redrawn commit")
                other = page.get_by_role("button", name=f"커밋 해시 복사 · {self.commits[-2][:7]}", exact=True)
                self.assertTrue(other.locator(".ic-copy").is_visible())
                page.clock.run_for(801 if confirmed_before else 1501)
                self.assertTrue(
                    copy.locator(".ic-copy").is_visible(), "Redrawing did not start a new confirmation timer"
                )

    def test_copy_refusal_clears_the_previous_confirmation_and_preserves_focus(self):
        """If the legacy fallback fails on retry, announce it and restore the focused copy action."""
        page = self.changes(self.open(0, **DESKTOP))
        self.assertFalse(page.evaluate("Boolean(navigator.clipboard)"))
        page.clock.install()
        clock_still(page)
        commit = self.commits[-1]
        copy = page.get_by_role("button", name=f"커밋 해시 복사 · {commit[:7]}", exact=True)
        copy.press("Enter")
        self.assertTrue(copy.locator(".ic-check").is_visible())
        page.evaluate("Document.prototype.execCommand = () => false")
        copy.press("Enter")
        self.assertEqual(page.locator("#sr-alert").text_content(), "클립보드에 복사하지 못했습니다.")
        self.assertTrue(copy.locator(".ic-copy").is_visible())
        self.assertTrue(copy.evaluate("button => button === document.activeElement"))

    def test_an_older_copy_response_cannot_restore_confirmation_after_a_newer_failure(self):
        """The same control continues to show the result of the latest attempt when replies arrive out of order."""
        page = self.changes(self.open(0, init=DEFERRED_CLIPBOARD, **DESKTOP))
        copy = page.get_by_role("button", name=f"커밋 해시 복사 · {self.commits[-1][:7]}", exact=True)
        copy.press("Enter")
        page.evaluate("""() => {
            navigator.clipboard.writeText = () => Promise.reject();
            Document.prototype.execCommand = () => false;
        }""")
        copy.press("Enter")
        self.assertEqual(page.locator("#sr-alert").text_content(), "클립보드에 복사하지 못했습니다.")
        page.evaluate("window.finishCopy.shift()()")
        self.assertTrue(copy.locator(".ic-copy").is_visible())

    def test_a_late_refusal_from_another_commit_cannot_replace_the_latest_clipboard(self):
        """Only the latest copy can fall back, and earlier completed successes keep their checks."""
        page = self.open(0, permissions=["clipboard-read", "clipboard-write"], **DESKTOP)
        page.goto("https://viewer.test/?lang=ko")
        page.wait_for_function("LIGHT_TIMER")
        self.changes(page)
        page.clock.install()
        clock_still(page)
        completed, delayed, latest = self.commits[3:6]
        page.evaluate(
            """delayed => {
                const write = navigator.clipboard.writeText.bind(navigator.clipboard);
                navigator.clipboard.writeText = text => text === delayed
                    ? new Promise((resolve, reject) => { window.refuseEarlier = reject; }) : write(text);
            }""",
            delayed,
        )
        completed_button, delayed_button, latest_button = (
            page.get_by_role("button", name=f"커밋 해시 복사 · {commit[:7]}", exact=True)
            for commit in (completed, delayed, latest)
        )
        completed_button.press("Enter")
        completed_button.locator(".ic-check").wait_for()
        delayed_button.press("Enter")
        latest_button.press("Enter")
        latest_button.locator(".ic-check").wait_for()
        self.assertEqual(page.evaluate("navigator.clipboard.readText()"), latest)
        page.evaluate("window.refuseEarlier()")
        self.assertEqual(page.evaluate("navigator.clipboard.readText()"), latest)
        self.assertTrue(latest_button.locator(".ic-check").is_visible())
        self.assertTrue(completed_button.locator(".ic-check").is_visible())
        self.assertTrue(delayed_button.locator(".ic-copy").is_visible())

    def test_since_last_seen_opens_the_range_in_the_source_diff(self):
        """With c4 last seen, the view opens on [마지막으로 본 뒤 3]: the source diff from c4 to the newest (base=c4 on
        the request), the three newer rows marked new and in the range, a line saying where reading stopped."""
        urls = []
        page = self.open(0, init=self.seen_script(self.commits[4]))
        page.on("request", lambda r: urls.append(r.url))
        self.changes(page)
        page.wait_for_function("REVISION_VIEW.seenState==='ok'", timeout=15000)
        self.assertIn("마지막으로 본 뒤 3", " ".join(page.inner_text("#revision-range").split()))
        last = self.segment(page, "last")
        self.assertEqual(last.get_attribute("aria-pressed"), "true")
        self.assertIn("3", last.inner_text())
        page.wait_for_function("REVISION_VIEW.sourceCommit&&REVISION_VIEW.format==='source'", timeout=15000)
        self.assertEqual(
            page.evaluate("[REVISION_VIEW.commit,REVISION_VIEW.base]"), [self.commits[-1], self.commits[4]]
        )
        diff = page.inner_text("#revision-diff")
        self.assertIn("Change 7", diff)
        self.assertIn("Change 5", diff)
        self.assertNotIn("+% Change 4", diff)
        self.assertIn("커밋 3개", page.inner_text("#revision-status"))
        self.assertEqual(page.locator("#revision-commits .rc-row.new").count(), 3)
        self.assertEqual(page.locator("#revision-commits .rc-row.in").count(), 3)
        self.assertEqual(page.locator("#revision-commits .rc-seen").count(), 1)
        self.assertTrue(any("base=" + self.commits[4] in u for u in urls if "/api/revision-diff" in u), urls)
        self.assertFalse(any("/api/revision-build" in u for u in urls), "a range builds its PDF only on [변경 PDF]")

    def test_choose_either_endpoint_first_and_return_to_a_single_commit(self):
        page = self.changes(self.open(0, init=self.seen_script(self.commits[4])))
        for first, second in ((2, 5), (5, 2)):
            page.locator(f'.rc-row[data-commit="{self.commits[first]}"]').click()
            self.assertEqual(page.evaluate("REVISION_VIEW.base"), "")
            seq = page.evaluate("REVISION_VIEW.seq")
            self.segment(page, "from").click()
            self.assertEqual(page.evaluate("REVISION_VIEW.seq"), seq)
            self.assertTrue(page.locator("#revision-note").is_visible())
            page.locator(f'.rc-row[data-commit="{self.commits[second]}"]').click()
            page.wait_for_function("REVISION_VIEW.rangeIds && REVISION_VIEW.rangeIds.length===3")
            self.assertEqual(
                page.evaluate("[REVISION_VIEW.base,REVISION_VIEW.commit]"), [self.commits[2], self.commits[5]]
            )
            self.assertEqual(page.locator(".rc-row.in").count(), 3)
            self.assertEqual(page.locator(".rc-row.base").get_attribute("data-commit"), self.commits[2])
            self.assertNotIn("+% Change 2", page.inner_text("#revision-diff"))
            self.segment(page, "one").click()
            self.assertEqual(page.evaluate("[REVISION_VIEW.commit,REVISION_VIEW.base]"), [self.commits[5], ""])

    def test_last_seen_is_kept_for_the_document_in_this_browser(self):
        """Leaving the changes view records the newest commit; back in it, [마지막으로 본 뒤 0] cannot be pressed; after
        a new commit it reads 1 and opens that commit's range."""
        page = self.changes(self.open(0))
        page.click("#view-manuscript")
        stored = json.loads(page.evaluate("localStorage.getItem('limnRevSeen')"))
        self.assertEqual(stored[ps.APP.docs[0].key]["id"], self.commits[-1])
        self.changes(page)
        last = self.segment(page, "last")
        self.assertTrue(last.is_visible())
        self.assertTrue(last.is_disabled())
        self.assertIn("0", last.inner_text())
        page.click("#view-manuscript")
        with self.main.open("a", encoding="utf-8") as stream:
            stream.write("% Change 8\n")
        self.git("-c", "user.name=Alice Kim", "-c", "user.email=a@example.com", "commit", "-qam", "Change 8")
        newest = self.git("rev-parse", "HEAD")
        self.changes(page)
        page.wait_for_function(
            "REVISION_VIEW.commit===%s&&REVISION_VIEW.seenState==='ok'" % json.dumps(newest), timeout=15000
        )
        self.assertEqual(self.segment(page, "last").get_attribute("aria-pressed"), "true")
        self.assertIn("1", self.segment(page, "last").inner_text())
        self.assertEqual(page.evaluate("REVISION_VIEW.base"), self.commits[-1])

    def stored_seen(self, page) -> str:
        """The last-seen commit this browser holds for the document."""
        return json.loads(page.evaluate("localStorage.getItem('limnRevSeen')"))[ps.APP.docs[0].key]["id"]

    def commit_more(self, n: int) -> None:
        """n more commits, each adding a line."""
        for k in range(n):
            with self.main.open("a", encoding="utf-8") as stream:
                stream.write("%% More %d\n" % k)
            self.git("-c", "user.name=Alice Kim", "-c", "user.email=a@example.com", "commit", "-qam", "More %d" % k)
            self.commits.append(self.git("rev-parse", "HEAD"))

    def test_a_record_beyond_the_first_page_is_counted_by_the_server(self):
        """34 commits after the last-seen one (more than a page of 30): [마지막으로 본 뒤 34] opens that range, every
        loaded row is new, and leaving records the newest commit."""
        seen = self.commits[-1]
        self.commit_more(34)
        page = self.changes(self.open(0, init=self.seen_script(seen)))
        page.wait_for_function("REVISION_VIEW.seenState==='ok'", timeout=15000)
        self.assertIn("34", self.segment(page, "last").inner_text())
        self.assertEqual(page.evaluate("[REVISION_VIEW.base,REVISION_VIEW.commit]"), [seen, self.commits[-1]])
        self.assertEqual(page.locator("#revision-commits .rc-row.new").count(), 30)
        page.click("#view-manuscript")
        self.assertEqual(self.stored_seen(page), self.commits[-1])

    def test_a_page_of_older_commits_that_does_not_come_is_said_and_can_be_asked_for_again(self):
        """[이전 커밋 더 보기] with the server out of reach: the status line says so and its [다시 시도] reads the page."""
        self.commit_more(34)
        page = self.changes(self.open(0))
        page.route("**/api/revisions?before=*", lambda route: route.abort(), times=1)
        page.click("#revision-more")
        page.wait_for_function("/^변경사항 읽기 실패/.test($('#sr-alert').textContent)", timeout=5000)
        self.assertEqual(page.locator("#revision-commits .rc-row").count(), 30)
        page.get_by_role("button", name="다시 시도").first.click()
        page.wait_for_function("document.querySelectorAll('#revision-commits .rc-row').length===42", timeout=5000)

    def test_older_commits_asked_for_by_key_keep_the_keyboard_in_the_list(self):
        """Enter on [이전 커밋 더 보기] leaves the focus on it while there is more, then on the first commit it brought."""
        self.commit_more(64)
        page = self.changes(self.open(0))
        focused = "[document.activeElement.id, document.activeElement.dataset.commit || '']"
        page.locator("#revision-more").press("Enter")
        page.wait_for_function("document.querySelectorAll('#revision-commits .rc-row').length===60")
        self.assertEqual(page.evaluate(focused), ["revision-more", ""])
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('#revision-commits .rc-row').length===72")
        self.assertEqual(page.evaluate(focused), ["", self.commits[-61]])

    def test_the_lists_rows_keep_their_focus_rings(self):
        """The history scrolls and cuts what passes its sides, and its rows and [이전 커밋 더 보기] fill its width: each
        draws its ring inside itself, whole, on the first row, the last and the button below them."""
        self.commit_more(34)
        page = self.changes(self.open(0))
        for target in ("button.rc-row >> nth=0", "button.rc-row >> nth=-1", "#revision-more"):
            page.locator("#revision-commits " + target).focus()
            page.keyboard.press("Shift")
            got = page.evaluate(FOCUS_RING)
            self.assertEqual((got["style"], got["colour"]), ("solid", got["ring"]), (target, got))
            self.assertEqual(got["ringPast"], [0, 0, 0, 0], (target, got))

    def test_a_record_the_history_no_longer_has_says_so(self):
        """A last-seen commit the server cannot find (rewritten history): the segment says so and cannot be pressed,
        the newest commit opens alone, and leaving then records the newest."""
        page = self.changes(self.open(0, init=self.seen_script("0" * 40)))
        page.wait_for_function("REVISION_VIEW.seenState==='gone'&&REVISION_VIEW.base===''", timeout=15000)
        last = self.segment(page, "last")
        self.assertTrue(last.is_visible())
        self.assertTrue(last.is_disabled())
        self.assertIn("기록한 커밋을 찾을 수 없음", last.inner_text())
        self.assertEqual(page.evaluate("REVISION_VIEW.commit"), self.commits[-1])
        page.click("#view-manuscript")
        self.assertEqual(self.stored_seen(page), self.commits[-1])

    def test_a_record_older_than_the_window_says_so_and_is_kept(self):
        """With a window of 5, the last-seen c1 is this document's commit but older than the window: the segment says
        so (not "not found") and cannot be pressed, and leaving keeps the record."""
        with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 5):
            page = self.changes(self.open(0, init=self.seen_script(self.commits[1])))
            page.wait_for_function("REVISION_VIEW.seenState==='old'", timeout=15000)
            last = self.segment(page, "last")
            self.assertTrue(last.is_disabled())
            self.assertIn("기록한 커밋이 최근 500개보다 오래됨", last.inner_text())
            page.click("#view-manuscript")
            self.assertEqual(self.stored_seen(page), self.commits[1])

    def test_an_unresolved_record_is_never_overwritten(self):
        """When the server cannot answer for the last-seen commit (a failed request), leaving keeps the record."""
        page = self.open(0, init=self.seen_script(self.commits[4]))

        def fail_ranges(route):
            """Answer a range request with 503; let the rest through."""
            if "base=" in route.request.url:
                return route.fulfill(
                    status=503, content_type="application/json", body='{"error":"x","reason":"diff_unreadable"}'
                )
            return route.fallback()

        page.route("**/api/revision-diff*", fail_ranges)
        self.changes(page)
        page.wait_for_function("REVISION_VIEW.seenState==='error'", timeout=15000)
        page.click("#view-manuscript")
        self.assertEqual(self.stored_seen(page), self.commits[4])

    def test_a_new_build_never_builds_a_range_pdf(self):
        """A range's comparison PDF is built only on [변경 PDF]: when the document is read again while it is shown (a
        new build), the range comes back in its source diff and no build is started."""
        posts = []
        page = self.open(0, init=self.seen_script(self.commits[4]))
        page.on(
            "request", lambda r: posts.append(r.url) if r.method == "POST" and "/api/revision-build" in r.url else None
        )
        self.changes(page)
        page.wait_for_function("REVISION_VIEW.seenState==='ok'", timeout=15000)
        page.click("#revision-pdf-tab")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas', timeout=15000)
        self.assertEqual(len(posts), 1)
        page.evaluate("loadRevisions()")
        page.wait_for_function(
            "REVISION_VIEW.rowsDoc===DOC&&REVISION_VIEW.format==='source'&&REVISION_VIEW.sourceCommit!==''",
            timeout=15000,
        )
        page.wait_for_timeout(500)
        self.assertEqual(len(posts), 1, posts)

    def busy_answers(self, page, times: int) -> list:
        """The first `times` POST /api/revision-build answered busy, as while another comparison runs; those answered."""
        answered: list = []

        def answer(route):
            if route.request.method == "POST" and len(answered) < times:
                answered.append(route.request.url)
                body = {"error": "이 문서의 비교 PDF를 만드는 중입니다.", "reason": "busy"}
                return route.fulfill(status=409, content_type="application/json", body=json.dumps(body))
            return route.fallback()

        page.route("**/api/revision-build*", answer)
        return answered

    def test_a_comparison_waits_for_the_one_before_it(self):
        """A document builds one comparison at a time and opening the view starts the newest commit's, so a commit pressed
        meanwhile is answered busy. It says it waits and shows its own PDF when that one ends, with no second press. It
        stopped on the answer, saying one was being built, for good."""
        page = self.open(0, init=self.seen_script(self.commits[4]))
        answered = self.busy_answers(page, 2)
        self.changes(page)
        page.wait_for_function("REVISION_VIEW.seenState==='ok'", timeout=15000)
        page.click("#revision-pdf-tab")
        page.wait_for_function("()=>/앞선 비교 PDF/.test($('#revision-status').textContent)", timeout=15000)
        page.wait_for_selector('.revision-page[data-state="ready"] canvas', timeout=15000)
        self.assertEqual(len(answered), 2)

    def test_a_comparison_left_stops_waiting_and_coming_back_asks_again(self):
        """Leaving one commit's PDF for the source diff while it waits ends the wait: nothing more is asked, and the promise
        goes from the status line, which a commit's source diff does not write. Coming back to the PDF asks again, and it
        shows when the one before it ends."""
        page = self.open(0)
        answered = self.busy_answers(page, 3)
        self.changes(page)
        page.wait_for_function("()=>/앞선 비교 PDF/.test($('#revision-status').textContent)", timeout=15000)
        page.click("#revision-source-tab")
        page.wait_for_function("REVISION_VIEW.format==='source'", timeout=15000)
        left = len(answered)
        nothing_follows(page, 1500)
        self.assertEqual(len(answered), left)
        self.assertNotIn("앞선 비교 PDF", page.locator("#revision-status").text_content())
        page.click("#revision-pdf-tab")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas', timeout=15000)
        self.assertEqual(len(answered), 3)

    def test_coming_back_to_a_comparison_that_failed_builds_it_again(self):
        """A range's comparison PDF fails, the reader looks at its source diff and presses [변경 PDF] again: it is asked
        for once more and shows. Before, the pane stayed empty under the range's summary, without the reason."""
        page = self.open(0, init=self.seen_script(self.commits[4]))
        self.changes(page)
        page.wait_for_function("REVISION_VIEW.seenState==='ok'", timeout=15000)
        failed = refusal_values.StepFailed("compile_failed")
        with mock.patch.object(revision_execution, "revision_compile", return_value=failed):
            page.click("#revision-pdf-tab")
            page.wait_for_function("()=>/^비교 PDF: /.test($('#revision-status').textContent)", timeout=15000)
        page.click("#revision-source-tab")
        page.wait_for_function("REVISION_VIEW.format==='source'", timeout=5000)
        page.click("#revision-pdf-tab")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas', timeout=5000)

    def test_desktop_lays_the_list_beside_the_changes(self):
        """At 1440x900 the list is a 304px column left of the changes, rows at least 48px, the quick range in the
        history, and nothing overflows the view sideways."""
        page = self.changes(self.open(0, **DESKTOP))
        aside = page.locator("#revision-commits").bounding_box()
        pane = page.locator("#revision-pane").bounding_box()
        self.assertAlmostEqual(aside["width"], 304, delta=1)
        self.assertLessEqual(aside["x"] + aside["width"], pane["x"] + 1)
        self.assertGreater(pane["width"], 480)
        heights = page.eval_on_selector_all(
            "#revision-commits .rc-row", "rs=>rs.map(r=>r.getBoundingClientRect().height)"
        )
        self.assertGreaterEqual(min(heights), 48)
        self.assertFalse(page.is_visible("#revision-head"))
        self.assertFalse(page.is_visible("#revision-note"))
        compare = self.segment(page, "from")
        compare.press("Enter")
        self.assertTrue(page.is_visible("#revision-note"))
        rng = page.locator("#revision-range").bounding_box()
        self.assertGreaterEqual(rng["x"], aside["x"])
        self.assertLessEqual(rng["x"] + rng["width"], aside["x"] + aside["width"])
        compare.press("Escape")
        self.assertFalse(page.is_visible("#revision-note"))
        compare.press("Enter")
        compare.press("Space")
        self.assertFalse(page.is_visible("#revision-note"))
        self.assertEqual(page.locator("#revision-pane").bounding_box()["y"], pane["y"])
        self.assertTrue(page.evaluate("(v=>v.scrollWidth<=v.clientWidth)(document.getElementById('revision-view'))"))

    def test_phone_shows_five_rows_above_the_changes_and_more_on_request(self):
        """On a phone the list sits above the changes with five 56px rows and [더 보기]; pressing it shows the rest.
        Each comparison action answers a 44px touch and the control fits the width."""
        page = self.changes(self.open(0, **PHONE), phone=True)
        rows = page.locator("#revision-commits .rc-row")
        self.assertEqual(sum(rows.nth(i).is_visible() for i in range(rows.count())), 5)
        heights = page.eval_on_selector_all(
            "#revision-commits .rc-row", "rs=>rs.filter(r=>r.offsetParent).map(r=>r.getBoundingClientRect().height)"
        )
        self.assertGreaterEqual(min(heights), 56)
        aside = page.locator("#revision-commits").bounding_box()
        pane = page.locator("#revision-pane").bounding_box()
        self.assertLessEqual(aside["y"] + aside["height"], pane["y"] + 1)
        summary = page.locator("#revision-range")
        self.assertEqual(summary.bounding_box()["height"], 45)
        self.assertEqual(page.locator("#revision-controls .revision-formats").bounding_box()["height"], 36)
        self.segment(page, "from").tap()
        hits = page.eval_on_selector_all(
            "#revision-range button",
            "bs=>bs.filter(b=>b.offsetParent).map(b=>b.getBoundingClientRect().height)",
        )
        self.assertTrue(hits and min(hits) >= 44, hits)
        rng = page.locator("#revision-range").bounding_box()
        self.assertLessEqual(rng["x"] + rng["width"], 411)
        page.click("#revision-more")
        self.assertEqual(sum(rows.nth(i).is_visible() for i in range(rows.count())), 8)


class LongManuscript(PickerBase):
    """A manuscript longer than the screen, and a pin closed on the commit that rewrote one of its paragraphs."""

    def setUp(self):
        """A manuscript of 300 paragraphs in one commit (self.long), then a rewrite of its paragraph 40 (self.edit), on
        which a pin is closed (self.pin)."""
        super().setUp()
        self.fake_builds()
        self.git("init", "-q")
        self.git("config", "user.name", "Alice Kim")
        self.git("config", "user.email", "a@example.com")
        self.commit("First")
        paragraphs = ["Paragraph %d of the manuscript.\n" % n for n in range(300)]
        self.main.write_text("".join(["\\begin{document}\n", *paragraphs, "\\end{document}\n"]), encoding="utf-8")
        self.long = self.commit("Long")
        self.rewrite("Paragraph 40 of", "Paragraph forty of")
        self.edit = self.commit("Edit")
        self.pin = add_pin(
            {"file": str(self.main), "page": 1, "lo": 42, "hi": 42, "note": "Spell it", "frac": [0.2, 0.22, 0.6, 0.04]},
            LOCAL_ACTOR,
        ).record["id"]
        status, _, body = self.talk(jreq("POST", "/api/pins/%d/close" % self.pin, {"ref": self.edit[:8]}))
        self.assertEqual(status, 200, body)

    def commit(self, subject: str) -> str:
        """Commit the manuscript as subject; its SHA."""
        self.git("add", "main.tex")
        self.git("commit", "-qm", subject)
        return self.git("rev-parse", "HEAD")

    def rewrite(self, old: str, new: str) -> None:
        """Replace old with new in the manuscript."""
        self.main.write_text(self.main.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


class ScrollKeys(LongManuscript):
    """The scroll keys over the changes view, whose scrollers take no focus of their own."""

    def test_a_scroll_key_moves_the_comparison_after_its_button_was_pressed(self):
        """[소스 diff] opens a patch longer than the screen and keeps the focus, as does a commit picked from the list, which
        has no more than it shows: PageDown and End move the patch, not the manuscript waiting behind it, and no ring goes
        round it."""
        page = self.changes(self.open(0, **DESKTOP))
        page.click('#revision-commits .rc-row[data-commit="%s"]' % self.long)
        page.click("#revision-source-tab")
        page.wait_for_function("document.querySelectorAll('#revision-diff .rd-code').length > 250")
        page.locator("#revision-source-tab").focus()
        tops = (
            "()=>['#revision-source','#revision-diff','#left'].map(s=>Math.round(document.querySelector(s).scrollTop))"
        )
        self.assertEqual(page.evaluate(tops), [0, 0, 0])
        page.keyboard.press("PageDown")
        page.wait_for_function("(%s)().slice(0,2).some(top => top > 300)" % tops)
        self.assertEqual(page.evaluate("getComputedStyle(document.activeElement).outlineStyle"), "none")
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("End")
        page.wait_for_function("(%s)().slice(0,2).some(top => top > 3000)" % tops)
        self.assertEqual(page.evaluate(tops)[2], 0)


class PinFiles(LongManuscript):
    """The file menu of a pin's source diff, whose change is in two files with the same line numbers."""

    def test_the_pins_lines_stay_marked_through_the_file_menu(self):
        """The whole patch and the pin's own file mark the pin's line, and only there does the guide speak of it."""
        (self.main.parent / "intro.tex").write_text("".join("Intro %d.\n" % n for n in range(60)), encoding="utf-8")
        self.rewrite("Paragraph forty of", "Paragraph 40th of")
        self.git("add", "intro.tex")
        commit = self.commit("Two files")
        self.assertEqual(self.talk(jreq("POST", "/api/pins/%d/reopen" % self.pin, {}))[0], 200)
        changes = [{"file": "main.tex", "lo": 42, "hi": 42}, {"file": "intro.tex", "lo": 1, "hi": 60}]
        close = jreq("POST", "/api/pins/%d/close" % self.pin, {"ref": commit[:8], "changes": changes})
        self.assertEqual(self.talk(close)[0], 200)
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        page.evaluate("id => { showChange(id); }", self.pin)
        page.wait_for_selector("#revision-diff .rd-pin")
        menu, marked = page.locator("#revision-file"), page.locator("#revision-diff .rd-pin .rd-code")
        guide, claim = page.locator("#revision-pin .rp-msg"), "강조한 줄이 핀 범위입니다"
        opened = marked.all_inner_texts()
        self.assertEqual((len(opened), guide.inner_text()), (1, claim))
        for choice, lines, says in (("전체 파일", opened, claim), ("intro.tex", [], ""), ("main.tex", opened, claim)):
            menu.select_option(label=choice)
            self.assertEqual((marked.all_inner_texts(), guide.inner_text()), (lines, says), choice)

    def test_a_commit_without_the_pins_file_is_not_said_to_show_a_near_line(self):
        """The pin was closed on a commit that changed another file alone: no line is marked or gone to, and the guide
        says that the diff does not have the pin's file."""
        (self.main.parent / "intro.tex").write_text("".join("Intro %d.\n" % n for n in range(60)), encoding="utf-8")
        self.main.write_text(
            self.main.read_text(encoding="utf-8").replace("\\end{document}", "\\input{intro}\n\\end{document}"),
            encoding="utf-8",
        )
        self.git("add", "intro.tex")
        self.commit("The file")
        (self.main.parent / "intro.tex").write_text("".join("Intro no. %d.\n" % n for n in range(60)), encoding="utf-8")
        self.git("add", "intro.tex")
        commit = self.commit("Another file")
        self.assertEqual(self.talk(jreq("POST", "/api/pins/%d/reopen" % self.pin, {}))[0], 200)
        self.assertEqual(self.talk(jreq("POST", "/api/pins/%d/close" % self.pin, {"ref": commit[:8]}))[0], 200)
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        page.evaluate("id => { showChange(id); }", self.pin)
        page.wait_for_selector("#revision-diff .rd-add")
        settle(page)
        self.assertEqual(page.locator("#revision-diff .rd-pin").count(), 0)
        self.assertEqual(page.locator("#revision-pin .rp-msg").inner_text(), "이 커밋의 diff에 핀의 파일이 없습니다")

    def test_the_guide_says_nothing_of_the_lines_before_the_diff_is_read(self):
        """While the commit's diff is on its way, and after it failed, the guide does not say what is in it: it said that
        the pin's file is not, for want of any file. Read at last, it speaks of the marked line."""
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        held = []
        page.route("**/api/revision-diff?*", lambda route: held.append(route))
        page.evaluate("id => { showChange(id); }", self.pin)
        guide = page.locator("#revision-pin .rp-msg")
        until(page, lambda: held)
        self.assertEqual(guide.inner_text(), "")
        with page.expect_event("requestfailed"):
            held.pop().abort()
        page.wait_for_function("/읽지 못했습니다/.test($('#revision-diff').textContent)", timeout=5000)
        self.assertEqual(guide.inner_text(), "")
        page.click("#revision-pdf-tab")
        page.click("#revision-source-tab")
        until(page, lambda: held)
        held.pop().fallback()
        page.wait_for_selector("#revision-diff .rd-pin")
        self.assertEqual(guide.inner_text(), "강조한 줄이 핀 범위입니다")

    def test_a_pin_whose_changes_are_in_another_file_says_so(self):
        """The commit changed the pin's file too, but the pin was closed with a change of another file alone: the diff
        shows that change, and the guide says where it is, not that the commit left the pin's file alone."""
        (self.main.parent / "intro.tex").write_text("".join("Intro %d.\n" % n for n in range(60)), encoding="utf-8")
        self.rewrite("Paragraph forty of", "Paragraph 40th of")
        self.git("add", "intro.tex")
        commit = self.commit("Two files")
        self.assertEqual(self.talk(jreq("POST", "/api/pins/%d/reopen" % self.pin, {}))[0], 200)
        changes = [{"file": "intro.tex", "lo": 1, "hi": 60}]
        close = jreq("POST", "/api/pins/%d/close" % self.pin, {"ref": commit[:8], "changes": changes})
        self.assertEqual(self.talk(close)[0], 200)
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        page.evaluate("id => { showChange(id); }", self.pin)
        page.wait_for_selector("#revision-diff .rd-add")
        settle(page)
        self.assertEqual(
            page.locator("#revision-pin .rp-msg").inner_text(),
            "이 핀의 변경 1곳만 보입니다 (에이전트가 기록한 줄) · 이 핀의 변경은 다른 파일에 있습니다",
        )

    def test_a_file_chosen_stays_when_the_diffs_tab_was_pressed_twice_while_it_was_read(self):
        """[소스 diff], away and back over a slow connection asks for the diff once: no later answer undoes the choice."""
        (self.main.parent / "intro.tex").write_text("".join("Intro %d.\n" % n for n in range(60)), encoding="utf-8")
        self.rewrite("Paragraph forty of", "Paragraph 40th of")
        self.git("add", "intro.tex")
        self.commit("Two files")
        page = self.changes(self.open(0, **DESKTOP))
        held = []
        page.route("**/api/revision-diff?*", lambda route: held.append(route))
        for tab in ("source", "pdf", "source"):
            page.click(f"#revision-{tab}-tab")
        until(page, lambda: held)
        held.pop(0).fallback()
        page.locator("#revision-file").select_option(label="intro.tex")
        for route in held:
            route.fallback()
        settle(page)
        self.assertEqual(page.locator("#revision-file option:checked").inner_text(), "intro.tex")
        self.assertEqual(page.locator("#revision-diff .rd-file").all_inner_texts(), ["intro.tex"])


class ReadAgain(LongManuscript):
    """A new build while the changes view is read: the history is read again under what is on screen, which stays."""

    def new_build(self, page) -> None:
        """A commit and the build of it arrive as the build poll takes them, up to the list that shows the commit."""
        self.rewrite("Paragraph 200 of", "Paragraph two hundred of")
        commit = self.commit("Come meanwhile")
        page.evaluate("async () => { await refreshDoc(); }")
        page.wait_for_selector(f'.rc-row[data-commit="{commit}"]', timeout=5000)
        nothing_follows(page, 500)

    def shown(self, page) -> list:
        """The commit, format, zoom and the scroll of the two panes on screen."""
        return page.evaluate(
            "[REVISION_VIEW.commit, REVISION_VIEW.format, $('#revision-zoom-value').textContent,"
            " $('#revision-source').scrollTop, $('#revision-pdf').scrollTop]"
        )

    def test_the_place_read_in_a_source_diff_stays(self):
        """A build that brings another commit leaves the commit read and the line read; its row joins the list."""
        page = self.changes(self.open(0, **DESKTOP))
        page.click(f'.rc-row[data-commit="{self.long}"]')
        page.click("#revision-source-tab")
        page.wait_for_selector("#revision-diff .rd-add")
        page.evaluate("$('#revision-source').scrollTop = 2500")
        before = self.shown(page)
        self.assertEqual([before[0], before[1], before[3]], [self.long, "source", 2500])
        self.new_build(page)
        self.assertEqual(self.shown(page), before)

    def test_the_zoom_of_a_comparison_pdf_stays(self):
        """The comparison PDF on screen keeps its zoom and its place: its two commits are the same."""
        page = self.changes(self.open(0, **DESKTOP))
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        page.click("#revision-zoom-in")
        page.click("#revision-zoom-in")
        page.evaluate("$('#revision-pdf').scrollTop = 100")
        before = self.shown(page)
        self.assertEqual(before[2:], ["144%", 0, 100])
        self.new_build(page)
        self.assertEqual(self.shown(page), before)

    def test_another_commit_chosen_in_a_pins_view_stays(self):
        """A view opened from a pin does not go back to the pin's commit once the reader has chosen another."""
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        page.evaluate("id => { showChange(id); }", self.pin)
        page.wait_for_selector("#revision-diff .rd-pin")
        page.click(f'.rc-row[data-commit="{self.long}"]')
        before = self.shown(page)
        self.assertEqual(before[0], self.long)
        self.new_build(page)
        self.assertEqual(self.shown(page)[0], self.long)

    def test_a_commit_chosen_on_a_later_page_of_the_list_stays(self):
        """[이전 커밋 더 보기] brought the commit read. A new build's list holds that page too, and the commit stays."""
        for n in range(30):
            self.rewrite("Paragraph %d of" % n, "Paragraph no. %d of" % n)
            self.commit("Step %d" % n)
        page = self.changes(self.open(0, **DESKTOP))
        page.click("#revision-more")
        page.click(f'.rc-row[data-commit="{self.long}"]')
        self.new_build(page)
        self.assertEqual(self.shown(page)[0], self.long)
        self.assertEqual(page.locator("#revision-commits .rc-row").count(), 34)
        self.assertFalse(page.locator("#revision-more").is_visible())

    def test_the_keyboard_stays_on_the_pins_buttons_while_the_page_reads_on(self):
        """[원고로] and [확인] keep the focus over the diff's arrival and over a pin another person adds; a [확인] taken
        away with the review leaves it on [원고로]."""
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        held = []
        page.route("**/api/revision-diff?*", lambda route: held.append(route))
        page.evaluate("id => { showChange(id); }", self.pin)
        until(page, lambda: held)
        focused = "document.activeElement.dataset.act || document.activeElement.tagName"
        page.focus(".rp-acts [data-act=rev-back]")
        page.unroute("**/api/revision-diff?*")
        for route in held:
            route.fallback()
        page.wait_for_selector("#revision-diff .rd-pin")
        self.assertEqual(page.evaluate(focused), "rev-back")
        for act in ("rev-back", "confirm"):
            page.focus(f".rp-acts [data-act={act}]")
            other = add_pin(
                {"file": str(self.main), "page": 1, "lo": 9, "hi": 9, "note": act, "frac": [0.2, 0.1, 0.6, 0.04]},
                LOCAL_ACTOR,
            ).record["id"]
            page.evaluate("loadPins()")
            page.wait_for_function("id => OPEN_ALL.some((pin) => pin.id === id)", arg=other)
            self.assertEqual(page.evaluate(focused), act)
        status, _, body = self.talk(jreq("POST", f"/api/pins/{self.pin}/reopen", {}))
        self.assertEqual(status, 200, body)
        page.evaluate("loadPins()")
        page.wait_for_function("id => OPEN_ALL.some((pin) => pin.id === id)", arg=self.pin)
        self.assertEqual(page.evaluate(focused), "rev-back")

    def test_a_history_that_cannot_be_read_again_leaves_the_diff_and_says_so(self):
        """The failure is the list's: the diff stays, and the status line says what failed."""
        page = self.changes(self.open(0, **DESKTOP))
        page.click("#revision-source-tab")
        page.wait_for_selector("#revision-diff .rd-add")
        page.route("**/api/revisions?*", lambda route: route.abort(), times=1)
        page.evaluate("refreshDoc()")
        page.wait_for_function("/^변경사항 읽기 실패/.test($('#sr-alert').textContent)", timeout=5000)
        self.assertIn("Paragraph forty", page.locator("#revision-diff").inner_text())
        self.assertFalse(page.locator("#revision-list").is_visible())

    def test_a_history_left_while_it_was_read_again_says_nothing(self):
        """Back in the manuscript before the new build's list came: that it did not come concerns nobody there, and the
        message's [다시 시도] had nothing to read."""
        page = self.changes(self.open(0, **DESKTOP))
        held = []
        page.route("**/api/revisions?*", lambda route: held.append(route), times=1)
        with page.expect_request("**/api/revisions?*"):
            page.evaluate("refreshDoc()")
        until(page, lambda: held)
        page.click("#view-manuscript")
        with page.expect_event("requestfailed"):
            held.pop().abort()
        settle(page)
        titles = "[...NOTICES.values()].map((notice) => notice.title).filter((title) => title.startsWith('변경사항'))"
        self.assertEqual(page.evaluate(titles), [])

    def test_escape_leaves_the_keyboard_where_it_goes_on(self):
        """Esc in the diff goes back to the manuscript. The focus the changes view had goes to the card's button that
        opened it, else to the document, whose keys then scroll - not to nowhere, from which Tab starts the page anew."""
        focused = "[document.activeElement.id, document.activeElement.dataset.act || '', document.activeElement.closest('[data-id]')?.dataset.id || '']"
        page = self.open(0, **DESKTOP)
        page.wait_for_function("id => REVIEW_ALL.some((pin) => pin.id === id)", arg=self.pin)
        page.click(f'#review-pins [data-id="{self.pin}"] [data-act="card-change"]')
        page.focus("#review-pins .card-changes [data-act=change]")
        page.keyboard.press("Enter")
        page.wait_for_selector("#revision-diff .rd-pin")
        page.focus("#revision-pin [data-act=rev-back]")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate(focused), ["", "change", str(self.pin)])
        page = self.changes(page)
        page.focus("#revision-source-tab")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate(focused)[0], "left")

    def test_a_commit_pressed_while_the_history_is_read_again_shows_over_the_new_list(self):
        """The press wins the pane, the answer the list, and no line is left that says it is being read."""
        page = self.changes(self.open(0, **DESKTOP))
        held = []
        page.route("**/api/revisions?*", lambda route: held.append(route), times=1)
        self.rewrite("Paragraph 200 of", "Paragraph two hundred of")
        newest = self.commit("Come meanwhile")
        with page.expect_request("**/api/revisions?*"):
            page.evaluate("refreshDoc()")
        page.click(f'.rc-row[data-commit="{self.long}"]')
        held[0].fallback()
        page.wait_for_selector(f'.rc-row[data-commit="{newest}"]', timeout=5000)
        self.assertEqual(self.shown(page)[0], self.long)
        self.assertFalse(page.locator("#revision-list").is_visible())

    def test_a_commit_pressed_after_a_messages_range_failed_leaves_no_failure_above_it(self):
        """An update message's [변경 보기] cannot read the history; a commit pressed in the list still there shows alone."""
        page = self.changes(self.open(0, **DESKTOP))
        page.route("**/api/revisions?*", lambda route: route.abort(), times=1)
        page.evaluate("base => openUpdateRange(DOC, base)", self.long)
        page.wait_for_function("/읽지 못했습니다/.test($('#revision-list').textContent)", timeout=5000)
        page.click(f'.rc-row[data-commit="{self.edit}"]')
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        self.assertFalse(page.locator("#revision-list").is_visible())


class MergedPicker(PickerBase):
    """The picker over a history with a merged side line dated before all of trunk: what is painted is what the
    server compares, never the rows' positions."""

    def setUp(self):
        """root, a side line S1..S3 dated in January, trunk B1..B6, the --no-ff merge M of the side line, then B7."""
        super().setUp()
        self.fake_builds()
        self.sha: dict[str, str] = {}
        self.dated("2026-09-01T08:00:00+09:00", "init", "-q", "-b", "main")
        self.step("root", "2026-09-01T08:00:00+09:00")
        self.dated("2026-09-01T08:00:00+09:00", "checkout", "-q", "-b", "side")
        for n in (1, 2, 3):
            self.step("S%d" % n, "2026-01-0%dT08:00:00+09:00" % n)
        self.dated("2026-09-01T08:00:00+09:00", "checkout", "-q", "main")
        for n in range(1, 7):
            self.step("B%d" % n, "2026-09-%02dT08:00:00+09:00" % (n + 1))
        self.dated("2026-09-20T08:00:00+09:00", "merge", "-q", "--no-ff", "-m", "M", "side")
        self.sha["M"] = self.dated("2026-09-20T08:00:00+09:00", "rev-parse", "HEAD")
        self.step("B7", "2026-09-21T08:00:00+09:00")
        self.commits = [self.sha["B7"]]

    def dated(self, when: str, *args: str) -> str:
        """Run Git at the fixed time when; its stdout, stripped."""
        env = dict(
            os.environ,
            GIT_AUTHOR_DATE=when,
            GIT_COMMITTER_DATE=when,
            GIT_AUTHOR_NAME="Alice Kim",
            GIT_COMMITTER_NAME="Alice Kim",
            GIT_AUTHOR_EMAIL="a@example.com",
            GIT_COMMITTER_EMAIL="a@example.com",
        )
        return subprocess.check_output(["git", *args], cwd=self.main.parent, text=True, env=env).strip()

    def step(self, name: str, when: str) -> None:
        """A commit named name at when, writing its own file (so branches merge cleanly); its SHA under name."""
        (self.main.parent / ("%s.tex" % name)).write_text("%s\n" % name, encoding="utf-8")
        self.dated(when, "add", "-A")
        self.dated(when, "commit", "-qm", name)
        self.sha[name] = self.dated(when, "rev-parse", "HEAD")

    def painted(self, page) -> set:
        """The commits the list paints as in the range."""
        return set(page.eval_on_selector_all("#revision-commits .rc-row.in", "rs=>rs.map(r=>r.dataset.commit)"))

    def compared(self, base: str, head: str) -> set:
        """What the server compares for base..head: the manuscript commits git lists in that span."""
        return set(self.dated("2026-09-21T08:00:00+09:00", "rev-list", "%s..%s" % (base, head), "--", ".").split())

    def test_a_side_row_paints_every_commit_its_range_compares(self):
        """The server decides which commits a comparison across a merge includes."""
        page = self.changes(self.open(0))
        self.segment(page, "from").click()
        page.locator("#revision-commits .rc-row[data-commit='%s']" % self.sha["S1"]).click()
        page.wait_for_function(
            "REVISION_VIEW.base===%s&&REVISION_VIEW.rangeIds" % json.dumps(self.sha["S1"]), timeout=15000
        )
        self.assertEqual(self.painted(page), self.compared(self.sha["S1"], self.sha["B7"]))

    def test_root_is_a_valid_comparison_base_and_can_still_open_alone(self):
        page = self.changes(self.open(0))
        root = page.locator('.rc-row[data-commit="%s"]' % self.sha["root"])
        self.segment(page, "from").click()
        root.click()
        page.wait_for_function("REVISION_VIEW.rangeIds")
        self.assertEqual(self.painted(page), self.compared(self.sha["root"], self.sha["B7"]))
        root.click()
        self.assertEqual(self.painted(page), {self.sha["root"]})

    def test_since_last_seen_counts_what_a_merge_brought(self):
        """Last seen at B6, then the side line was merged and B7 pushed: N is every commit the range compares (the
        merged line, the merge and B7), and those are the rows painted and marked new."""
        page = self.changes(self.open(0, init=self.seen_script(self.sha["B6"])))
        page.wait_for_function("REVISION_VIEW.seenState==='ok'&&REVISION_VIEW.rangeIds", timeout=15000)
        want = self.compared(self.sha["B6"], self.sha["B7"])
        self.assertIn(str(len(want)), self.segment(page, "last").inner_text())
        self.assertEqual(self.painted(page), want)
        new = page.eval_on_selector_all("#revision-commits .rc-row.new", "rs=>rs.map(r=>r.dataset.commit)")
        self.assertEqual(set(new), want)


class OldSidePin(PickerBase):
    """Re-review of #188: a side line dated before trunk and merged after it fills the first 12 rows; a pin closed on
    the older trunk commit B5 by hash must still open on B5, as the server resolves it."""

    def setUp(self):
        """root; side S1..S12 (January, own files); trunk B1..B12 (September, line n+2 of main.tex); a pin on B5's
        line closed by the agent with B5's hash; then the --no-ff merge of the side line."""
        super().setUp()
        self.fake_builds()
        self.sha: dict[str, str] = {}
        self.dated("2026-09-01T08:00:00+09:00", "init", "-q", "-b", "main")
        self.save("root", "2026-09-01T08:00:00+09:00")
        self.dated("2026-09-01T08:00:00+09:00", "checkout", "-q", "-b", "side")
        for n in range(1, 13):
            (self.main.parent / ("s%d.tex" % n)).write_text("Side %d.\n" % n, encoding="utf-8")
            self.save("S%d" % n, "2026-01-%02dT08:00:00+09:00" % n)
        self.dated("2026-09-01T08:00:00+09:00", "checkout", "-q", "main")
        for n in range(1, 13):
            lines = self.main.read_text(encoding="utf-8").splitlines(keepends=True)
            lines[n + 1] = "Trunk line %d.\n" % n
            self.main.write_text("".join(lines), encoding="utf-8")
            self.save("B%d" % n, "2026-09-%02dT08:00:00+09:00" % (n + 1))
        pin = add_pin({"file": str(self.main), "lo": 7, "hi": 7, "page": 1, "note": "five"}, dict(LOCAL_ACTOR))
        self.pin = pin.record["id"]
        close = {"ref": "fixed in %s" % self.sha["B5"][:8], "changes": [{"file": "main.tex", "lo": 7, "hi": 7}]}
        status, _, body = self.talk(jreq("POST", "/api/pins/%d/close" % self.pin, close))
        self.assertEqual(status, 200, body)
        self.dated("2026-09-20T08:00:00+09:00", "merge", "-q", "--no-ff", "-m", "merge side", "side")

    def dated(self, when: str, *args: str) -> str:
        """Run Git at the fixed time when; its stdout, stripped."""
        env = dict(
            os.environ,
            GIT_AUTHOR_DATE=when,
            GIT_COMMITTER_DATE=when,
            GIT_AUTHOR_NAME="Alice Kim",
            GIT_COMMITTER_NAME="Alice Kim",
            GIT_AUTHOR_EMAIL="a@example.com",
            GIT_COMMITTER_EMAIL="a@example.com",
        )
        return subprocess.check_output(["git", *args], cwd=self.main.parent, text=True, env=env).strip()

    def save(self, name: str, when: str) -> None:
        """Commit everything at when as name; its SHA under name."""
        self.dated(when, "add", "-A")
        self.dated(when, "commit", "-qm", name)
        self.sha[name] = self.dated(when, "rev-parse", "HEAD")

    def test_a_pin_closed_by_hash_opens_on_that_commit(self):
        """[변경 보기] of the pin opens B5 (via its hash), not the newest commit that touched the line."""
        page = self.open(0)
        page.evaluate("showChange(%d)" % self.pin)
        page.wait_for_function("REVISION_VIEW.target&&REVISION_VIEW.target.commit", timeout=15000)
        self.assertEqual(
            page.evaluate("[REVISION_VIEW.target.commit,REVISION_VIEW.target.via]"), [self.sha["B5"], "sha"]
        )
