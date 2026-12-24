"""Comparison PDF zoom against real Git history, cached PDFs and PDF.js."""

import json
import subprocess

from helpers import extract_js_fn, ps, run_node
from helpers_browser import BrowserBase, settle, until


def comparison_pdf():
    """Build twenty valid PDF pages with alternating portrait and landscape boxes."""
    pages = 20
    kids = " ".join("%d 0 R" % (3 + i) for i in range(pages))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, pages)).encode(),
    ]
    for number in range(pages):
        width, height = (612, 792) if number % 2 == 0 else (792, 612)
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R >>" % (width, height, pages + 3)
            ).encode()
        )
    objects.append(b"<< /Length 24 >>\nstream\n0 0 1 rg 50 50 80 80 re f\nendstream")
    output, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(output)


class RevisionZoom(BrowserBase):
    """Read a ready comparison without invoking an external TeX compiler."""

    def setUp(self):
        """Create two real revisions and seed their finished comparison cache."""
        super().setUp()
        self.commits = []
        self.caches = {}

        def git(*args):
            """Run Git in the disposable manuscript repository."""
            return subprocess.check_output(["git", *args], cwd=self.main.parent, text=True).strip()

        git("init", "-q")
        git("config", "user.name", "Alice")
        git("config", "user.email", "alice@example.com")
        for number in range(3):
            with self.main.open("a", encoding="utf-8") as stream:
                stream.write("\n%% Revision %d\n" % number)
            git("add", "main.tex")
            git("commit", "-qm", "Revision %d" % number)
            self.commits.append(git("rev-parse", "HEAD"))
        for commit in self.commits[1:]:
            status, _, body = self.talk(
                ("GET /api/revision-build?commit=%s HTTP/1.1\r\nHost: localhost\r\n\r\n" % commit).encode()
            )
            self.assertEqual(status, 200, body)
            cache = ps.APP.C.state / "revisions" / json.loads(body)["job_id"]
            self.caches[commit] = cache
            cache.mkdir(parents=True, exist_ok=True)
            (cache / "revision.pdf").write_bytes(comparison_pdf())
            (cache / "status.json").write_text(json.dumps({"state": "ready", "warnings": []}), encoding="utf-8")

    def comparison(self, **device):
        """Open the comparison and wait for an actual rendered canvas."""
        page = self.open(0, **device)
        if page.locator("#view-revisions").is_visible():
            page.click("#view-revisions")
        else:
            page.click("#btn-pos")
            page.locator("#nav-sheet [data-mode=revisions]").click()
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        return page

    def test_format_selection_has_a_track_distinct_from_open_panels(self):
        """The chosen format and open details stay distinct from idle toolbar actions."""
        page = self.comparison()

        def appearance(selector):
            return page.locator(selector).evaluate(
                "e=>{const s=getComputedStyle(e);return [s.color,s.backgroundColor,s.boxShadow]}"
            )

        page.mouse.move(0, 0)
        settle(page)
        selected = appearance("#revision-pdf-tab")
        idle = appearance("#revision-source-tab")
        self.assertNotEqual(selected[0], idle[0])
        self.assertNotEqual(selected[1], idle[1])
        self.assertEqual(selected[2], "none")
        self.assertEqual(idle[2], "none")
        page.click("#revision-info")
        page.mouse.move(0, 0)
        settle(page)
        panel = appearance("#revision-info")
        self.assertEqual(panel[0], selected[0])
        self.assertNotIn(panel[1], (selected[1], idle[1]))
        self.assertEqual(panel[2], "none")
        self.assertNotIn(appearance(".revision-formats")[1], (selected[1], idle[1]))
        page.click("#revision-source-tab")
        page.mouse.move(0, 0)
        settle(page)
        self.assertEqual(appearance("#revision-source-tab"), selected)
        self.assertEqual(appearance("#revision-pdf-tab"), idle)

    def test_ready_comparison_info_shares_the_toolbar_and_follows_the_pdf(self):
        """Warnings stay available without pushing the PDF down, even in a narrow desktop pane or phone."""
        status = self.caches[self.commits[-1]] / "status.json"
        status.write_text(json.dumps({"state": "ready", "warnings": ["Warning A", "Warning B"]}), encoding="utf-8")
        for width in (800, 390, 320):
            with self.subTest(width=width):
                page = self.comparison(
                    viewport={"width": width, "height": 900}, has_touch=width < 800, is_mobile=width < 800
                )
                if width == 800 and not page.is_visible("#sheet-tabs"):
                    page.click("#nav-side")
                info = page.locator("#revision-info")
                self.assertEqual(info.text_content().strip(), "2")
                self.assertFalse(page.is_visible("#revision-warning"))
                toolbar = page.locator("#revision-controls").bounding_box()
                for selector in ("#revision-commits-toggle", "#revision-source-tab", "#revision-fit", "#revision-info"):
                    box = page.locator(selector).bounding_box()
                    self.assertAlmostEqual(box["y"] + box["height"] / 2, toolbar["y"] + toolbar["height"] / 2, delta=1)
                    self.assertLessEqual(box["x"] + box["width"], toolbar["x"] + toolbar["width"])
                self.assertAlmostEqual(
                    page.locator("#revision-body").bounding_box()["y"], toolbar["y"] + toolbar["height"], delta=1
                )
                info.click()
                self.assertIn("읽기 전용", page.inner_text("#revision-status"))
                self.assertTrue(page.is_visible("#revision-warning pre"))
                self.assertIn("Warning B", page.inner_text("#revision-warning pre"))
                info.click()
                self.assertFalse(page.is_visible("#revision-warning"))
                page.click("#revision-source-tab")
                self.assertFalse(info.is_visible())
                page.click("#revision-pdf-tab")
                self.assertEqual(info.get_attribute("aria-expanded"), "false")
                self.assertTrue(info.is_visible())
                page.close()

    def test_buttons_fit_bounds_and_no_refetch(self):
        """Zoom stays bounded, rerenders and leaves manuscript settings alone."""
        page = self.comparison()
        self.assertEqual(page.locator("#revision-zoom").count(), 1)
        page.evaluate("pollLightOnce()")  # the first poll stores the notification cursor: not between the two readings
        until(page, "localStorage.getItem('pinNotifyCursor')!==null")
        before = page.evaluate("({k:PAGE_SCALE,prefs:{...localStorage}})")
        requests = []
        page.on("request", lambda request: requests.append(request.url))
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "100%")
        width = page.locator(".revision-page").first.bounding_box()["width"]
        page.click("#revision-zoom-in")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        self.assertAlmostEqual(page.locator(".revision-page").first.bounding_box()["width"] / width, 1.2, places=2)
        for _ in range(12):
            if page.locator("#revision-zoom-in").is_enabled():
                page.click("#revision-zoom-in")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "500%")
        self.assertFalse(page.locator("#revision-zoom-in").is_enabled())
        page.click("#revision-fit")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "100%")
        for _ in range(6):
            if page.locator("#revision-zoom-out").is_enabled():
                page.click("#revision-zoom-out")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "50%")
        self.assertFalse(page.locator("#revision-zoom-out").is_enabled())
        self.assertEqual(page.evaluate("({k:PAGE_SCALE,prefs:{...localStorage}})"), before)
        self.assertFalse(any("revision-pdf?" in url or "revision-build?" in url for url in requests))

    def test_input_preservation_and_commit_reset(self):
        """Shortcuts affect the visible PDF; source switches preserve its scale."""
        page = self.comparison()
        page.locator("#revision-pdf").click(position={"x": 100, "y": 100})
        page.keyboard.press("Control+Equal")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "120%")
        page.click("#revision-source-tab")
        self.assertFalse(page.locator("#revision-zoom").is_visible())
        page.keyboard.press("Control+Equal")
        page.click("#revision-pdf-tab")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "120%")
        page.locator("#revision-pdf").dispatch_event(
            "wheel", {"ctrlKey": True, "deltaY": -100, "clientX": 200, "clientY": 350}
        )
        page.wait_for_function("document.querySelector('#revision-zoom-value').textContent==='144%'")
        page.locator("#revision-commits .rc-row[data-commit='%s']" % self.commits[1]).click()
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "100%")
        page.click("#revision-zoom-in")
        page.click("#view-manuscript")
        page.click("#view-revisions")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "100%")

    def test_commit_toggle_refits_the_comparison_without_resetting_zoom(self):
        """Hiding history lends its column to the PDF and reopening it keeps the selected commit and zoom."""
        page = self.comparison()
        page.click("#revision-zoom-in")
        width = page.locator(".revision-page").first.bounding_box()["width"]
        toggle = page.locator("#revision-commits-toggle")
        self.assertEqual(toggle.inner_text(), "커밋 목록 접기")
        pdf_x = page.locator("#revision-pdf-tab").bounding_box()["x"]
        toggle.click()
        self.assertFalse(page.is_visible("#revision-commits"))
        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
        self.assertEqual(toggle.inner_text(), "커밋 목록 펼치기")
        self.assertEqual(page.locator("#revision-pdf-tab").bounding_box()["x"], pdf_x)
        page.wait_for_function("w => document.querySelector('.revision-page').clientWidth > w + 1", arg=width)
        toggle.press("Enter")
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        self.assertTrue(page.is_visible("#revision-commits [data-commit='%s'][aria-pressed=true]" % self.commits[-1]))
        page.wait_for_function("w => Math.abs(document.querySelector('.revision-page').clientWidth-w)<1", arg=width)
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "120%")

    def test_history_above_comparison_when_pins_leave_little_room(self):
        """The open pin panel leaves room for both the history and the comparison at the reported mouse width."""
        page = self.comparison(viewport={"width": 877, "height": 901}, device_scale_factor=2)
        page.click("#nav-side")
        page.wait_for_selector("body.side-open #right")
        history = page.locator("#revision-commits").bounding_box()
        pane = page.locator("#revision-pane").bounding_box()
        self.assertLessEqual(history["y"] + history["height"], pane["y"] + 1)
        self.assertGreater(pane["width"], 450)
        self.assertLessEqual(pane["x"] + pane["width"], page.locator("#right").bounding_box()["x"] + 1)
        page.get_by_role("button", name="커밋 목록 접기", exact=True).click()
        self.assertGreater(page.locator("#revision-pane").bounding_box()["height"], pane["height"])

    def test_phone_commit_toggle_restores_the_list_above_the_comparison(self):
        """At a small phone width both format buttons fit beside the toggle and history reopens in view."""
        page = self.comparison(viewport={"width": 320, "height": 712}, lang="en", has_touch=True, is_mobile=True)
        toggle = page.get_by_role("button", name="Hide commits", exact=True)
        self.assertEqual(toggle.bounding_box()["y"], page.locator("#revision-source-tab").bounding_box()["y"])
        toggle.tap()
        self.assertFalse(page.is_visible("#revision-commits"))
        page.tap("#revision-source-tab")
        toggle = page.get_by_role("button", name="Show commits", exact=True)
        self.assertEqual(toggle.bounding_box()["y"], page.locator("#revision-source-tab").bounding_box()["y"])
        self.assertFalse(page.is_visible("#revision-commits"))
        toggle.tap()
        self.assertTrue(page.is_visible("#revision-commits"))
        self.assertLess(page.locator("#revision-commits").bounding_box()["y"], 712)

    def test_resize_and_scroll_edges(self):
        """Fit follows width within the two-column layout and enlarged pages expose both edges."""
        page = self.comparison(viewport={"width": 1600, "height": 850})
        width = page.locator(".revision-page").first.bounding_box()["width"]
        page.set_viewport_size({"width": 1400, "height": 850})
        page.wait_for_function("document.querySelector('.revision-page').clientWidth < %s" % width)
        page.click("#revision-zoom-in")
        page.set_viewport_size({"width": 1500, "height": 850})
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "120%")
        page.evaluate("revisionZoomTo(5)")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        self.assertTrue(
            page.evaluate("""() => {
          const box=document.querySelector('#revision-pdf'),pg=document.querySelector('.revision-page:last-child');
          box.scrollLeft=0; const left=pg.getBoundingClientRect().left>=box.getBoundingClientRect().left;
          box.scrollLeft=box.scrollWidth; box.scrollTop=box.scrollHeight;
          const r=pg.getBoundingClientRect(),b=box.getBoundingClientRect();
          return left && r.right<=b.right && r.bottom<=b.bottom;
        }""")
        )
        page.wait_for_selector('.revision-page[data-page="20"][data-state="ready"] canvas')
        self.assertTrue(
            page.locator(".revision-page canvas").evaluate_all("cs=>cs.every(c=>c.width*c.height<=16777216)")
        )

    def test_scroll_eviction_and_rapid_zoom_exit(self):
        """The last page loads, distant canvases release pixels and canceled work stays silent."""
        page = self.comparison()
        self.assertAlmostEqual(
            page.locator('.revision-page[data-page="2"]').evaluate("e=>e.clientHeight/e.clientWidth"),
            612 / 792,
            places=2,
        )
        page.evaluate(
            "window.firstComparisonCanvas=document.querySelector('.revision-page canvas');document.querySelector('#revision-pdf').scrollTop=1e9"
        )
        page.wait_for_selector('.revision-page[data-page="20"][data-state="ready"] canvas')
        page.wait_for_function("window.firstComparisonCanvas.width===0")
        self.assertLess(page.locator(".revision-page canvas").count(), 6)
        page.evaluate("for(let i=0;i<20;i++)revisionZoomTo(i%2?5:.5);revisionZoomTo(2)")
        page.wait_for_selector('.revision-page[data-state="ready"] canvas')
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "200%")
        self.assertEqual(page.locator("#revision-pdf").get_by_text("소스 diff를 확인").count(), 0)
        page.evaluate("revisionZoomTo(5);setViewMode('manuscript')")
        self.assertEqual(page.locator(".revision-page canvas").count(), 0)
        self.assertTrue(page.evaluate("COMPARISON_PDF.tasks.size===0"))

    def test_a_page_out_of_reach_leaves_nothing_in_pdfjs(self):
        """What PDF.js keeps of a drawn page (its operators and images, `_intentStates`) goes with its canvas: read to the
        end, only the pages near the view are kept, and after a zoom that brings fewer of them near, fewer are."""
        page = self.comparison()
        kept = """(async () => {
          const canvases = [...document.querySelectorAll('.revision-page:has(> canvas)')].map(e => +e.dataset.page);
          const kept = [];
          for (let n = 1; n <= COMPARISON_PDF.doc.numPages; n++)
            if ((await COMPARISON_PDF.doc.getPage(n))._intentStates.size) kept.push(n);
          return canvases.includes(20) && kept.length > 0 && kept.every(n => canvases.includes(n));
        })()"""
        page.evaluate("document.querySelector('#revision-pdf').scrollTop=1e9")
        page.wait_for_selector('.revision-page[data-page="20"][data-state="ready"] canvas')
        until(page, kept)
        page.evaluate("revisionZoomTo(5);document.querySelector('#revision-pdf').scrollTop=1e9")
        page.wait_for_selector('.revision-page[data-page="20"][data-state="ready"] canvas')
        until(page, kept)

    def test_desktop_zoom_buttons_follow_the_row_button_standard(self):
        """With a mouse the zoom buttons are the row's standard buttons (docs/handbook/viewer.md §컴포넌트 규격): as
        tall as the format tabs beside them (--control-h), the icons square, and drawn as the unpressed tab is
        (outline) - they were 44px ghosts in a row of 28px outline buttons (issue 189)."""
        page = self.comparison(viewport={"width": 1400, "height": 850})
        look = (
            "s=>{const e=document.querySelector(s),c=getComputedStyle(e),r=e.getBoundingClientRect();"
            "return {h:r.height,w:r.width,bg:c.backgroundColor,border:c.borderTopColor}}"
        )
        tab = page.evaluate(look, "#revision-source-tab")
        self.assertAlmostEqual(tab["h"], 28, delta=0.5)  # a text button's padding and line box: 28.2px
        for selector in ("#revision-zoom-in", "#revision-zoom-out", "#revision-fit"):
            with self.subTest(selector=selector):
                got = page.evaluate(look, selector)
                self.assertAlmostEqual(got["h"], tab["h"], delta=0.5)
                self.assertEqual((got["bg"], got["border"]), (tab["bg"], tab["border"]))
        for selector in ("#revision-zoom-in", "#revision-zoom-out"):
            self.assertEqual(page.evaluate(look, selector)["w"], 28)

    def test_phone_pinch_anchor_and_touch_controls(self):
        """Consecutive pinches preserve the touched point and redraw on release or cancellation; touch controls stay usable."""
        page = self.comparison(viewport={"width": 384, "height": 832}, has_touch=True, is_mobile=True)
        for selector in ("#revision-zoom-in", "#revision-zoom-out", "#revision-fit"):
            bounds = page.locator(selector).bounding_box()
            self.assertGreaterEqual(bounds["width"], 44)
            self.assertGreaterEqual(bounds["height"], 44)
            self.assertLessEqual(bounds["x"] + bounds["width"], 384)
        sheet = page.locator(".revision-page").first
        before = sheet.bounding_box()
        x = round(before["x"] + before["width"] / 3)
        y = round(before["y"] + 100)
        zoom = page.locator("#revision-zoom-value")
        self.assertEqual(zoom.inner_text(), "100%")
        # Browser hit testing binds each finger to the element under it for the entire gesture.
        cdp = page.context.new_cdp_session(page)
        backing_width = sheet.locator("canvas").evaluate("c => c.width")
        for end, spreads, factor in (
            ("touchEnd", (30, 36, 45, 60), 2),
            ("touchCancel", (60, 48, 39, 30), 1),
            ("touchEnd", (30, 39, 45), 1.5),
        ):
            for step, spread in enumerate(spreads):
                contacts = [{"id": 1, "x": x - spread, "y": y}, {"id": 2, "x": x + spread, "y": y}]
                cdp.send(
                    "Input.dispatchTouchEvent",
                    {"type": "touchStart" if step == 0 else "touchMove", "touchPoints": contacts},
                )
                if end == "touchEnd" and step == 1:
                    # Briefly rest a third finger, then lift only that finger while the original pair stays down.
                    third = {"id": 3, "x": x, "y": y + 25}
                    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [*contacts, third]})
                    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": [third]})
            cdp.send("Input.dispatchTouchEvent", {"type": end, "touchPoints": []})
            self.assertEqual(zoom.inner_text(), f"{factor:.0%}")
            after = sheet.bounding_box()
            self.assertAlmostEqual(after["width"], before["width"] * factor, delta=1)
            for axis, size, point in (("x", "width", x), ("y", "height", y)):
                fraction = (point - before[axis]) / before[size]
                self.assertAlmostEqual(after[axis] + after[size] * fraction, point, delta=2)
            # The rendered bitmap regains its resolution and remains available to native canvas image actions.
            sheet.locator("canvas").wait_for()
            page.wait_for_function(
                """([x, y, width]) => {
                  const canvas = document.elementFromPoint(x, y);
                  return canvas instanceof HTMLCanvasElement && Math.abs(canvas.width - width) <= 2;
                }""",
                arg=[x, y, backing_width * factor],
            )
        page.click("#revision-fit")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "100%")

    def test_safari_gesture_and_input_field_routing(self):
        """Safari-style gesture events stay local; fields keep native shortcuts."""
        page = self.comparison()
        page.evaluate(
            "(f=>{f.id='t-field';document.getElementById('revision-controls').appendChild(f);f.focus();})(document.createElement('input'))"
        )
        page.keyboard.press("Control+Equal")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "100%")
        page.evaluate("""() => {
          const box=document.querySelector('#revision-pdf'),r=box.getBoundingClientRect();
          for(const [type,scale] of [['gesturestart',1],['gesturechange',2],['gestureend',2]]){
            const event=new Event(type,{bubbles:true,cancelable:true});
            Object.assign(event,{scale,clientX:r.left+100,clientY:r.top+100});box.dispatchEvent(event);
          }
        }""")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "200%")

    def test_shared_zoom_buttons_route_to_visible_comparison(self):
        """Existing zoom actions must not change an invisible manuscript."""
        page = self.comparison(viewport={"width": 768, "height": 1024}, has_touch=True)
        width = page.evaluate("PAGE_SCALE")
        page.click("#btn-more")
        page.wait_for_selector("#more[open]")
        self.assertFalse(page.locator("#m-actual").is_visible())
        page.locator('#more [data-act="zoom-in"]:visible').click()
        page.keyboard.press("Escape")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "120%")
        self.assertEqual(page.evaluate("PAGE_SCALE"), width)
        page.click("#revision-source-tab")
        page.click("#btn-more")
        page.locator('#more [data-act="zoom-in"]:visible').click()
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate("PAGE_SCALE"), width)

    def test_pages_keep_their_sizes_on_paper_and_100_is_not_offered(self):
        """The comparison's landscape pages (792pt) take the zoomed width and its portrait pages (612pt) their share of it,
        centred - as the manuscript's pages are drawn (issue 281). Its zoom stays against its fitted width, so the
        manuscript's [100%] (print size) is not offered here: the tool bar's zoom button and [더보기]'s [100%] are hidden,
        and Ctrl/Cmd 1 changes nothing."""
        page = self.comparison()
        k = page.evaluate("PAGE_SCALE")
        boxes = page.evaluate(
            "[...document.querySelectorAll('.revision-page')].slice(0,2).map(p=>{const r=p.getBoundingClientRect();"
            "return [r.width,r.left+r.width/2];})"
        )
        (portrait, mid1), (landscape, mid2) = boxes
        self.assertAlmostEqual(landscape, page.evaluate("REVISION_ZOOM.fit"), delta=1)
        self.assertAlmostEqual(portrait / landscape, 612 / 792, places=2)
        self.assertAlmostEqual(mid1, mid2, delta=1)
        self.assertFalse(page.locator("#btn-actual").is_visible())
        self.assertFalse(page.locator("#btn-more").is_visible())
        page.click("#revision-zoom-in")
        page.evaluate("document.activeElement&&document.activeElement.blur()")
        page.keyboard.press("Control+1")
        self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "120%")
        self.assertEqual(page.evaluate("PAGE_SCALE"), k)
        page.click("#view-manuscript")
        self.assertTrue(page.locator("#btn-actual").is_visible())

    def test_invalid_pdf_releases_loading_worker(self):
        """A failed PDF parse disables zoom and releases the worker owner."""
        (self.caches[self.commits[-1]] / "revision.pdf").write_bytes(b"%PDF-1.4\nInvalid PDF\n")
        page = self.open(0)
        page.click("#view-revisions")
        page.wait_for_function("document.querySelector('#revision-status').textContent.includes('소스 diff에서')")
        self.assertFalse(page.locator("#revision-zoom-in").is_enabled())
        self.assertTrue(page.evaluate("COMPARISON_PDF.loading===null&&COMPARISON_PDF.doc===null"))

    def test_resize_preserves_the_reading_point_at_the_new_center(self):
        """Width and height-only resize keep the same page point visibly centered."""
        page = self.comparison(viewport={"width": 1400, "height": 850})
        page.evaluate("revisionZoomTo(2);document.querySelector('#revision-pdf').scrollTop=5000")
        # the page under the centre depends on the comparison's width (the commit list takes 304px beside it, #188)
        page.wait_for_function("REVISION_ZOOM.anchor&&Number(REVISION_ZOOM.anchor.el.dataset.page)>2")
        point = page.evaluate(
            "({page:REVISION_ZOOM.anchor.el.dataset.page,fx:REVISION_ZOOM.anchor.fx,fy:REVISION_ZOOM.anchor.fy})"
        )
        for size in ({"width": 1400, "height": 400}, {"width": 600, "height": 350}):
            page.set_viewport_size(size)
            page.wait_for_function(
                """p=>{
              const box=document.querySelector('#revision-pdf'),b=box.getBoundingClientRect();
              const pg=box.querySelector(`[data-page="${p.page}"]`),r=pg.getBoundingClientRect();
              return Math.abs(r.left+r.width*p.fx-(b.left+box.clientWidth/2))<2 &&
                Math.abs(r.top+r.height*p.fy-(b.top+box.clientHeight/2))<2;
            }""",
                arg=point,
                timeout=3000,
            )
            self.assertEqual(page.locator("#revision-zoom-value").inner_text(), "200%")


def test_ratio_properties():
    """Generated finite ratios clamp monotonically and idempotently."""
    source = extract_js_fn("revisionRatio")
    result = json.loads(
        run_node(
            source
            + """
      let seed=161; const ratios=[-Infinity,Infinity,NaN,0,.5,1,5];
      for(let i=0;i<500;i++){seed=(Math.imul(seed,1664525)+1013904223)>>>0;ratios.push(seed/4294967296*20-10);}
      const values=ratios.map(revisionRatio);
      console.log(JSON.stringify({bounded:values.every(v=>Number.isFinite(v)&&v>=.5&&v<=5),
        idempotent:values.every(v=>revisionRatio(v)===v),
        monotone:ratios.filter(Number.isFinite).sort((a,b)=>a-b).map(revisionRatio).every((v,i,a)=>!i||v>=a[i-1])}));
    """
        )
    )
    assert result == {"bounded": True, "idempotent": True, "monotone": True}
