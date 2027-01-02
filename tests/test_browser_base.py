"""Pin that the browser tests' run (helpers_browser.BrowserBase) is on the paths startup would register: under a temporary
folder reached through a link - macOS's /var -> /private/var - the run gets the resolved paths, as limn.server resolves
--manuscript, so the pins the tests write name the files the documents were registered with (#431). Linux runners keep
their temporary folder off any link, so only this test sees the macOS premise there. And that settle() says what a page
that never settles was still doing."""

import json
import tempfile
import unittest
from pathlib import Path

from helpers import ps
from helpers_browser import BrowserBase, booted, settle, watch_idle


class BrowserBaseRunPaths(unittest.TestCase):
    """BrowserBase's setUp, run without a browser, under a temporary folder reached through a link."""

    def test_the_run_is_on_resolved_paths_under_a_linked_temporary_folder(self):
        """With the run's temporary folder made under a link to another folder (BrowserBase.TMP_IN), the manuscript
        folder, its main file and the state folder the run serves are resolved paths below the link's target, and the
        test's own main file is the run's. With them on the link, a pin written on that main file owned none of its
        commit's lines, and the changes view offered no [커밋 전체 비교] for its comparison (test_viewer_contrast, on
        macOS)."""
        outer = tempfile.TemporaryDirectory()
        self.addCleanup(outer.cleanup)
        real, link = Path(outer.name, "real").resolve(), Path(outer.name, "link")
        real.mkdir()
        link.symlink_to(real, target_is_directory=True)
        base = BrowserBase()
        base.TMP_IN = str(link)
        base.setUp()
        self.addCleanup(base.tearDown)  # before outer's cleanup: cleanups run last added first
        C = ps.APP.C
        self.assertTrue(C.src.is_relative_to(real), C.src)
        self.assertEqual((C.src, C.main, C.state), (C.src.resolve(), C.main.resolve(), C.state.resolve()))
        self.assertEqual(base.main, C.main)


class SettleSaysWhatIsLeft(BrowserBase):
    """settle() on a page that does not come to rest within its time."""

    def test_the_failure_names_the_work_that_was_left(self):
        """A fetch that gets no answer keeps the page from settling: the failure names one fetch and nothing else, and
        says how many frames were checked. A bare timeout read the same for this and for a runner that had stopped."""
        page = self.open(0)
        page.evaluate("clearInterval(LIGHT_TIMER)")  # no poll's fetch is counted with the one held here
        settle(page)
        held = []
        page.route("**/never-answered", lambda route: held.append(route))
        page.evaluate("() => { void fetch('/never-answered').catch(() => {}); }")
        with self.assertRaisesRegex(AssertionError, "not settled after 600 ms: ") as caught:
            settle(page, timeout=600)
        said = json.loads(str(caught.exception).split(" ms: ", 1)[1])
        self.assertGreaterEqual(said["frames"], 1)  # how many a busy machine draws is not this test's to say
        self.assertEqual(
            said["left"],
            {"timers": 0, "asked_frames": 0, "fetches": 1, "fonts": False, "pdfjs": False, "moving": []},
        )
        held[0].abort()
        settle(page)

    def test_an_answer_whose_body_is_still_read_is_work_that_is_left(self):
        """The answer has come, but the page's own read of its body is not over, so what the page does with it is still to
        come. The watch reads a copy of the body, which can be over first: on a busy machine two frames then went by before
        the page had asked for what the answer called for. Held here in each of the ways a body is read."""
        for kind, way, reads in (
            ("Response", "json", "answer => answer.json()"),
            ("ReadableStreamDefaultReader", "read", "answer => answer.body.getReader().read()"),
            ("Blob", "text", "() => new Blob(['1']).text()"),
        ):
            with self.subTest(kind=kind):
                context = self.browser.new_context()
                self.addCleanup(context.close)
                context.add_init_script(
                    "(() => {const read = %s.prototype.%s; %s.prototype.%s = function (...a) {return window.hold"
                    " ? new Promise(ok => {window.letRead = ok;}).then(() => read.apply(this, a)) : read.apply(this, a);};})()"
                    % (kind, way, kind, way)
                )
                watch_idle(context)
                page = context.new_page()
                page.route("**/*", self.route)
                page.goto("http://viewer.test/?lang=ko")
                page.wait_for_function(booted(0), timeout=20000)
                page.evaluate("clearInterval(LIGHT_TIMER)")
                settle(page)
                page.evaluate(
                    "() => {window.hold = true; void fetch('/api/version').then(%s).then(() => {window.wasRead = true;});}"
                    % reads
                )
                with self.assertRaisesRegex(AssertionError, '"fetches":1'):
                    settle(page, timeout=600)
                page.evaluate("() => {window.hold = false; letRead();}")
                settle(page)
                self.assertTrue(page.evaluate("window.wasRead === true"))
