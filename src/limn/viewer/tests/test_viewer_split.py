"""Side by side: a second document in a read-only pane beside the main one (docs/handbook/viewer.md §나란히 보기).

These tests drive the real viewer in Chromium with five documents - the LaTeX manuscript (ms), a figure document (fig),
a reviewer's view-only PDF (rv), a Markdown note (nt) and a Python file (tx) - and check what a person sees and does:
[나란히 보기] opens the pane on the next document and the main pane keeps its page; the pane shows a PDF document's
pages and a Markdown or text document drawn from its source; the two panes scroll apart; [⇄] trades the documents
with their spots; the address names both documents; the grip moves the share by key; a narrow area stands the panes one
under the other; a read, a switch or a menu still under way gives way to what the person did meanwhile.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_split.py
"""

import json
import os
import re
import time
from urllib.parse import parse_qs, urlparse

from limn.administration import serve_documents as startup_documents

import helpers_figure
from helpers import add_pin, blank_png, minimal_pdf, ps
from helpers_access import ALICE, actor
from helpers_browser import VIEWPORTS, BrowserBase, Finger, booted, settle, watch_idle
from helpers_trace import restyled, traced

BUILD = helpers_figure.BUILD1
DOCS = ["ms=본문:main.tex", "rv=리뷰어:reviewer.pdf", "nt=노트:note.md", "tx=코드:check.py"]
# A Markdown note long enough to scroll: a heading, 80 numbered paragraphs, a second heading.
NOTE = (
    "# 서론\n\n"
    + "\n\n".join("문단 %d. 한국어 원고의 %d번째 문단입니다." % (i, i) for i in range(1, 81))
    + "\n\n## 방법\n\n마지막 문단입니다. [그림 보기](figs/plot.png)\n"
)
CODE = "".join("value_%03d = %d\n" % (i, i) for i in range(1, 201))  # 200 lines of Python
STATE = "({open: SPLIT.open, doc: SPLIT.doc, orient: SPLIT.orient, main: DOC, hash: location.hash})"
DESKTOP = VIEWPORTS["desktop 1440x900"]
PHONE = VIEWPORTS["phone 390x844"]
NO_CLOSE_WATCHER = "delete window.CloseWatcher;"  # the back layer then pushes a history entry (layout/flow-back.ts)
HANGUL = re.compile("[\uac00-\ud7a3]")
# What the side pane's chrome says - the nav bar's button, [더보기]'s row, the grip and the head - but the documents'
# names (the chooser's options, user text) and the region's name (which ends in one).
ENGLISH_PARTS = """() => {
  const out = [], said = el => {
    for (const name of ['aria-label', 'data-tip', 'title']) if (el.getAttribute(name)) out.push(el.getAttribute(name));
  };
  for (const s of ['#split-open', '#m-split', '#split-grip', '#split-swap', '#split', '#split-head']) said(document.querySelector(s));
  for (const el of document.querySelectorAll('#split-head *:not(option)')) said(el);
  out.push(document.querySelector('#m-split').textContent);
  return out;
}"""
# The Markdown document on screen is drawn. settle() alone does not wait for the worker that parses it.
MARKDOWN_DRAWN = "MARKDOWN_VIEW.shown===DOC && !MARKDOWN_JOB && !!document.querySelector('#md')"
FIRST_VISIT_SEEN = {"coach": {"touch": 1, "mouse": 1, "sel": 1, "side": 1}, "outlineClosed": False}


def box(page, selector):
    """The bounding box of the first element selector matches, as {x, y, width, height}."""
    return page.evaluate(
        "s => { const r = document.querySelector(s).getBoundingClientRect();"
        " return {x: r.left, y: r.top, width: r.width, height: r.height}; }",
        selector,
    )


class SplitBase(BrowserBase):
    """BrowserBase serving the five documents, ms, fig and rv each with the two-page build BUILD on screen."""

    SPECS = DOCS

    def setUp(self):
        super().setUp()
        src = self.main.parent
        (src / "reviewer.pdf").write_bytes(minimal_pdf("reviewer"))
        (src / "note.md").write_text(NOTE, encoding="utf-8")
        (src / "check.py").write_text(CODE, encoding="utf-8")
        docs = startup_documents.make_docs(self.SPECS, src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ms, rv, nt, tx = docs
        fig = helpers_figure.figure_doc(src, ps.APP.C.paths)
        self.docs = {"ms": ms, "fig": fig, "rv": rv, "nt": nt, "tx": tx}
        ps.APP.set_docs([ms, fig, rv, nt, tx])
        self.addCleanup(ps.APP.set_docs, None)
        for D in (ms, fig, rv):
            helpers_figure.viewer_build(D, BUILD, helpers_figure.viewer_map() if D.has_element_map else None)
        self.note = src / "note.md"

    def view(self, address="#doc=ms", device=None, prefs=None, lang="ko", init=None):
        """The viewer in lang at address on device (the desktop by default), booted and settled, first-visit hints
        seen; init runs before the page's own scripts."""
        context = self.browser.new_context(**(device or DESKTOP))
        self.addCleanup(context.close)
        kept = dict(FIRST_VISIT_SEEN, **(prefs or {}))
        context.add_init_script(
            "try{if(!sessionStorage.getItem('__t')){sessionStorage.setItem('__t','1');"
            "localStorage.setItem('pinPrefs',%s);}}catch(e){}" % json.dumps(json.dumps(kept))
        )
        if init:
            context.add_init_script(init)
        watch_idle(context)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", self.route)
        page.goto("http://viewer.test/?lang=%s%s" % (lang, address))
        page.wait_for_function(booted(0), timeout=20000)
        settle(page)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page

    def state(self, page):
        return page.evaluate(STATE)

    def open_split(self, page, doc=None):
        """Press [나란히 보기] (or [더보기]'s row where the nav bar has no button) and wait until the pane shows its
        document; with doc, choose that one in the head."""
        if page.is_visible("#split-open"):
            page.click("#split-open")
        else:
            page.click("#btn-settings")
            page.click("#more-groups [data-group=view]")
            page.click("#m-split")
        self.wait_drawn(page)
        if doc:
            self.choose(page, doc)

    def choose(self, page, doc):
        page.select_option("#split-doc", doc)
        page.wait_for_function("SPLIT.doc===%s" % json.dumps(doc))
        self.wait_drawn(page)

    def wait_drawn(self, page):
        """Wait until the pane has drawn its document: its pages, or its source."""
        page.wait_for_function(
            "SPLIT.open && !!document.querySelector('#split-body .sp-pg img, #split-body .sp-md')", timeout=10000
        )
        settle(page)

    def center(self, page, selector):
        """Return the center of the visible tab or pane for pointer input."""
        target = page.locator(selector)
        self.assertTrue(target.is_visible(), selector)
        rect = target.bounding_box()
        return rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2

    def move_tab(self, page, tab, target):
        """Press a tab and move to the target without dropping it yet."""
        page.mouse.move(*self.center(page, tab))
        page.mouse.down()
        page.mouse.move(*self.center(page, target), steps=8)

    def side_scroll(self, page, top):
        page.evaluate("t => { const b = document.querySelector('#split-body'); b.scrollTop = t; }", top)
        settle(page)

    def main_scroll(self, page):
        return page.evaluate("document.querySelector('#left').scrollTop")

    def hold(self, page, path, doc, answer=None):
        """Requests for path naming document doc wait (or, with answer, get answer(route)) until release(held)."""
        held = {"routes": [], "on": True}

        def match(url):
            parts = urlparse(url)
            return parts.path == path and parse_qs(parts.query).get("doc") == [doc]

        def handle(route):
            if not held["on"]:
                self.route(route)
            elif answer:
                answer(route)
            else:
                held["routes"].append(route)

        page.route(match, handle)
        return held

    def wait_held(self, page, held):
        end = time.time() + 10
        while not held["routes"]:
            self.assertLess(time.time(), end, "no request came to be held")
            page.wait_for_timeout(20)

    def release(self, held):
        held["on"] = False
        for route in held["routes"]:
            self.route(route)
        held["routes"].clear()

    def touch_note(self, heading):
        """Give the note a new first heading and a later mtime, for the light poll to note."""
        self.note.write_text(NOTE.replace("# 서론", "# " + heading), encoding="utf-8")
        later = time.time() + 5
        os.utime(self.note, (later, later))


class DocumentViewMode(SplitBase):
    """A tab changes the document while keeping the viewer's mode."""

    def test_tabs_keep_changes_and_each_manuscripts_reading_position(self):
        page = self.view()
        page.evaluate("restoreAnchor({page: 2, frac: 0.25})")
        settle(page)
        page.click("#view-revisions")
        page.wait_for_selector("#revision-view")
        held = self.hold(page, "/api/meta", "rv")
        page.click("#doc-links [data-doc=rv]")
        self.wait_held(page, held)
        self.assertTrue(page.is_visible("#revision-view"))
        self.release(held)
        page.wait_for_function("DOC==='rv'")
        self.assertEqual(page.get_attribute("#view-revisions", "aria-pressed"), "true")
        page.wait_for_selector("#revision-list:has-text('Git')")
        self.assertFalse(page.is_visible("#revision-commits"))
        page.click("#doc-links [data-doc=ms]")
        page.wait_for_function("DOC==='ms'")
        self.assertTrue(page.is_visible("#revision-view"))
        page.click("#view-manuscript")
        settle(page)
        self.assertEqual(page.evaluate("topAnchor().page"), 2)
        page.click("#doc-links [data-doc=rv]")
        page.wait_for_function("DOC==='rv'")
        self.assertTrue(page.is_visible("#left"))

    def test_resizing_during_a_slow_history_read_cannot_reopen_the_previous_list(self):
        page = self.view()
        row = {"id": "a" * 40, "parents": [], "subject": "Manuscript only"}
        self.hold(
            page, "/api/revisions", "ms", lambda route: route.fulfill(json={"available": True, "revisions": [row]})
        )
        page.click("#view-revisions")
        page.wait_for_selector("#revision-commits .rc-row")
        held = self.hold(page, "/api/revisions", "rv")
        page.click("#doc-links [data-doc=rv]")
        self.wait_held(page, held)
        page.set_viewport_size({"width": 790, "height": 900})
        page.wait_for_selector("body.lay-mid")
        self.assertFalse(page.is_visible("#revision-commits"))
        self.assertFalse(page.is_visible("#revision-controls"))
        self.release(held)
        page.wait_for_selector("#revision-list:has-text('Git')")

    def test_a_failed_tab_switch_leaves_the_current_comparison_open(self):
        page = self.view()
        page.click("#view-revisions")
        held = self.hold(page, "/api/meta", "rv")
        page.click("#doc-links [data-doc=rv]")
        self.wait_held(page, held)
        for route in held["routes"]:
            route.abort()
        page.wait_for_function("SWITCH_TO===null")
        self.assertEqual(self.state(page)["main"], "ms")
        self.assertTrue(page.is_visible("#revision-view"))

    def test_a_tab_without_a_changes_mode_temporarily_shows_its_manuscript(self):
        page = self.view()
        # Give the reviewer's PDF the same view capabilities as a Typst build.
        meta = page.evaluate("async () => (await fetch('/api/meta?doc=rv')).json()")
        meta["kind"] = "typst"
        self.hold(page, "/api/meta", "rv", lambda route: route.fulfill(json=meta))
        page.click("#view-revisions")
        page.click("#doc-links [data-doc=rv]")
        page.wait_for_function("DOC==='rv'")
        self.assertTrue(page.is_visible("#left"))
        self.assertFalse(page.is_visible("#view-revisions"))
        page.click("#doc-links [data-doc=ms]")
        page.wait_for_function("DOC==='ms'")
        self.assertTrue(page.is_visible("#revision-view"))

    def test_phone_navigation_keeps_changes_until_the_user_selects_manuscript(self):
        page = self.view(device=PHONE)
        page.tap("#btn-pos")
        page.tap("#ns-view [data-mode=revisions]")
        page.wait_for_selector("#revision-view")
        page.tap("#btn-pos")
        page.tap("#ns-docs-list [data-doc=rv]")
        page.wait_for_function("DOC==='rv'")
        self.assertTrue(page.is_visible("#revision-view"))
        page.tap("#btn-pos")
        self.assertEqual(page.get_attribute("#ns-view [data-mode=revisions]", "aria-checked"), "true")
        page.tap("#ns-view [data-mode=manuscript]")
        page.wait_for_selector("#left")


class DocumentTabTargets(SplitBase):
    """A document tab can target either pane when both are visible."""

    def test_a_mouse_drop_changes_only_the_target_pane(self):
        """A side drop renders a source read-only, then a main drop can open the same document in both panes."""
        page = self.view()
        self.open_split(page)
        note_tab = "#doc-links [data-doc=nt]"
        self.move_tab(page, note_tab, "#split-body")
        self.assertTrue(page.get_by_text("옆 칸에 열기 · 노트", exact=True).is_visible())
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=fig")
        page.mouse.up()
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=nt")
        side_heading = page.locator("#split-body h1")
        self.assertEqual(side_heading.inner_text(), "서론")
        page.locator("#split-body p").first.click()
        settle(page)
        self.assertFalse(page.is_visible("#composer"))

        self.move_tab(page, note_tab, "#pdf-center")
        self.assertTrue(page.get_by_text("주 칸에 열기 · 노트", exact=True).is_visible())
        page.mouse.up()
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=nt&side=nt")
        self.assertEqual(page.inner_text("#md h1"), "서론")
        self.assertEqual(side_heading.inner_text(), "서론")

        page.click("#doc-links [data-doc=rv]")
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=rv&side=nt")

    def test_a_touch_drop_targets_the_lower_pane_when_stacked(self):
        """Dragging the active tab by touch can duplicate its document without moving the main pane."""
        page = self.view(device=VIEWPORTS["fold inner 673x841"])
        self.open_split(page)
        self.assertEqual(page.get_attribute("#split-grip", "aria-orientation"), "horizontal")
        finger = Finger(page.context.new_cdp_session(page))
        finger.down(*self.center(page, "#doc-links [data-doc=ms]")).glide(*self.center(page, "#split-body")).up()
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=ms")
        self.assertTrue(page.is_visible("#split-body .sp-pg img"))
        self.assertFalse(page.is_visible("#more"))

    def test_a_cancelled_touch_drag_clears_the_preview(self):
        """A browser touch cancellation dismisses the preview and leaves both documents alone."""
        page = self.view(device=VIEWPORTS["fold inner 673x841"])
        self.open_split(page)
        session = page.context.new_cdp_session(page)
        Finger(session).down(*self.center(page, "#doc-links [data-doc=ms]")).glide(*self.center(page, "#split-body"))
        preview = page.get_by_text("옆 칸에 열기 · 본문", exact=True)
        self.assertTrue(preview.is_visible())
        session.send("Input.dispatchTouchEvent", {"type": "touchCancel", "touchPoints": []})
        settle(page)
        self.assertFalse(preview.is_visible())
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=fig")

    def test_escape_and_dropping_outside_cancel_a_tab_drag(self):
        """Dismiss the preview without navigating, including when the released pointer returns to the tab row."""
        page = self.view()
        self.open_split(page)
        note_tab = "#doc-links [data-doc=nt]"
        preview = page.get_by_text("옆 칸에 열기 · 노트", exact=True)
        for cancel in ("escape", "outside"):
            with self.subTest(cancel=cancel):
                self.move_tab(page, note_tab, "#split-body")
                try:
                    self.assertTrue(preview.is_visible())
                    if cancel == "escape":
                        page.keyboard.press("Escape")
                    else:
                        page.mouse.move(*self.center(page, note_tab), steps=8)
                    self.assertFalse(preview.is_visible())
                finally:
                    page.mouse.up()
                settle(page)
                self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=fig")
        page.click(note_tab)
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=nt&side=fig")

    def test_entering_changes_cancels_an_in_progress_tab_drop(self):
        """Keyboard view changes dismiss a preview and prevent the previous drag from resuming."""
        page = self.view()
        self.open_split(page)
        self.move_tab(page, "#doc-links [data-doc=nt]", "#pdf-center")
        preview = page.get_by_text("주 칸에 열기 · 노트", exact=True)
        self.assertTrue(preview.is_visible())

        page.locator("#view-revisions").press("Enter")
        page.wait_for_selector("#revision-view")
        preview_in_changes = preview.is_visible()
        page.locator("#view-manuscript").press("Enter")
        page.wait_for_selector("#split")
        page.mouse.up()
        settle(page)
        self.assertEqual((urlparse(page.url).fragment, preview_in_changes), ("doc=ms&side=fig", False))

    def test_shift_targets_the_side_only_while_it_is_visible(self):
        """Shift+click opens the side when visible and remains a main switch in Changes and in single-pane view."""
        page = self.view()
        self.open_split(page)
        page.click("#doc-links [data-doc=rv]", modifiers=["Shift"])
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=rv")
        page.click("#view-revisions")
        page.wait_for_selector("#revision-view")
        self.assertFalse(page.is_visible("#split"))
        page.locator("#doc-links [data-doc=rv]").press("Shift+Enter")
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=rv&side=rv")
        self.assertTrue(page.is_visible("#revision-view"))
        page.click("#view-manuscript")
        page.click("#split-close")
        page.click("#doc-links [data-doc=ms]", modifiers=["Shift"])
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=ms")
        self.assertFalse(page.is_visible("#split"))


class DocumentTabPaneLabels(SplitBase):
    """The visible document tabs name the pane each document occupies."""

    def assert_pane_labels(self, page, expected):
        """Read the visible labels attached to individual document tabs."""
        labels = {}
        for tab in page.locator("#doc-links [data-doc]:visible").all():
            label = tab.locator(".tab-pane:visible")
            if label.count():
                labels[tab.get_attribute("data-doc")] = label.inner_text()
        self.assertEqual(labels, expected)

    def test_pane_labels_follow_switches_and_disappear_when_split_is_hidden(self):
        """Only displayed documents have labels, including a single label when both panes show one document."""
        page = self.view()
        self.assert_pane_labels(page, {})
        self.open_split(page)
        self.assert_pane_labels(page, {"ms": "왼쪽", "fig": "오른쪽"})

        page.click("#doc-links [data-doc=rv]")
        settle(page)
        self.assert_pane_labels(page, {"rv": "왼쪽", "fig": "오른쪽"})
        self.choose(page, "rv")
        self.assert_pane_labels(page, {"rv": "양쪽"})

        page.click("#view-revisions")
        page.wait_for_selector("#revision-view")
        self.assert_pane_labels(page, {})
        page.click("#view-manuscript")
        page.wait_for_selector("#split")
        self.assert_pane_labels(page, {"rv": "양쪽"})
        page.click("#split-close")
        self.assert_pane_labels(page, {})

    def test_english_pane_labels_follow_the_stacked_layout(self):
        """Opening the pin panel on a mid-width screen changes the pane words from left and right to top and bottom."""
        page = self.view(device={"viewport": {"width": 877, "height": 901}}, lang="en")
        self.open_split(page)
        self.assert_pane_labels(page, {"ms": "Left", "fig": "Right"})
        page.click("#nav-side")
        settle(page)
        self.assertEqual(page.get_attribute("#split-grip", "aria-orientation"), "horizontal")
        self.assert_pane_labels(page, {"ms": "Top", "fig": "Bottom"})
        self.choose(page, "ms")
        self.assert_pane_labels(page, {"ms": "Both"})

    def test_stacked_english_touch_labels_keep_all_tabs_visible(self):
        """At 673px the position labels fit below the names without folding tabs away or growing the bar."""
        page = self.view(device=VIEWPORTS["fold inner 673x841"], lang="en")
        tabs = page.locator("#doc-links [data-doc]:visible")
        self.assertEqual(tabs.count(), len(self.docs))
        bar_height = box(page, "#doc-nav")["height"]
        self.open_split(page)

        self.assertEqual(tabs.count(), len(self.docs))
        self.assertEqual(box(page, "#doc-nav")["height"], bar_height)
        self.assert_pane_labels(page, {"ms": "Top", "fig": "Bottom"})
        for doc in ("ms", "fig"):
            tab = f"#doc-links [data-doc={doc}]"
            name = box(page, f"{tab} .lbl")
            pane = box(page, f"{tab} .tab-pane")
            self.assertGreaterEqual(pane["y"], name["y"] + name["height"])


class OpenAndClose(SplitBase):
    """[나란히 보기] opens the pane beside the main one; [×] closes it; the main pane keeps its page through both."""

    def test_opens_the_next_document_beside_the_main_one(self):
        page = self.view()
        whole = box(page, "#pdf-center")
        self.assertTrue(page.is_visible("#split-open"))
        self.assertEqual(page.get_attribute("#split-open", "aria-pressed"), "false")
        self.open_split(page)
        self.assertEqual(
            self.state(page), {"open": True, "doc": "fig", "orient": "row", "main": "ms", "hash": "#doc=ms&side=fig"}
        )
        self.assertEqual(page.get_attribute("#split-open", "aria-pressed"), "true")
        self.assertEqual(page.locator("#split-body .sp-pg").count(), 2, "the figure's two pages")
        self.assertEqual(page.locator("#split .pg").count(), 0, "the side pages are not the main pane's .pg")
        self.assertEqual(page.locator("#doc .pg").count(), 2, "the main pane still shows its own pages")
        center, side = box(page, "#pdf-center"), box(page, "#split")
        self.assertLess(abs(center["width"] - side["width"]), 12, "half and half")
        self.assertGreaterEqual(side["x"], center["x"] + center["width"] - 1, "the pane stands right of the main one")
        page.click("#split-close")
        settle(page)
        self.assertEqual(self.state(page)["hash"], "#doc=ms")
        self.assertFalse(page.is_visible("#split"))
        self.assertFalse(page.is_visible("#split-grip"))
        self.assertEqual(round(box(page, "#pdf-center")["width"]), round(whole["width"]))
        self.assertEqual(page.evaluate("document.activeElement.id"), "split-open")

    def test_the_outline_gives_its_width_to_two_panes_too_narrow_to_read(self):
        """1440px with the outline open leaves each pane 460px: the outline folds while the split is open and comes back
        when it closes. That is on screen only - the saved choice does not change - and [목차 펼치기] opens it meanwhile."""
        page = self.view(device={"viewport": {"width": 1440, "height": 900}})
        folded = "document.body.classList.contains('outline-collapsed')"
        saved = "JSON.parse(localStorage.getItem('pinPrefs')).outlineClosed"
        self.assertFalse(page.evaluate(folded))
        before = page.evaluate(saved)
        self.open_split(page)
        self.assertTrue(page.evaluate(folded))
        self.assertGreater(box(page, "#split")["width"], 500)
        self.assertEqual(page.evaluate(saved), before)
        page.click("#split-close")
        settle(page)
        self.assertFalse(page.evaluate(folded))
        self.assertEqual(page.evaluate(saved), before)
        self.open_split(page)
        page.click("#nav-toc-toggle")
        settle(page)
        self.assertFalse(page.evaluate(folded))
        page.click("#split-close")
        settle(page)
        self.assertFalse(page.evaluate(folded))

    def test_a_wide_screen_keeps_the_outline_beside_two_panes(self):
        """2200px: a page reads in each half as it is, so the outline stays."""
        page = self.view(device={"viewport": {"width": 2200, "height": 1000}})
        self.open_split(page)
        self.assertFalse(page.evaluate("document.body.classList.contains('outline-collapsed')"))

    def test_the_main_pane_keeps_its_page(self):
        page = self.view()
        page.evaluate("restoreAnchor({page: 2, frac: 0.25})")
        settle(page)
        self.open_split(page)
        anchor = page.evaluate("topAnchor()")
        self.assertEqual(anchor["page"], 2)
        self.assertAlmostEqual(anchor["frac"], 0.25, delta=0.02)
        page.click("#split-close")
        settle(page)
        anchor = page.evaluate("topAnchor()")
        self.assertEqual(anchor["page"], 2)
        self.assertAlmostEqual(anchor["frac"], 0.25, delta=0.02)

    def test_it_opens_on_the_document_shown_last(self):
        page = self.view(prefs={"splitDoc": "nt"})
        self.open_split(page)
        self.assertEqual(self.state(page)["doc"], "nt")

    def test_the_english_screen_names_the_pane_in_english(self):
        page = self.view(lang="en")
        self.open_split(page, "rv")
        said = page.evaluate(ENGLISH_PARTS)
        self.assertEqual([text for text in said if HANGUL.search(text)], [], "Hangul left in the side pane's chrome")
        self.assertEqual(page.get_attribute("#split-body", "aria-label"), "Side pane: 리뷰어")


class OpenAndCloseFirefox(OpenAndClose):
    """The same in Playwright's bundled Firefox."""

    BROWSER_ENGINE = "firefox"


class OneDocument(BrowserBase):
    """An instance with one document offers no side by side."""

    def test_one_document_offers_nothing(self):
        page = self.open(0, viewport={"width": 1440, "height": 900})
        self.assertFalse(page.is_visible("#split-open"))
        page.click("#btn-more")
        self.assertFalse(page.is_visible("#m-split"))


class SidePages(SplitBase):
    """A PDF document in the pane: its pages, its page indicator, its zoom, and a scroll of its own."""

    def test_pages_indicator_zoom_and_scroll(self):
        page = self.view()
        self.open_split(page, "rv")
        self.assertEqual(page.inner_text("#split-page"), "1 / 2")
        self.assertTrue(page.is_visible("#split-zoom-in"))
        width = box(page, "#split-body .sp-pg")["width"]
        page.click("#split-zoom-in")
        settle(page)
        self.assertGreater(box(page, "#split-body .sp-pg")["width"], width + 10)
        page.click("#split-zoom-out")
        settle(page)
        self.assertAlmostEqual(box(page, "#split-body .sp-pg")["width"], width, delta=2)
        main = self.main_scroll(page)
        self.side_scroll(page, 100000)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")
        self.assertEqual(self.main_scroll(page), main, "the side pane scrolled alone")

    def test_a_page_on_its_side_takes_the_upright_pages_width(self):
        """The pane sizes a manuscript's pages as the main pane does: a page on its side is as wide as the upright ones
        beside it, which fill the pane; they were drawn at three quarters of its width."""
        folder = self.docs["rv"].dir / BUILD
        (folder / "page-2.png").write_bytes(blank_png(1650, 1275))
        page = self.view()
        self.open_split(page, "rv")
        widths = page.evaluate(
            "[...document.querySelectorAll('#split-body .sp-pg')].map(p=>Math.round(p.getBoundingClientRect().width))"
        )
        self.assertEqual(page.evaluate("SPLIT.meta.pages.map(p=>p.pt_w)"), [612, 792])
        self.assertEqual(widths[0], widths[1])
        self.assertEqual(widths[0], page.evaluate("sideRoom()"))

    def widest_page(self, page):
        """The pane's widest page and the pane's room for it (CSS px)."""
        return page.evaluate(
            "[Math.max(...[...document.querySelectorAll('#split-body .sp-pg')].map(p => p.offsetWidth)), sideRoom()]"
        )

    def test_a_document_opens_fitted_to_the_panes_width(self):
        """The widest page of a figure document - which the main pane opens at its print size - and of a manuscript on a
        wide screen fills the pane."""
        for device, doc in ((DESKTOP, "fig"), (dict(viewport={"width": 2560, "height": 1300}), "rv"), (PHONE, "fig")):
            with self.subTest(device=device["viewport"], doc=doc):
                page = self.view(device=device)
                self.open_split(page, doc)
                widest, room = self.widest_page(page)
                self.assertAlmostEqual(widest, room, delta=1)

    def test_a_chosen_zoom_stays_with_the_pane(self):
        """The width the pages were zoomed to holds for the next document chosen, whose paper is smaller, and after the
        pane was closed; zoomed back to the fitted width, the pages follow the pane's width again."""
        page = self.view()
        self.open_split(page, "rv")
        fitted = self.widest_page(page)[0]
        page.click("#split-zoom-in")
        settle(page)
        chosen = self.widest_page(page)[0]
        self.assertGreater(chosen, fitted + 10)
        self.choose(page, "fig")
        self.assertAlmostEqual(self.widest_page(page)[0], chosen, delta=1)
        page.click("#split-close")
        self.open_split(page)
        self.assertAlmostEqual(self.widest_page(page)[0], chosen, delta=1)
        page.click("#split-zoom-out")
        page.focus("#split-grip")
        page.keyboard.press("End")
        settle(page)
        widest, room = self.widest_page(page)
        self.assertGreater(room, fitted + 10)
        self.assertAlmostEqual(widest, room, delta=1)

    def test_the_main_pane_scrolls_alone(self):
        page = self.view()
        self.open_split(page, "rv")
        self.side_scroll(page, 200)
        side = page.evaluate("document.querySelector('#split-body').scrollTop")
        page.evaluate("restoreAnchor({page: 2, frac: 0})")
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#split-body').scrollTop"), side)

    def test_a_new_build_is_drawn_at_the_same_page(self):
        page = self.view()
        self.open_split(page, "rv")
        self.side_scroll(page, 100000)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")
        helpers_figure.viewer_build(self.docs["rv"], helpers_figure.BUILD2)
        page.evaluate("pollLightOnce()")
        page.wait_for_function(
            "[...document.querySelectorAll('#split-body .sp-pg img')].every(i => i.src.includes(%s))"
            % json.dumps(helpers_figure.BUILD2),
            timeout=10000,
        )
        settle(page)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")

    def test_a_narrow_pane_drops_its_zoom_first(self):
        """With the outline opened again beside the two panes."""
        page = self.view()
        self.open_split(page, "rv")
        page.click("#nav-toc-toggle")
        settle(page)
        page.focus("#split-grip")
        page.keyboard.press("Home")
        settle(page)
        self.assertFalse(page.is_visible("#split-zoom-in"), "a 25% pane has no room for [−][+]")
        self.assertTrue(page.is_visible("#split-doc"))
        self.assertTrue(page.is_visible("#split-swap"))
        page.keyboard.press("End")
        settle(page)
        self.assertTrue(page.is_visible("#split-zoom-in"))


class SidePagesFirefox(SidePages):
    """The same in Playwright's bundled Firefox."""

    BROWSER_ENGINE = "firefox"


class SideSource(SplitBase):
    """A Markdown or text document in the pane, drawn from its source, again when its source changes."""

    def test_markdown_is_drawn_without_ids(self):
        """Side Markdown content has no document IDs that could collide with the main pane."""
        page = self.view()
        self.open_split(page, "nt")
        self.assertEqual(page.inner_text("#split-body h1"), "서론")
        self.assertEqual(page.locator("#split-body [id]").count(), 0)
        self.assertFalse(page.is_visible("#split-search-open"))
        self.assertFalse(page.is_visible("#split-zoom-in"))
        self.assertFalse(page.is_visible("#split-page"))
        self.assertEqual(self.state(page)["main"], "ms")
        self.assertEqual(page.locator("#md").count(), 0, "the main pane draws no Markdown column")

    def test_text_is_drawn_as_its_lines(self):
        page = self.view()
        self.open_split(page, "tx")
        lines = page.locator("#split-body [data-line]")
        self.assertEqual(lines.count(), 200)
        self.assertIn("value_001 = 1", lines.first.inner_text())

    def test_a_document_shown_as_lines_is_drawn_once_the_parser_loads(self):
        """The parser's module does not load, and the pane shows the source's lines. While it still fails, a light poll
        leaves those lines as they are; once it loads, the next one draws the document, its source unchanged."""
        page = self.view()
        parser = "**/vendor/markdown-it/**"
        page.route(parser, lambda route: route.fulfill(status=404, body=b"no"))
        self.open_split(page, "nt")
        self.assertIn("파서를 불러오지 못해", page.inner_text("#split-body .md-limit"))
        page.evaluate("window.__lines=document.querySelector('#split-body .sp-md')")
        with page.expect_request(parser, timeout=15000):
            page.evaluate("pollLightOnce()")
        page.wait_for_function("!SIDE_PARSER.job", timeout=15000)
        settle(page)
        self.assertTrue(page.evaluate("document.querySelector('#split-body .sp-md')===window.__lines"))
        page.unroute(parser)
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body h1')?.textContent==='서론'", timeout=15000)

    def test_a_changed_source_is_drawn_again(self):
        page = self.view()
        self.open_split(page, "nt")
        self.note.write_text(NOTE.replace("# 서론", "# 고친 서론"), encoding="utf-8")
        later = time.time() + 5
        os.utime(self.note, (later, later))
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body h1')?.textContent === '고친 서론'", timeout=10000)

    def test_text_added_above_leaves_the_same_text_at_the_top(self):
        """Lines are added above the pane's reading place, once with the note in the pane and once with another document
        there instead: the paragraph at the top is still the one that was there, though its line has another number."""
        top = """(() => {
          const body = document.querySelector('#split-body'), y = body.getBoundingClientRect().top + 1;
          return [...body.querySelectorAll('[data-line]')].find(e => e.getBoundingClientRect().bottom > y).textContent;
        })()"""
        page = self.view()
        self.open_split(page, "nt")
        self.side_scroll(page, 900)
        read = page.evaluate(top)
        self.assertEqual(NOTE.count(read), 1, read)
        for count, away in ((1, False), (2, True)):
            with self.subTest(away=away):
                if away:
                    self.choose(page, "rv")
                self.note.write_text("새 글\n\n" * 15 * count + NOTE, encoding="utf-8")
                later = time.time() + 5 * count
                os.utime(self.note, (later, later))
                page.evaluate("pollLightOnce()")
                if away:
                    self.choose(page, "nt")
                page.wait_for_function(
                    "n => document.querySelector('#split-body').textContent.split('새 글').length === n + 1",
                    arg=15 * count,
                )
                settle(page)
                self.assertEqual(page.evaluate(top), read)

    def test_the_side_keeps_its_spots_apart_from_the_main_pane(self):
        page = self.view()
        main = page.evaluate("sessionStorage.getItem('pinDocView')")
        self.open_split(page, "nt")
        self.side_scroll(page, 600)
        self.assertEqual(page.evaluate("sessionStorage.getItem('pinDocView')"), main)
        kept = dict(json.loads(page.evaluate("sessionStorage.getItem('splitDocView')")))
        self.assertGreater(kept["nt"]["line"], 1)

    def test_a_link_to_a_picture_is_the_side_documents(self):
        page = self.view()
        self.open_split(page, "nt")
        href = page.get_attribute("#split-body a.md-asset", "href")
        self.assertIn("doc=nt", href, "the side pane's picture link names its own document, not the main one")

    def test_each_document_keeps_its_spot(self):
        page = self.view()
        self.open_split(page, "nt")
        self.side_scroll(page, 600)
        before = page.evaluate("document.querySelector('#split-body').scrollTop")
        self.choose(page, "rv")
        self.choose(page, "nt")
        after = page.evaluate("document.querySelector('#split-body').scrollTop")
        self.assertAlmostEqual(after, before, delta=30)


class Swap(SplitBase):
    """[⇄] trades the two documents, each at the spot the other pane had; a switch that fails leaves both, a document
    chosen while the switch is under way stays."""

    def test_swap_is_centered_on_the_grip_and_preserves_the_split(self):
        """The swap target straddles the divider in either orientation and leaves its position alone."""
        for device, axis in ((DESKTOP, "x"), (PHONE, "y")):
            with self.subTest(axis=axis):
                page = self.view(device=device, prefs={"splitShare": 0.4})
                self.open_split(page, "nt")
                grip, swap = box(page, "#split-grip"), box(page, "#split-swap")
                icon = page.locator("#split-open svg" if axis == "x" else "#btn-split svg")
                self.assertTrue(icon.is_visible())
                self.assertTrue(
                    page.locator("#split-swap").evaluate(
                        "e=>{const s=getComputedStyle(e);return s.borderLeftWidth==='1px'"
                        " && s.borderLeftColor!=='rgba(0, 0, 0, 0)'}"
                    )
                )
                self.assertEqual(
                    icon.evaluate("e=>getComputedStyle(e).transform"),
                    "none" if axis == "x" else "matrix(0, 1, -1, 0, 0, 0)",
                )
                for coord, size in (("x", "width"), ("y", "height")):
                    offset = abs(swap[coord] + swap[size] / 2 - grip[coord] - grip[size] / 2)
                    self.assertLessEqual(offset, 0.5)
                # The separator remains draggable on both sides, without decoration flanking the button.
                self.assertEqual(
                    page.locator("#split-grip").evaluate("e=>getComputedStyle(e,'::before').content"), "none"
                )
                for delta in (-36, 36):
                    x = grip["x"] + grip["width"] / 2 + (delta if axis == "y" else 0)
                    y = grip["y"] + grip["height"] / 2 + (delta if axis == "x" else 0)
                    self.assertEqual(
                        page.evaluate("([x,y]) => document.elementFromPoint(x,y).id", [x, y]), "split-grip"
                    )
                if device == PHONE:
                    self.assertLessEqual(swap["y"] + swap["height"], box(page, "#split-head")["y"])
                    page.tap("#split-swap")
                else:
                    page.click("#split-swap")
                page.wait_for_function("DOC==='nt' && SPLIT.doc==='ms'")
                settle(page)
                self.assertEqual(page.get_attribute("#split-grip", "aria-valuenow"), "40")

    def test_dragging_from_the_center_resizes_without_swapping(self):
        """A drag from the button resizes the panes, and the next tap or click still swaps them."""
        for device, coord, dx, dy in ((DESKTOP, "x", 60, 0), (PHONE, "y", 0, 60)):
            with self.subTest(axis=coord):
                page = self.view(device=device)
                self.open_split(page, "nt")
                swap = box(page, "#split-swap")
                x, y = swap["x"] + swap["width"] / 2, swap["y"] + swap["height"] / 2
                if device == PHONE:
                    Finger(page.context.new_cdp_session(page)).down(x, y).glide(x + dx, y + dy).up()
                else:
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + dx, y + dy, steps=5)
                    page.mouse.up()
                settle(page)
                self.assertAlmostEqual(box(page, "#split-swap")[coord], swap[coord] + 60, delta=1)
                self.assertEqual(self.state(page)["main"], "ms")
                if device == PHONE:
                    page.tap("#split-swap")
                else:
                    page.click("#split-swap")
                page.wait_for_function("DOC==='nt' && SPLIT.doc==='ms'")

    def test_drag_highlights_the_swap_control_and_dismisses_its_tooltip(self):
        """Feedback stays on the divider while it moves, with no tooltip left at the point of the press."""
        page = self.view()
        self.open_split(page, "rv")
        grip = page.locator("#split-grip")
        color = "e => getComputedStyle(e).backgroundColor"
        idle = grip.evaluate(color)
        swap = page.locator("#split-swap")
        swap_color = swap.evaluate(color)
        before = box(page, "#split-grip")
        # A press near the left edge of the extended hit area keeps its offset as the grip moves.
        x, y = before["x"] - 6, before["y"] + before["height"] / 2 - 36
        page.mouse.move(x, y)
        page.wait_for_selector("#tip:visible")
        self.assertEqual(grip.evaluate(color), idle)
        page.mouse.down()
        self.assertFalse(page.is_visible("#tip"))
        self.assertEqual(grip.evaluate(color), idle)
        page.wait_for_function(
            "idle => getComputedStyle(document.querySelector('#split-swap')).backgroundColor !== idle", arg=swap_color
        )
        page.mouse.move(x + 60, y)
        page.mouse.up()
        settle(page)
        self.assertAlmostEqual(box(page, "#split-grip")["x"], before["x"] + 60, delta=1)
        self.assertEqual(self.state(page)["main"], "ms")

    def test_the_panes_trade_documents_and_spots(self):
        page = self.view()
        page.evaluate("restoreAnchor({page: 2, frac: 0.25})")
        settle(page)
        self.open_split(page, "rv")
        self.side_scroll(page, 100000)
        page.click("#split-swap")
        page.wait_for_function("DOC==='rv' && SPLIT.doc==='ms' && !!document.querySelector('#split-body .sp-pg')")
        settle(page)
        self.assertEqual(self.state(page)["hash"], "#doc=rv&side=ms")
        self.assertEqual(page.evaluate("topAnchor()")["page"], 2, "the main pane at the side's page")
        self.assertEqual(page.inner_text("#split-page"), "2 / 2", "the side pane at the main pane's page")

    def test_a_side_document_still_being_read_goes_over_at_its_kept_spot(self):
        """[⇄] while the pane reads a document this tab showed there before: the main pane shows it at the page the pane
        would have opened it at, not at the first."""
        page = self.view()
        self.open_split(page, "rv")
        self.side_scroll(page, 100000)
        self.choose(page, "nt")
        held = self.hold(page, "/api/meta", "rv")
        page.select_option("#split-doc", "rv")
        self.wait_held(page, held)
        page.click("#split-swap")
        self.release(held)
        page.wait_for_function("DOC==='rv' && SPLIT.doc==='ms'", timeout=10000)
        settle(page)
        self.assertEqual(page.evaluate("topAnchor()")["page"], 2)

    def test_a_document_chosen_during_the_swap_stays(self):
        page = self.view()
        self.open_split(page, "rv")
        held = self.hold(page, "/api/meta", "rv")
        page.click("#split-swap")
        self.wait_held(page, held)
        # no settle while a read is held: settle waits for every fetch, and the held one ends unanswered after 8 s
        page.select_option("#split-doc", "nt")
        page.wait_for_function("SPLIT.doc==='nt' && !!document.querySelector('#split-body .sp-md')", timeout=10000)
        self.release(held)
        page.wait_for_function("DOC==='rv'", timeout=10000)
        settle(page)
        self.assertEqual(self.state(page)["doc"], "nt", "the late swap put the main pane's document over the choice")
        self.assertEqual(self.state(page)["hash"], "#doc=rv&side=nt")

    def test_a_swap_whose_switch_fails_leaves_both_panes(self):
        page = self.view()
        self.open_split(page, "rv")
        self.side_scroll(page, 100000)
        rv_view = "JSON.stringify(new Map(JSON.parse(sessionStorage.getItem('pinDocView') || '[]')).get('rv') ?? null)"
        kept = page.evaluate(rv_view)
        held = self.hold(page, "/api/meta", "rv")
        page.click("#split-swap")
        self.wait_held(page, held)
        for route in held["routes"]:
            route.abort()
        held["routes"].clear()
        page.wait_for_function("SWITCH_TO===null")
        settle(page)
        self.assertEqual((self.state(page)["main"], self.state(page)["doc"]), ("ms", "rv"))
        self.assertEqual(page.evaluate(rv_view), kept, "the side's spot left as the main pane's view of it")

    def test_a_second_press_during_a_swap_does_nothing(self):
        page = self.view()
        self.open_split(page, "rv")
        self.side_scroll(page, 100000)
        rv_view = "JSON.stringify(new Map(JSON.parse(sessionStorage.getItem('pinDocView') || '[]')).get('rv') ?? null)"
        kept = page.evaluate(rv_view)
        held = self.hold(page, "/api/meta", "rv")
        page.click("#split-swap")
        self.wait_held(page, held)
        page.click("#split-swap")
        end = time.time() + 1.5
        while time.time() < end:  # abort the switch's read, and a second one should a second swap have asked
            for route in held["routes"]:
                route.abort()
            held["routes"].clear()
            page.wait_for_timeout(50)
        page.wait_for_function("SWITCH_TO===null")
        settle(page)
        self.assertEqual((self.state(page)["main"], self.state(page)["doc"]), ("ms", "rv"))
        self.assertEqual(page.evaluate(rv_view), kept, "a lent view stayed as the side document's own")

    def test_a_swap_after_moving_on_from_a_slow_one_goes_through(self):
        """The first swap's read is still out when another document is opened in the main pane and another in the side
        one: that swap is over, and [⇄] trades the two documents now on screen instead of doing nothing until the read
        ends. The late answer changes nothing."""
        page = self.view()
        self.open_split(page, "rv")
        held = self.hold(page, "/api/meta", "rv")
        page.click("#split-swap")
        self.wait_held(page, held)
        page.keyboard.press("Alt+2")
        page.wait_for_function("DOC==='fig'")
        page.select_option("#split-doc", "nt")
        page.wait_for_function("SPLIT.doc==='nt' && !!document.querySelector('#split-body .sp-md')")
        page.click("#split-swap")
        page.wait_for_function("DOC==='nt' && SPLIT.doc==='fig'", timeout=5000)
        self.release(held)
        settle(page)
        self.assertEqual((self.state(page)["main"], self.state(page)["doc"]), ("nt", "fig"))

    def test_a_view_kept_while_the_swap_finishes_stays(self):
        page = self.view()
        page.click("#doc-links [data-doc='rv']")  # rv's meta is kept: the swap's switch shows rv at once
        page.wait_for_function("DOC==='rv'")
        page.click("#doc-links [data-doc='ms']")
        page.wait_for_function("DOC==='ms'")
        settle(page)
        self.open_split(page, "rv")
        held = self.hold(page, "/api/meta", "rv")  # the switch's second read, of rv's latest meta
        page.click("#split-swap")
        self.wait_held(page, held)
        page.wait_for_function("DOC==='rv'")
        page.evaluate("restoreAnchor({page: 2, frac: 0.5})")
        page.click("#doc-links [data-doc='ms']")  # leaving rv keeps its view at page 2
        page.wait_for_function("DOC==='ms'")
        self.release(held)
        settle(page)
        kept = page.evaluate("new Map(JSON.parse(sessionStorage.getItem('pinDocView') || '[]')).get('rv')")
        self.assertEqual(kept["page"], 2, "the swap put back rv's older view over the one kept since")

    def test_a_swap_back_does_not_wait_for_the_latest_meta(self):
        """A document the main pane has shown is drawn from its kept meta, and its latest meta is read behind it. The
        side pane takes the document left as the main one is drawn, not when that read ends."""
        page = self.view()
        self.open_split(page, "rv")
        page.click("#split-swap")
        page.wait_for_function("DOC==='rv' && SPLIT.doc==='ms'")
        self.wait_drawn(page)
        held = self.hold(page, "/api/meta", "ms")
        page.click("#split-swap")
        self.wait_held(page, held)
        self.assertEqual((self.state(page)["main"], self.state(page)["doc"]), ("ms", "rv"))
        self.release(held)

    def fail_swap(self, page, doc):
        """Press [⇄] with side document doc and cut its meta read off; later reads are answered."""
        held = self.hold(page, "/api/meta", doc)
        page.click("#split-swap")
        self.wait_held(page, held)
        held["on"] = False
        for route in held["routes"]:
            route.abort()
        held["routes"].clear()
        page.wait_for_function("SWITCH_TO===null")
        settle(page)

    def test_trying_a_failed_swap_again_swaps_the_panes(self):
        """[다시 시도] of a swap whose switch did not reach the server is the swap again, not a switch of one pane: the
        documents trade, and their spots as they are by then."""
        page = self.view()
        self.open_split(page, "rv")
        self.fail_swap(page, "rv")
        self.side_scroll(page, 100000)
        page.click("button:has-text('다시 시도')")
        page.wait_for_function("DOC==='rv'")
        self.wait_drawn(page)
        self.assertEqual((self.state(page)["main"], self.state(page)["doc"]), ("rv", "ms"))
        self.assertEqual(page.evaluate("topAnchor().page"), 2, "the main pane at the side's page")

    def test_trying_a_failed_swap_again_keeps_a_document_chosen_since(self):
        """The pane shows another document by then: [다시 시도] opens the one it names and the choice stays."""
        page = self.view()
        self.open_split(page, "rv")
        self.fail_swap(page, "rv")
        self.choose(page, "nt")
        page.click("button:has-text('다시 시도')")
        page.wait_for_function("DOC==='rv'")
        settle(page)
        self.assertEqual(self.state(page)["doc"], "nt")

    def test_the_traded_spot_outlives_a_failed_first_read(self):
        """The side pane's first read of the document the main pane left fails; read again, it stands at the spot the
        main pane had."""
        page = self.view()
        page.evaluate("restoreAnchor({page: 2, frac: 0.25})")
        settle(page)
        self.open_split(page, "nt")
        held = self.hold(page, "/api/meta", "ms", answer=lambda route: route.abort())
        page.click("#split-swap")
        page.wait_for_function("document.querySelector('#split-body').textContent.includes('읽지 못했습니다')")
        held["on"] = False
        page.evaluate("pollLightOnce()")
        self.wait_drawn(page)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")

    def test_the_changes_view_hides_the_split_and_returns_both_documents(self):
        """Changes use the full document area. Returning restores both panes and the manuscript's reading spot."""
        page = self.view()
        page.evaluate("restoreAnchor({page: 2, frac: 0.25})")
        settle(page)
        self.open_split(page, "rv")
        page.click("#view-revisions")
        page.wait_for_function("document.body.classList.contains('revision-open')")
        for selector in ("#split", "#split-grip", "#split-swap"):
            self.assertFalse(page.is_visible(selector), selector)
        page.click("#view-manuscript")
        self.wait_drawn(page)
        self.assertEqual(self.state(page)["hash"], "#doc=ms&side=rv")
        self.assertTrue(page.is_visible("#split-grip"))
        page.click("#split-swap")
        page.wait_for_function("DOC==='rv' && SPLIT.doc==='ms' && !!document.querySelector('#split-body .sp-pg')")
        settle(page)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2", "the side pane at the page the manuscript kept")

    def test_one_document_in_both_panes_trades_spots(self):
        page = self.view()
        self.open_split(page, "ms")
        page.evaluate("restoreAnchor({page: 2, frac: 0.25})")
        settle(page)
        page.click("#split-swap")
        settle(page)
        self.assertEqual(page.evaluate("topAnchor()")["page"], 1)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")


class Redraw(SplitBase):
    """The light poll draws the side document again once it changed: at the spot the pane has as the drawing goes in,
    and after a read that was refused or failed."""

    def test_a_scroll_during_the_read_is_kept(self):
        page = self.view()
        self.open_split(page, "nt")
        self.side_scroll(page, 300)
        held = self.hold(page, "/api/source", "nt")
        self.touch_note("고친 서론")
        page.evaluate("pollLightOnce()")
        self.wait_held(page, held)
        top = page.evaluate(  # no settle while the read is held (see above)
            "() => new Promise(done => { const b = document.querySelector('#split-body'); b.scrollTop = 1500;"
            " requestAnimationFrame(() => requestAnimationFrame(() => done(b.scrollTop))); })"
        )
        self.release(held)
        page.wait_for_function("document.querySelector('#split-body h1')?.textContent === '고친 서론'", timeout=10000)
        settle(page)
        self.assertAlmostEqual(page.evaluate("document.querySelector('#split-body').scrollTop"), top, delta=40)

    def test_a_refused_source_is_read_again_once_it_changes(self):
        page = self.view()
        refusal = lambda route: route.fulfill(  # noqa: E731 - one answer
            status=413, content_type="application/json", body=json.dumps({"error": "too large"})
        )
        held = self.hold(page, "/api/source", "nt", answer=refusal)
        self.open_split(page)
        page.select_option("#split-doc", "nt")
        page.wait_for_function("document.querySelector('#split-body').textContent.includes('너무 커서')")
        held["on"] = False
        self.touch_note("고친 서론")
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body h1')?.textContent === '고친 서론'", timeout=10000)

    def test_a_failed_redraw_comes_back_at_the_spot(self):
        page = self.view()
        self.open_split(page, "nt")
        self.side_scroll(page, 1200)
        top = page.evaluate("document.querySelector('#split-body').scrollTop")
        held = self.hold(page, "/api/source", "nt", answer=lambda route: route.abort())
        self.touch_note("고친 서론")
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body').textContent.includes('읽지 못했습니다')")
        held["on"] = False
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body h1')?.textContent === '고친 서론'", timeout=10000)
        settle(page)
        self.assertAlmostEqual(page.evaluate("document.querySelector('#split-body').scrollTop"), top, delta=40)

    def test_a_failed_page_read_comes_back_at_the_page(self):
        page = self.view()
        self.open_split(page, "rv")
        self.side_scroll(page, 100000)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")
        held = self.hold(page, "/api/meta", "rv", answer=lambda route: route.abort())
        helpers_figure.viewer_build(self.docs["rv"], helpers_figure.BUILD2)
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body').textContent.includes('읽지 못했습니다')")
        held["on"] = False
        page.evaluate("pollLightOnce()")
        page.wait_for_function(
            "(() => { const imgs = [...document.querySelectorAll('#split-body .sp-pg img')];"
            " return imgs.length > 0 && imgs.every(i => i.src.includes(%s)); })()" % json.dumps(helpers_figure.BUILD2),
            timeout=10000,
        )
        settle(page)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2", "the notice in between sent the pane to page 1")

    def show_changes(self, page):
        """Open the changes view over the two panes."""
        page.click("#view-revisions")
        page.wait_for_function("document.body.classList.contains('revision-open')")

    def test_pages_redrawn_behind_the_changes_view_come_back_as_they_stood(self):
        """The changes view covers the pane, which has no width then. A build drawn meanwhile stands at the pane's scale
        and page once the manuscript is back."""
        page = self.view()
        self.open_split(page, "rv")
        page.click("#split-zoom-in")
        self.side_scroll(page, 100000)
        width = box(page, "#split-body .sp-pg")["width"]
        self.show_changes(page)
        helpers_figure.viewer_build(self.docs["rv"], helpers_figure.BUILD2)
        page.evaluate("pollLightOnce()")
        page.wait_for_function(
            "[...document.querySelectorAll('#split-body .sp-pg img')].every(i => i.src.includes(%s))"
            % json.dumps(helpers_figure.BUILD2)
        )
        page.click("#view-manuscript")
        settle(page)
        self.assertAlmostEqual(box(page, "#split-body .sp-pg")["width"], width, delta=1)
        self.assertEqual(page.inner_text("#split-page"), "2 / 2")

    def test_a_document_first_read_behind_the_changes_view_is_fitted_when_it_shows(self):
        """The changes view opens while the pane still reads its first document: its pages fit the pane once they show."""
        page = self.view()
        self.open_split(page, "rv")
        width = box(page, "#split-body .sp-pg")["width"]
        self.choose(page, "nt")
        held = self.hold(page, "/api/meta", "rv")
        page.select_option("#split-doc", "rv")
        self.wait_held(page, held)
        self.show_changes(page)
        self.release(held)
        page.wait_for_selector("#split-body .sp-pg", state="attached")
        page.click("#view-manuscript")
        settle(page)
        self.assertAlmostEqual(box(page, "#split-body .sp-pg")["width"], width, delta=1)

    def test_a_source_redrawn_behind_the_changes_view_keeps_its_line(self):
        """The line read before the changes view stays the pane's spot, for a reload from there too."""
        page = self.view()
        self.open_split(page, "nt")
        self.side_scroll(page, 1200)
        line = page.evaluate("readLineSpot().line")
        self.assertGreater(line, 1)
        self.show_changes(page)
        self.touch_note("고친 서론")
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-body h1')?.textContent === '고친 서론'")
        page.reload()
        self.wait_drawn(page)
        self.assertEqual(page.evaluate("readLineSpot().line"), line)

    def test_a_page_picture_that_did_not_come_is_asked_again(self):
        """The connection was gone while the pane showed its pages: the next light poll that answers asks again for the
        pictures that never came, though the build is the one shown."""
        page = self.view()
        lost = {"on": True}

        def pictures(route):
            if lost["on"]:
                route.abort()
            else:
                self.route(route)

        page.route(lambda url: "/pages/" in url and "doc=rv" in url, pictures)
        self.open_split(page, "rv")
        drawn = "[...document.querySelectorAll('#split-body .sp-pg img')].every(i => i.complete && i.naturalWidth > 0)"
        self.assertFalse(page.evaluate(drawn))
        lost["on"] = False
        page.evaluate("pollLightOnce()")
        page.wait_for_function(drawn, timeout=5000)

    def test_a_rebuild_under_the_side_search_keeps_the_focus_in_the_pane(self):
        """A new build ends the side search. The focus that was in its field stays in the pane, whose keys scroll it."""
        page = self.view()
        self.open_split(page, "rv")
        page.click("#split-search-open")
        self.assertEqual(page.evaluate("document.activeElement.id"), "split-search-q")
        helpers_figure.viewer_build(self.docs["rv"], helpers_figure.BUILD2)
        page.evaluate("pollLightOnce()")
        page.wait_for_function("document.querySelector('#split-search').hidden")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "split-body")

    def test_a_failed_read_is_tried_again(self):
        page = self.view()
        held = self.hold(page, "/api/source", "nt", answer=lambda route: route.abort())
        self.open_split(page)
        page.select_option("#split-doc", "nt")
        page.wait_for_function("document.querySelector('#split-body').textContent.includes('읽지 못했습니다')")
        held["on"] = False
        page.evaluate("pollLightOnce()")
        page.wait_for_function("!!document.querySelector('#split-body .sp-md')", timeout=10000)


class Address(SplitBase):
    """The address names both documents (#doc=<main>&side=<side>)."""

    def test_the_address_opens_both(self):
        page = self.view("#doc=ms&side=nt")
        self.wait_drawn(page)
        self.assertEqual(self.state(page)["doc"], "nt")

    def test_an_unknown_side_document_is_dropped(self):
        page = self.view("#doc=ms&side=zz")
        self.assertFalse(self.state(page)["open"])
        self.assertEqual(self.state(page)["hash"], "#doc=ms")

    def test_switching_the_main_document_keeps_the_side(self):
        page = self.view()
        self.open_split(page, "nt")
        page.click("#doc-links [data-doc='rv']")
        page.wait_for_function("DOC==='rv'")
        settle(page)
        self.assertEqual(
            self.state(page), {"open": True, "doc": "nt", "orient": "row", "main": "rv", "hash": "#doc=rv&side=nt"}
        )

    def test_an_address_naming_both_documents_shows_both(self):
        page = self.view()
        self.open_split(page, "nt")
        page.click("#doc-links [data-doc='rv']")
        page.wait_for_function("DOC==='rv'")
        page.click("#doc-links [data-doc='ms']")
        page.wait_for_function("DOC==='ms'")
        settle(page)
        page.evaluate("location.hash = '#doc=rv&side=tx'")  # rv's meta is kept: the switch writes the address at once
        page.wait_for_function("DOC==='rv' && SPLIT.doc==='tx'", timeout=10000)
        self.wait_drawn(page)
        self.assertEqual(self.state(page)["hash"], "#doc=rv&side=tx")

    def test_a_step_back_to_an_entry_without_the_side_names_it_again(self):
        """The entry under a followed link was written before the pane opened. Back on it, with its document on screen
        already, the address names the pane's document too, so a reload or a copied link opens both."""
        self.note.write_text("[코드](check.py)\n\n" + NOTE, encoding="utf-8")
        page = self.view("#doc=nt")
        page.click("#left [data-act=md-doc]")
        page.wait_for_function("DOC==='tx'")
        self.open_split(page, "rv")
        page.click("#doc-links [data-doc='nt']")
        page.wait_for_function("DOC==='nt'")
        settle(page)
        page.go_back()
        page.wait_for_function("location.hash==='#doc=nt&side=rv'", timeout=5000)
        self.assertEqual(self.state(page)["doc"], "rv")

    def test_an_unknown_side_typed_in_the_address_gives_way_to_the_one_shown(self):
        page = self.view()
        self.open_split(page, "nt")
        page.evaluate("location.hash = '#doc=ms&side=zz'")
        page.wait_for_function("location.hash==='#doc=ms&side=nt'", timeout=5000)

    def test_an_address_naming_no_document_names_the_ones_on_screen(self):
        """An address typed with only a side document, or with a main one the instance does not have, would open something
        else when copied or loaded again."""
        page = self.view()
        self.open_split(page, "nt")
        for typed in ("#side=nt", "#doc=zz", "#doc=zz&side=rv"):
            with self.subTest(typed=typed):
                page.evaluate("typed => { location.hash = typed; }", typed)
                page.wait_for_function(
                    "location.hash.startsWith('#doc=ms&side=') && location.hash.endsWith(SPLIT.doc)", timeout=5000
                )

    def test_a_menu_closing_by_history_keeps_the_side(self):
        page = self.view(device=PHONE, init=NO_CLOSE_WATCHER)
        page.click("#btn-settings")
        page.click("#more-groups [data-group=view]")
        page.wait_for_function("BACK && BACK.kind==='history'")
        page.click("#m-split")
        self.wait_drawn(page)
        page.wait_for_function("!BACK")
        settle(page)
        self.assertEqual(self.state(page)["hash"], "#doc=ms&side=" + self.state(page)["doc"])


class SlowPinsAtBoot(SplitBase):
    """The first document is on screen, and answers keys and the address, before its pins are in."""

    def reload_with_held_pins(self, page):
        """Reload the page and hold its pin list back: the held requests, for release()."""
        held = {"routes": [], "on": True}

        def pins(route):
            if held["on"]:
                held["routes"].append(route)
            else:
                self.route(route)

        page.route(lambda url: urlparse(url).path == "/api/pins", pins)
        page.reload()
        self.wait_held(page, held)
        return held

    def test_a_document_opened_while_the_pins_load_keeps_its_own_place(self):
        """The first document's kept spot is the first document's: once the pins are in, it does not scroll the one the
        person opened meanwhile, and the document left keeps it for the way back."""
        page = self.view()
        page.evaluate("restoreAnchor({page: 2, frac: 0.4}); saveView()")
        held = self.reload_with_held_pins(page)
        page.keyboard.press("Alt+3")
        page.wait_for_function("DOC==='rv' && !!document.querySelector('#doc .pg')")
        self.release(held)
        page.wait_for_function("BOOTED")
        settle(page)
        self.assertEqual(page.evaluate("topAnchor().page"), 1)
        page.keyboard.press("Alt+1")
        page.wait_for_function("DOC==='ms'")
        settle(page)
        self.assertEqual(page.evaluate("topAnchor().page"), 2)

    def test_a_markdown_document_comes_back_at_its_line_when_the_pins_are_late(self):
        """The source is read and drawn before the pins answer: the reload still stands at the line it left."""
        page = self.view("#doc=nt")
        page.wait_for_function(MARKDOWN_DRAWN)
        page.evaluate("document.querySelector('#left').scrollTop = 1500")
        settle(page)
        page.evaluate("saveView()")
        line = page.evaluate("readingAnchor().line")
        held = self.reload_with_held_pins(page)
        page.wait_for_function("MARKDOWN_VIEW.shown==='nt'")
        self.release(held)
        page.wait_for_function("BOOTED")
        settle(page)
        self.assertEqual(page.evaluate("readingAnchor()?.line"), line)


class Keyboard(SplitBase):
    """The grip moves the pane's share by key and is kept on the device."""

    def test_the_grip_moves_the_share(self):
        page = self.view()
        self.open_split(page)
        page.focus("#split-grip")
        for key, now in (("ArrowLeft", "55"), ("End", "75"), ("ArrowRight", "70"), ("Home", "25")):
            page.keyboard.press(key)
            settle(page)
            self.assertEqual(page.get_attribute("#split-grip", "aria-valuenow"), now, key)
        center, side = box(page, "#pdf-center"), box(page, "#split")
        self.assertAlmostEqual(side["width"] / (center["width"] + side["width"]), 0.25, delta=0.02)
        page.dblclick("#split-grip", position={"x": 3, "y": box(page, "#split-grip")["height"] / 2 + 36})
        settle(page)
        self.assertEqual(page.get_attribute("#split-grip", "aria-valuenow"), "50")

    def test_the_share_is_kept_on_the_device(self):
        page = self.view(prefs={"splitShare": 0.3})
        self.open_split(page)
        self.assertEqual(page.get_attribute("#split-grip", "aria-valuenow"), "30")


class Bands(SplitBase):
    """The panes stand side by side on a wide area and one under the other on a narrow one."""

    def test_closed_launch_buttons_predict_the_orientation_after_resizing(self):
        page = self.view(device=PHONE, prefs={"midClosed": True})
        for width, stacked in ((449, True), (1024, False), (673, True), (877, False)):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 901})
                orientation = "horizontal" if stacked else "vertical"
                page.wait_for_function(
                    "expected => document.querySelector('#split-grip').getAttribute('aria-orientation') === expected",
                    arg=orientation,
                    timeout=3500,
                )
                self.assertFalse(page.is_visible("#split"))
                selector = "#btn-split svg" if width == 449 else "#split-open svg"
                if not page.is_visible(selector):
                    page.click("#btn-settings")
                    page.click("#more-groups [data-group=view]")
                    selector = "#m-split svg"
                self.assertTrue(page.is_visible(selector))
                expected = "matrix(0, 1, -1, 0, 0, 0)" if stacked else "none"
                self.assertEqual(page.locator(selector).evaluate("i => getComputedStyle(i).transform"), expected)
                if page.is_visible("#more"):
                    page.keyboard.press("Escape")

    def test_telling_the_launch_button_its_direction_restyles_no_card(self):
        """With several documents, so that [나란히 보기] is offered: the bar's place in the document drawn again, a status badge
        shown and a button added to the bar, as the steps of a scroll and the light poll do, make the browser work out the
        styles of what changed. The rule that turns the button's icon asked body with :has(), and at each of these every
        button and number of all the cards and page marks was worked out again."""
        for i in range(40):
            add_pin(
                {"file": str(self.docs["ms"].main), "lo": 3 + i % 20, "hi": 3 + i % 20, "page": 1, "note": "n%d" % i},
                actor(ALICE),
            )
        page = self.view()
        page.evaluate("clearInterval(LIGHT_TIMER)")  # no poll's redraw is counted
        page.evaluate("setSide(true)")
        settle(page)
        self.assertTrue(page.is_visible("#split-open"))
        buttons = page.evaluate("document.querySelectorAll('#pins .pin.card button').length")
        self.assertGreater(buttons, 40)
        _, events = traced(
            page,
            """async () => {const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const badge = document.querySelector('#meta-sync'), was = badge.hidden, button = document.createElement('button');
              drawPos(); await frame(); badge.hidden = !was; await frame(); badge.hidden = was; await frame();
              button.hidden = true; document.querySelector('#doc-links').append(button); await frame(); button.remove(); await frame();}""",
            None,
        )
        counts = restyled(events)
        self.assertTrue(counts, "no style work in the trace")
        self.assertLess(max(counts), buttons // 2, "elements restyled at each change: %s" % counts)

    def test_overlay_is_counted_before_both_panes_are_visible(self):
        page = self.view(device={"viewport": {"width": 877, "height": 901}})
        self.assertEqual(page.get_attribute("#split-grip", "aria-orientation"), "vertical")
        page.click("#nav-side")
        settle(page)
        self.assertEqual(page.get_attribute("#split-grip", "aria-orientation"), "horizontal")
        self.open_split(page)
        self.assertEqual(self.state(page)["orient"], "stack")

    def test_a_phone_stands_the_panes_one_under_the_other(self):
        page = self.view(device=VIEWPORTS["phone 390x844"])
        self.open_split(page, "nt")
        self.assertEqual(self.state(page)["orient"], "stack")
        center, side = box(page, "#pdf-center"), box(page, "#split")
        self.assertGreaterEqual(side["y"], center["y"] + center["height"] - 1)
        self.assertGreater(side["height"], 200)
        self.assertGreater(center["height"], 200)

    def test_the_stacked_panes_keep_to_their_rows(self):
        page = self.view(device=PHONE)
        self.open_split(page, "nt")
        center, left, grip = box(page, "#pdf-center"), box(page, "#left"), box(page, "#split-grip")
        side, body = box(page, "#split"), box(page, "#split-body")
        self.assertLessEqual(left["y"] + left["height"], grip["y"] + 1, "the main pane ran under the grip")
        self.assertLessEqual(left["y"] + left["height"], center["y"] + center["height"] + 1)
        self.assertLessEqual(body["y"] + body["height"], side["y"] + side["height"] + 1)
        x, y = side["x"] + side["width"] / 2, body["y"] + body["height"] / 2
        self.assertTrue(
            page.evaluate("([x, y]) => !!document.elementFromPoint(x, y).closest('#split')", [x, y]),
            "a press on the side pane went to the main one",
        )
        # A finger's 44px on the grip, centred on the bar across the whole width (.hit, responsive.css).
        for fx, dy in ((0.25, -18), (0.75, 18)):
            at = [grip["x"] + grip["width"] * fx, grip["y"] + grip["height"] / 2 + dy]
            self.assertEqual(page.evaluate("([x, y]) => document.elementFromPoint(x, y).id", at), "split-grip", at)
        # The room at each pane's end stays: the last line or page scrolls up past the pane's middle.
        for scroller, item in (("#split-body", "[data-line]"), ("#left", ".pg")):
            with self.subTest(scroller=scroller):
                page.evaluate("s => { const e = document.querySelector(s); e.scrollTop = e.scrollHeight; }", scroller)
                settle(page)
                end = page.evaluate(
                    "([s, i]) => { const e = document.querySelector(s), all = e.querySelectorAll(i);"
                    " const last = all[all.length - 1].getBoundingClientRect();"
                    " return (last.bottom - e.getBoundingClientRect().top) / e.clientHeight; }",
                    [scroller, item],
                )
                self.assertLess(end, 0.5)

    def test_opening_pins_keeps_both_documents_and_their_controls_reachable(self):
        page = self.view(device={"viewport": {"width": 877, "height": 901}, "device_scale_factor": 2})
        self.open_split(page, "rv")
        self.assertEqual(self.state(page)["orient"], "row")
        page.click("#nav-side")
        page.wait_for_function("document.body.classList.contains('split-stack')")
        settle(page)
        for selector in ("#left", "#split", "#split-swap", "#split-close"):
            rect = box(page, selector)
            self.assertLessEqual(rect["x"] + rect["width"], box(page, "#grip")["x"] + 1, selector)
        page.click("#view-revisions")
        page.wait_for_selector("#revision-view")
        self.assertFalse(page.is_visible("#split"))
        self.assertAlmostEqual(box(page, "#revision-inner")["width"], box(page, "#grip")["x"], delta=1)
        page.click("#view-manuscript")
        page.wait_for_selector("#split-swap")
        self.assertEqual(self.state(page)["doc"], "rv")
        self.assertTrue(page.is_visible("#right"))
        self.assertEqual(page.get_attribute("#nav-side", "aria-expanded"), "true")
        page.click("#nav-side")
        page.wait_for_function("document.body.classList.contains('split-row')")

    def test_a_wide_tablet_stands_them_side_by_side(self):
        page = self.view(device=VIEWPORTS["tablet 1024x768"], prefs={"midClosed": True})
        self.open_split(page)
        self.assertEqual(self.state(page)["orient"], "row")

    def test_the_pin_panel_narrows_the_area_under_the_bound(self):
        page = self.view(device=VIEWPORTS["tablet 1024x768"])
        self.open_split(page)
        self.assertEqual(self.state(page)["orient"], "stack", "1024 less the pin panel leaves the area under 720px")
        # The panel grip's 44px touch area used to take the close button in the stacked header.
        page.tap("#split-close", timeout=3000)
        self.assertFalse(page.is_visible("#split"))
        self.assertEqual(page.get_attribute("#nav-side", "aria-expanded"), "true")

    def test_a_narrow_foldable_stands_them_one_under_the_other(self):
        page = self.view(device=VIEWPORTS["fold inner 673x841"])
        self.open_split(page)
        self.assertEqual(self.state(page)["orient"], "stack")


class BarRoom(SplitBase):
    """A long list of documents must leave room for the split button and both panel handles."""

    SPECS = [
        "ms=본문 원고 한국어판 최종:main.tex",
        "rv=심사위원 의견에 대한 답변서:reviewer.pdf",
        "nt=작업 노트와 결정 기록:note.md",
        "tx=그림 생성 스크립트:check.py",
    ]

    def test_the_split_button_stays_when_tabs_fold(self):
        page = self.view()
        for width in (1440, 1300, 1200, 1100, 1000, 900, 800, 720):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 900})
                settle(page)
                self.assertTrue(page.is_visible("#split-open"))
                self.assertTrue(page.locator("#doc-nav").evaluate("e=>e.scrollWidth<=e.clientWidth"))
                page.click("#btn-more")
                self.assertTrue(page.is_visible("#m-split"))
                page.keyboard.press("Escape")
                settle(page)
        self.assertTrue(page.is_visible("#doc-more"))

    def test_fold_opens_split_and_reopens_both_panels_at_the_edges(self):
        for name in ("fold inner 673x841", "tablet 768x1024", "fold inner 841x673", "desktop 1440x900"):
            device = VIEWPORTS[name]
            with self.subTest(device=name):
                page = self.view(device=device, prefs={"outlineClosed": True, "sideClosed": True})
                wide = page.locator("body.lay-wide").count()
                tap = page.click if wide else page.tap
                if page.locator("body.side-open").count():
                    tap("#nav-side")
                    settle(page)
                if not wide:
                    self.assertTrue(page.is_visible("#doc-more"))
                    self.assertTrue(page.is_visible("#split-open"))
                    tap("#split-open")
                    page.wait_for_selector("#split")
                    tap("#split-close")
                    settle(page)
                left, right = "#outline-reopen", "#grip svg" if wide else "#pin-reopen"
                self.assertTrue(page.is_visible(left))
                self.assertTrue(page.is_visible(right))
                self.assertLessEqual(box(page, left)["x"], 4)
                r = box(page, right)
                self.assertAlmostEqual(r["x"] + r["width"], device["viewport"]["width"], delta=4)
                self.assertAlmostEqual(
                    box(page, left + " svg")["y"], r["y"] if wide else box(page, right + " svg")["y"], delta=1
                )
                if not wide:
                    for handle in (left, right):
                        target = box(page, handle)
                        self.assertEqual((target["width"], target["height"]), (44, 44))
                tap(left)
                self.assertTrue(page.is_visible("#outline"))
                self.assertFalse(page.is_visible(left))
                tap(".outline-close")
                self.assertTrue(page.is_visible(left))
                tap(right)
                page.wait_for_selector("body.side-open")
                self.assertEqual(page.get_attribute("#nav-side", "aria-expanded"), "true")
                if not wide:
                    self.assertFalse(page.is_visible(right))
                page.close()


class OverflowDocumentTabs(SplitBase):
    """Side selection is available from the overflow document list by drag or keyboard."""

    SPECS = BarRoom.SPECS

    def overflow_view(self):
        """Open the split at a width where the code document is in the overflow list."""
        page = self.view(device={"viewport": {"width": 720, "height": 900}})
        self.open_split(page)
        self.assertFalse(page.is_visible("#doc-links [data-doc=tx]"))
        page.click("#doc-more")
        return page

    def test_dropping_an_overflow_row_closes_the_menu_and_updates_the_target(self):
        """An overflow row drops into the side without activating its ordinary main-pane action."""
        page = self.overflow_view()
        self.move_tab(page, "#doc-pop-list [data-doc=tx]", "#split-body")
        page.mouse.up()
        settle(page)
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=tx")
        self.assertFalse(page.is_visible("#doc-pop"))

    def test_shift_enter_chooses_the_side_and_closes_the_overflow(self):
        """Shift+Enter on a hidden tab's row differs from ordinary Enter only in the pane it updates."""
        page = self.overflow_view()
        page.locator("#doc-pop-list [data-doc=tx]").press("Shift+Enter")
        settle(page)
        self.assertFalse(page.is_visible("#doc-pop"))
        self.assertEqual(urlparse(page.url).fragment, "doc=ms&side=tx")
        self.assertIn("value_001 = 1", page.locator("#split-body [data-line]").first.inner_text())

        page.click("#doc-more")
        page.locator("#doc-pop-list [data-doc=tx]").press("Enter")
        settle(page)
        self.assertFalse(page.is_visible("#doc-pop"))
        self.assertEqual(urlparse(page.url).fragment, "doc=tx&side=tx")


# What the head's chooser needs for its document's whole name and the width it has: the width the engine itself gives a
# chooser holding only that name, in the same font and padding (its arrow's room is the engine's own: a phone's
# Chromium keeps more than the padding for it), against the chooser's width in the head.
CHOOSER_ROOM = """() => {
  const c = document.querySelector('#split-doc'), s = getComputedStyle(c), probe = document.createElement('select');
  for (const k of ['fontFamily', 'fontSize', 'fontStyle', 'fontWeight', 'fontStretch', 'letterSpacing',
    'textTransform', 'paddingLeft', 'paddingRight', 'borderLeftStyle', 'borderLeftWidth', 'borderRightStyle',
    'borderRightWidth', 'appearance']) probe.style[k] = s[k];
  probe.style.cssText += ';position:absolute;visibility:hidden;width:auto;min-width:0;max-width:none';
  probe.add(new Option(c.options[c.selectedIndex].text));
  c.parentElement.append(probe);
  const need = probe.getBoundingClientRect().width;
  probe.remove();
  return {need, room: c.getBoundingClientRect().width,
          zoom: !!document.querySelector('#split-zoom-in').getClientRects().length};
}"""


class HeadRoom(SplitBase):
    """The head's chooser shows its document's whole name before [−][+] keep their place: a phone's head clipped a
    name in the middle of a letter."""

    SPECS = ["ms=본문(한글):main.tex", "rv=본문(영어):reviewer.pdf", "nt=노트:note.md", "tx=코드:check.py"]

    def test_the_name_shows_whole_before_the_zoom(self):
        for name in ("fold outer 344x882", "phone 390x844", "phone 320x720"):
            with self.subTest(device=name):
                page = self.view(device=VIEWPORTS[name])
                self.open_split(page, "rv")
                settle(page)
                fit = page.evaluate(CHOOSER_ROOM)
                self.assertLessEqual(fit["need"], fit["room"] + 0.5, fit)

    def test_a_wide_pane_keeps_the_zoom(self):
        page = self.view()
        self.open_split(page, "rv")
        settle(page)
        fit = page.evaluate(CHOOSER_ROOM)
        self.assertTrue(fit["zoom"], fit)
        self.assertLessEqual(fit["need"], fit["room"] + 0.5, fit)
