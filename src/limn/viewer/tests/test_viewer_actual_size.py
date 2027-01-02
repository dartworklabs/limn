"""Pages at their sizes on paper and the actual-size view (docs/handbook/viewer.md §PDF 영역 전용 확대, issue 281).

Every page box is its own paper width times one scale for the document on screen, so a one-column figure is drawn half
as wide as a two-column one; the zoom figure reads against the print size (100% = 96/72 px a point), [100%] and Ctrl/Cmd 1
show the print size, and a figure document opens at it when its widest page fits. A document whose pages are all one
size looks as it did. The checks run the real viewer against helpers_figure.viewer_docs' three documents (a LaTeX
manuscript, a figure document and a view-only PDF), the figure's page images resized where a check needs other sizes.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_actual_size.py
"""

import json
import time
import unittest

import helpers_figure
from helpers import add_pin, blank_png, extract_js_fn, ps, run_node
from helpers_access import ALICE
from helpers_browser import BrowserBase, Finger, clock_still, nothing_follows, settle
from helpers_notices import node_or_skip

PT_PX = 96 / 72
DESKTOP = {"viewport": {"width": 1400, "height": 850}}
FOLD = {"viewport": {"width": 841, "height": 673}, "is_mobile": True, "has_touch": True}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
NO_COACH = "try{localStorage.setItem('pinPrefs',JSON.stringify({coach:{touch:1,mouse:1,sel:1}}))}catch(e){}"
# Every page box: its number, CSS width, left and centre in the PDF scroller's content (scroll offsets included).
PAGES = """() => {const L = document.querySelector('#left'), lr = L.getBoundingClientRect();
  return [...document.querySelectorAll('#doc .pg')].map(p => {const r = p.getBoundingClientRect(),
    left = r.left - lr.left + L.scrollLeft; return {page: +p.dataset.page, w: r.width, left, mid: left + r.width / 2};});}"""


def send_pointer(cdp, kind, phase, x, y):
    """One event of a pen or a finger (kind), phase down, move or up, at (x, y), through the DevTools input domain. A pen
    goes as a mouse event of pointerType pen - the browser follows its release with a click, as it does a mouse's."""
    if kind == "pen":
        cdp.send(
            "Input.dispatchMouseEvent",
            {
                "type": {"down": "mousePressed", "move": "mouseMoved", "up": "mouseReleased"}[phase],
                "x": x,
                "y": y,
                "pointerType": "pen",
                "button": "left",
                "buttons": 0 if phase == "up" else 1,
                "clickCount": 1,
            },
        )
    else:
        touch = [] if phase == "up" else [{"x": x, "y": y, "id": 0}]
        cdp.send(
            "Input.dispatchTouchEvent",
            {"type": {"down": "touchStart", "move": "touchMove", "up": "touchEnd"}[phase], "touchPoints": touch},
        )


def sized_pdf(sizes):
    """A valid PDF whose pages have these MediaBox sizes in points, each with a filled square (pdf.js draws it)."""
    kids = " ".join("%d 0 R" % (3 + i) for i in range(len(sizes)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(sizes))).encode(),
    ]
    content = 3 + len(sizes)
    for w, h in sizes:
        objects.append(
            ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R >>" % (w, h, content)).encode()
        )
    objects.append(b"<< /Length 24 >>\nstream\n0 0 1 rg 20 20 80 80 re f\nendstream")
    output, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(output)


class ScaleLogic:
    """Shared node runner for the pure scale helpers."""

    def run_js(self, names, expr):
        """Evaluate expr (JSON) with the named shipped functions and POINT_PX defined."""
        node_or_skip(self)
        js = "\n".join(
            ["const POINT_PX=96/72;"] + [extract_js_fn(n) for n in names] + ["console.log(JSON.stringify(%s));" % expr]
        )
        return json.loads(run_node(js))


class PageScaleLogic(ScaleLogic, unittest.TestCase):
    """The pure decisions: a page's width at a scale, the scale a document opens at, and a kept view's scale."""

    def test_a_page_is_its_paper_width_times_the_scale_in_whole_pixels(self):
        """pageWidth(pt_w, k): rounded to whole px and never 0 - a one-column figure (252pt) is drawn at 336px and a
        two-column one (522pt) at 696px at print size."""
        got = self.run_js(
            ["pageWidth"], "[pageWidth(522,POINT_PX),pageWidth(252,POINT_PX),pageWidth(612,1.5),pageWidth(0.2,1)]"
        )
        self.assertEqual(got, [696, 336, 918, 1])

    def test_a_figure_opens_at_print_size_while_its_common_page_fits(self):
        """openScale(fig, common, widest, fit, wide): a figure document at print size when its most common page fits the
        fitted width - a wider outlier (664pt beside 522pt) does not decide it - else with the common page fitted; any
        other document with its widest page fitted, at most 900px in wide - as it opened before figure documents had a
        scale of their own."""
        got = self.run_js(
            ["openScale"],
            "[openScale(true,522,664,780,true),openScale(true,522,664,640,true),openScale(true,522,664,366,false),"
            "openScale(false,612,612,1260,true),openScale(false,612,612,780,true),openScale(false,612,792,366,false)]",
        )
        self.assertEqual(
            [round(v, 6) for v in got],
            [round(v, 6) for v in [PT_PX, 640 / 522, 366 / 522, 900 / 612, 780 / 612, 366 / 792]],
        )

    def test_the_common_width_is_the_mode_and_the_wider_on_a_tie(self):
        """commonWidth(ws): the page width most pages have (the concept figures' 522pt among 252pt and 664pt pages), the
        wider of two equally common ones, and 0 for no pages; nonsense widths do not count."""
        got = self.run_js(
            ["commonWidth"],
            "[commonWidth([522,522,252,664,522,664]),commonWidth([612,1152]),commonWidth([]),commonWidth([0,null,252])]",
        )
        self.assertEqual(got, [522, 1152, 0, 252])

    def test_a_page_on_its_side_is_drawn_from_an_upright_pages_width(self):
        """drawnWidths(pages, figure): in a manuscript at least half of whose pages are upright a page wider than it is
        tall takes the widest upright page's width - a turned A4 page, an A3 foldout - and a narrower one keeps its own.
        Nothing is capped in a figure document, among slides (mostly wide pages), or for an upright page wider than the
        others."""
        got = self.run_js(
            ["drawnWidths"],
            "(P=>[drawnWidths(P([595,842],[595,842],[595,842],[842,595],[1191,842],[400,300]),false),"
            "drawnWidths(P([595,842],[842,595]),false),"
            "drawnWidths(P([595,842],[595,842],[842,595]),true),"
            "drawnWidths(P([960,540],[960,540],[595,842]),false),"
            "drawnWidths(P([700,990],[595,842],[842,595]),false),"
            "drawnWidths([],false)])((...sizes)=>sizes.map(([pt_w,pt_h])=>({pt_w,pt_h})))",
        )
        self.assertEqual(
            got,
            [[595, 595, 595, 595, 595, 400], [595, 595], [595, 595, 842], [960, 960, 595], [700, 595, 700], []],
        )

    def test_a_kept_view_gives_its_scale_or_the_width_an_older_release_kept(self):
        """viewScale(v, m): the view's k; a view kept before scales (a page width w) over the widest page m; else 0."""
        got = self.run_js(
            ["viewScale"],
            "[viewScale({k:1.25,w:900},612),viewScale({w:918},612),viewScale({w:918},0),viewScale({},612),viewScale({k:0},612)]",
        )
        self.assertEqual(got, [1.25, 1.5, 0, 0, 0])


class ActualSize(BrowserBase):
    """The real viewer: pages in proportion, the zoom figure and the zoom button, [100%], and the scale each kind opens at."""

    WHO = ALICE

    def setUp(self):
        """viewer_docs' three documents; the figure's page images are 2400px (1152pt) and 1275px (612pt) wide."""
        super().setUp()
        self.ms, self.fig, self.rv = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        self.addCleanup(ps.APP.set_docs, None)

    def size_figure(self, *sizes):
        """Give the figure's build on screen page images of these pixel sizes (size_pages)."""
        self.size_pages(self.fig, *sizes)

    def size_pages(self, doc, *sizes, build=helpers_figure.BUILD1):
        """Give a build of document doc page images of these pixel sizes (150 dpi: a 1100px page is 528pt). Call it
        before the viewer opens or before the build is published: a published page folder is never written again, and a
        run reports the pages it first read of one (limn.builds.page_folder_store.PageFolderCache) - a poll of any document
        reads every document's page count."""
        d = doc.dir / build
        for old in d.glob("page-*.png"):
            old.unlink()
        for i, (w, h) in enumerate(sizes, 1):
            (d / ("page-%d.png" % i)).write_bytes(blank_png(w, h))

    def on(self, doc, init=NO_COACH, **device):
        """The viewer showing document doc, settled (a fresh context: nothing saved but the coach marks seen)."""
        page = self.open(0, init=init, **(device or DESKTOP))
        if doc != "ms":
            page.evaluate("k=>switchDoc(k)", doc)
            page.wait_for_function("k=>DOC===k&&META&&META.doc===k&&document.querySelector('#p1')", arg=doc)
            settle(page)
        return page

    def zoom_figure(self, page):
        """[보기 도구]'s zoom figure, as it reads when [보기 도구] opens."""
        page.click("#btn-more")
        page.wait_for_selector("#more[open][data-group=view]")
        text = page.inner_text("#m-zoom")
        page.keyboard.press("Escape")
        page.wait_for_function("!document.querySelector('#more').open")
        return text

    def test_a_figure_opens_at_print_size_its_pages_in_proportion(self):
        """A two-column figure (528pt) and a one-column one (252pt) whose widest page fits the PDF area open at print
        size: 704px and 336px, the narrow page centred under the wide one, and [보기 도구] reads 100%. Nothing is saved
        until a person zooms."""
        self.size_figure((1100, 700), (525, 900))
        page = self.on("fig")
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
        pages = page.evaluate(PAGES)
        self.assertEqual([p["w"] for p in pages], [704, 336])
        self.assertAlmostEqual(pages[0]["mid"], pages[1]["mid"], delta=1)
        self.assertEqual(self.zoom_figure(page), "100%")
        self.assertNotIn("figZoom", page.evaluate("prefs()"))

    def test_a_figure_wider_than_the_pdf_area_opens_fitted(self):
        """The fixture's 1152pt page (the wider of its two, as common as the other) is 1536px at print size, wider than
        the area: the figure opens with that page fitted and its 612pt page in proportion - not stretched to the same
        width."""
        page = self.on("fig")
        fit = page.evaluate("fitWidth()")
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), fit / 1152, places=6)
        pages = page.evaluate(PAGES)
        self.assertEqual([p["w"] for p in pages], [round(fit), round(612 * fit / 1152)])
        self.assertEqual(self.zoom_figure(page), "%d%%" % round(fit / 1152 / PT_PX * 100))

    def test_a_document_of_one_page_size_looks_as_it_did(self):
        """The manuscript's pages are all 612pt: it opens at min(inner width, 900px) on a desktop and the inner width on
        a phone, fit-width is the fitted width, and a zoom step is 1.2 times it - the widths the single page width W
        gave - with every page as wide as the first. The desktop keeps that width in pinPrefs.w as before."""
        page = self.on("ms")
        old = page.evaluate("Math.round(Math.min(pdfAreaInnerWidth(),900))")
        self.assertEqual({p["w"] for p in page.evaluate(PAGES)}, {old})
        page.click("#btn-fit")
        fit = page.evaluate("Math.round(fitWidth())")
        self.assertEqual({p["w"] for p in page.evaluate(PAGES)}, {fit})
        self.assertEqual(page.evaluate("prefs().w"), fit)
        page.click("#btn-zoom-in")
        self.assertEqual({p["w"] for p in page.evaluate(PAGES)}, {round(fit * 1.2)})
        phone = self.on("ms", **PHONE)
        inner = phone.evaluate("Math.round(pdfAreaInnerWidth())")
        self.assertEqual({p["w"] for p in phone.evaluate(PAGES)}, {inner})
        self.assertNotIn("w", phone.evaluate("prefs()"))

    def test_the_zoom_button_shows_the_zoom_and_goes_to_100(self):
        """The desktop tool bar's zoom button shows the zoom now, as [보기 도구] does, and its name says where it goes
        ('실제 크기(100%)로 · 지금 N%'); pressed it shows the pages at print size (612pt -> 816px) and reads '100%',
        pressed (aria-pressed). It keeps one width whatever it reads. Ctrl/Cmd 1 is left to the browser (its first tab).
        The manuscript keeps its widest page's width (w), the figure its zoom against print size (figZoom) - so a figure
        still opens at its own setting after the manuscript was zoomed, and the other way round, across a reload."""
        self.size_figure((1100, 700), (525, 900))
        page = self.on("ms")
        look = """() => {const b = document.querySelector('#btn-actual');
          return {text: b.textContent.trim(), pressed: b.getAttribute('aria-pressed'), name: b.getAttribute('aria-label'),
            tip: b.dataset.tip, w: b.getBoundingClientRect().width};}"""
        before = page.evaluate(look)
        pct = "%d%%" % page.evaluate("zoomPercent(PAGE_SCALE)")
        self.assertNotEqual(pct, "100%")
        self.assertEqual(before["text"], pct)
        self.assertEqual(before["pressed"], "false")
        self.assertEqual(before["name"], "실제 크기(100%)로 · 지금 " + pct)
        self.assertIn("지금 " + pct, before["tip"])
        self.assertEqual(self.zoom_figure(page), pct)
        page.click("#btn-actual")
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
        self.assertEqual({p["w"] for p in page.evaluate(PAGES)}, {816})
        after = page.evaluate(look)
        self.assertEqual((after["text"], after["pressed"]), ("100%", "true"))
        self.assertEqual(after["name"], "실제 크기(100%)로 · 지금 100%")
        self.assertEqual(after["w"], before["w"])
        self.assertEqual(page.evaluate("prefs().w"), 816)
        page.click("#btn-zoom-in")
        self.assertEqual(page.evaluate(look)["pressed"], "false")
        page.click("#btn-fit")
        k = page.evaluate("PAGE_SCALE")
        page.evaluate("document.activeElement&&document.activeElement.blur()")
        page.keyboard.press("Control+1")
        self.assertEqual(page.evaluate("PAGE_SCALE"), k)
        # The figure: [100%] keeps figZoom 1 and leaves the manuscript's w alone.
        page.evaluate("async()=>await switchDoc('fig')")
        page.wait_for_function("DOC==='fig'&&document.querySelector('#p2')")
        page.click("#btn-zoom-in")
        self.assertAlmostEqual(page.evaluate("prefs().figZoom"), 1.2, places=3)
        w = page.evaluate("prefs().w")
        page.click("#btn-actual")
        self.assertEqual(page.evaluate("[prefs().figZoom,prefs().w]"), [1, w])
        page.click("#btn-zoom-out")
        page.reload()
        page.wait_for_function("typeof LIGHT_TIMER!=='undefined'&&LIGHT_TIMER!==null&&DOC==='fig'")
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX / 1.2, places=3)
        page.evaluate("async()=>await switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&document.querySelector('#p2')")
        self.assertEqual({p["w"] for p in page.evaluate(PAGES)}, {w})

    def test_the_zoom_button_speaks_english(self):
        """In English the zoom button's name and tip say the same in English, with the zoom now."""
        page = self.open(0, lang="en", init=NO_COACH, **DESKTOP)
        pct = "%d%%" % page.evaluate("zoomPercent(PAGE_SCALE)")
        got = page.evaluate(
            "[document.querySelector('#btn-actual').getAttribute('aria-label'),"
            "document.querySelector('#btn-actual').dataset.tip]"
        )
        self.assertEqual(got[0], "To actual size (100%) · now " + pct)
        self.assertEqual(got[1], "To actual size (100%): shows the PDF pages at their printed size · now " + pct)

    def test_a_wide_outlier_scrolls_sideways_while_the_common_page_opens_at_100(self):
        """Two 528pt pages and one 672pt outlier: the common page (704px at print size) fits the PDF area and the figure
        opens at 100% - the outlier (896px) scrolls sideways; [↔] still fits the widest page, and then nothing scrolls
        sideways."""
        self.size_figure((1100, 700), (1400, 700), (1100, 900))
        page = self.on("fig")
        fit = page.evaluate("fitWidth()")
        self.assertTrue(704 <= fit < 896, fit)
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
        self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [704, 896, 704])
        side = "(()=>{const L=document.querySelector('#left');return L.scrollWidth-L.clientWidth;})()"
        self.assertGreater(page.evaluate(side), 0)
        page.click("#btn-fit")
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), fit / 672, places=6)
        self.assertEqual(page.evaluate(side), 0)

    def test_a_fitted_page_never_scrolls_sideways(self):
        """Fit-width is the room inside the PDF area's padding: with a mouse it was 12px wider (the 44px left padding
        against a 48px allowance) and every fitted page scrolled sideways. The manuscript and the figure, fitted and at
        their opening scale, leave nothing to scroll sideways."""
        side = "(()=>{const L=document.querySelector('#left');return L.scrollWidth-L.clientWidth;})()"
        for doc in ("ms", "fig"):
            with self.subTest(doc=doc):
                page = self.on(doc)
                self.assertEqual(page.evaluate(side), 0)
                page.click("#btn-fit")
                self.assertEqual(page.evaluate(side), 0)
                self.assertEqual(
                    page.evaluate("Math.round(document.querySelector('#p1').getBoundingClientRect().width)"),
                    page.evaluate("fitWidth()"),
                )

    def test_a_manuscripts_upright_pages_fill_the_width_beside_a_page_on_its_side(self):
        """A manuscript with one page on its side: on a phone the upright pages were drawn at three quarters of the
        screen, since the page on its side was the one fitted to it. Every page fills the PDF area now, on the desktop
        too ([↔]), and [100%] shows the upright pages at print size (612pt -> 816px); nothing scrolls sideways."""
        self.size_pages(self.ms, (1275, 1650), (1650, 1275), (1275, 1650))
        side = "(()=>{const L=document.querySelector('#left');return L.scrollWidth-L.clientWidth;})()"
        for band, device in (("phone", PHONE), ("desktop", DESKTOP)):
            with self.subTest(band=band):
                page = self.on("ms", **device)
                if band == "desktop":
                    page.click("#btn-actual")
                    self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [816, 816, 816])
                    page.click("#btn-fit")
                fit = page.evaluate("fitWidth()")
                self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [fit, fit, fit])
                self.assertEqual(page.evaluate(side), 0)
                shape = page.evaluate("(r=>r.width/r.height)(document.querySelector('#p2').getBoundingClientRect())")
                self.assertAlmostEqual(shape, 1650 / 1275, places=2)

    def test_a_page_turned_on_its_side_by_a_new_build_keeps_the_width(self):
        """A build with the same page count whose second page is turned on its side: the page takes the upright page's
        width at the scale on screen, and the upright one keeps its own."""
        page = self.on("ms", **PHONE)
        fit = page.evaluate("fitWidth()")
        self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [fit, fit])
        scale = page.evaluate("PAGE_SCALE")
        helpers_figure.viewer_build(self.ms, helpers_figure.BUILD2)
        self.size_pages(self.ms, (1275, 1650), (1650, 1275), build=helpers_figure.BUILD2)
        page.evaluate("async()=>await refreshDoc()")
        settle(page)
        self.assertEqual(page.evaluate("META.pages_build"), helpers_figure.BUILD2)
        self.assertEqual(page.evaluate("META.pages[1].pt_w"), 792)
        self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [fit, fit])
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), scale, places=9)

    def test_a_page_smaller_than_160px_reaches_its_print_size(self):
        """A 72pt page (one inch) is 96px at print size, under the 160px floor of the limits: [100%] still shows it at
        96px and the button reads 100%."""
        self.size_figure((150, 150), (150, 300))
        page = self.on("fig")
        page.click("#btn-actual")
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
        self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [96, 96])
        self.assertEqual(page.evaluate("document.querySelector('#btn-actual').textContent.trim()"), "100%")

    def test_a_page_width_saved_before_this_release_is_the_manuscripts_alone(self):
        """A browser that saved a 900px page width before figure documents had their own setting - set while reading the
        manuscript - opens the figure at its own default (print size, its common page fitting) and saves nothing for it;
        the manuscript keeps its 900px."""
        self.size_figure((1100, 700), (525, 900))
        legacy = "try{localStorage.setItem('pinPrefs',JSON.stringify({w:900,coach:{touch:1,mouse:1,sel:1}}))}catch(e){}"
        page = self.on(
            "fig", init="if(!sessionStorage.getItem('seeded')){sessionStorage.setItem('seeded','1');" + legacy + "}"
        )
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
        self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [704, 336])
        prefs = page.evaluate("prefs()")
        self.assertEqual(prefs["w"], 900)
        self.assertNotIn("figZoom", prefs)
        page.evaluate("async()=>await switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&document.querySelector('#p2')")
        self.assertEqual({p["w"] for p in page.evaluate(PAGES)}, {900})

    def test_100_is_in_the_zoom_row_of_more_on_every_band(self):
        """[보기 도구]'s zoom row has [100%] before [↔] on the desktop, the unfolded foldable and the phone; on touch it answers
        44px. On the foldable the figure's common page (528pt, 704px) fits and it opens at 100%; on the phone it does not
        and it opens with that page fitted, and [100%] brings it to print size."""
        self.size_figure((1100, 700), (525, 900))
        for label, device, opens in (("desktop", DESKTOP, "100%"), ("fold", FOLD, "100%"), ("phone", PHONE, None)):
            with self.subTest(band=label):
                page = self.on("fig", **device)
                page.click("#btn-more")
                page.wait_for_selector("#more[open][data-group=view]")
                if opens:
                    self.assertEqual(page.inner_text("#m-zoom"), opens)
                else:
                    fit = page.evaluate("fitScale()")
                    self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), fit, places=6)
                    self.assertEqual(page.inner_text("#m-zoom"), "%d%%" % round(fit / PT_PX * 100))
                row = page.evaluate("""() => {const b = document.querySelector('#m-actual'), f = document.querySelector('#more [data-act=fit]');
                  const r = b.getBoundingClientRect(), a = getComputedStyle(b, '::after');
                  return {order: !!(b.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING), w: r.width, h: r.height,
                    hit: [parseFloat(a.width) || 0, parseFloat(a.height) || 0], label: b.getAttribute('aria-label')};}""")
                self.assertTrue(row["order"])
                self.assertEqual(row["label"], "100% · 실제 크기")
                if device.get("has_touch"):
                    self.assertGreaterEqual(min(max(row["w"], row["hit"][0]), max(row["h"], row["hit"][1])), 44)
                page.click("#m-actual")
                self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
                self.assertEqual(page.inner_text("#m-zoom"), "100%")
                self.assertEqual([p["w"] for p in page.evaluate(PAGES)], [704, 336])

    def test_each_page_keeps_its_own_line_badge_and_zoom_anchor(self):
        """On a phone the figure opens fitted: its 528pt page fills the column and its 252pt page is centred, narrower.
        Each page verdict line is as wide as its own page; a mark at a page's left edge has its badge on its
        corner on both, and a four-digit one inside the wide page (12px margin, short of its reach) and outside the narrow
        one (its centring margin); a zoom on the
        narrow page keeps the point under the fingers; and the page list's jump brings the narrow page into view when the
        zoomed pages scroll sideways."""
        self.size_figure((1100, 700), (525, 900))
        (self.fig.main.parent / "figures.limnverdicts.json").write_text(
            json.dumps(
                {"format": "limn-verdicts/1", "verdicts": [{"key": "채택"}, {"key": "보류"}], "page": True},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        script = str(self.fig.src / "src" / "B2_calendar.py")
        for n in (1, 2):
            add_pin(
                {
                    "doc": "fig",
                    "file": script,
                    "lo": 1,
                    "hi": 10,
                    "page": n,
                    "frac": [0, 0.3, 0.2, 0.1],
                    "note": "p%d" % n,
                },
                ALICE,
            )
        page = self.on("fig", **PHONE)
        page.wait_for_function(
            "document.querySelectorAll('#doc .pv').length===2&&document.querySelectorAll('.mark').length===2"
        )
        pages = page.evaluate(PAGES)
        self.assertEqual(pages[0]["w"], round(page.evaluate("fitWidth()")))
        self.assertEqual(pages[1]["w"], round(252 * page.evaluate("PAGE_SCALE")))
        self.assertAlmostEqual(pages[0]["mid"], pages[1]["mid"], delta=1)
        lines = page.evaluate("[...document.querySelectorAll('#doc .pv')].map(l=>l.getBoundingClientRect().width)")
        self.assertEqual([round(v) for v in lines], [round(p["w"]) for p in pages])
        badges = page.evaluate(
            "[...document.querySelectorAll('.mark')].map(m=>[+m.parentElement.dataset.page,m.classList.contains('in')])"
        )
        self.assertEqual(sorted(badges), [[1, False], [2, False]])
        # A long number is wider than the wide page's margin and stays on the page there.
        page.evaluate("() => {OPEN_ALL.forEach((pin) => {pin.id += 1200;}); marks();}")
        self.assertEqual(
            sorted(
                page.evaluate(
                    "[...document.querySelectorAll('.mark')].map(m=>[+m.parentElement.dataset.page,m.classList.contains('in')])"
                )
            ),
            [[1, True], [2, False]],
        )
        page.evaluate("() => {OPEN_ALL.forEach((pin) => {pin.id -= 1200;}); marks();}")
        # A two-finger zoom over the narrow page keeps that spot under the fingers.
        p2 = page.evaluate(
            "(()=>{const r=document.getElementById('p2').getBoundingClientRect();return [r.left+r.width*0.4,r.top+r.height*0.5];})()"
        )
        page.evaluate("p=>document.getElementById('p2').scrollIntoView({block:'center'})", p2)
        p2 = page.evaluate(
            "(()=>{const r=document.getElementById('p2').getBoundingClientRect();return [r.left+r.width*0.4,r.top+r.height*0.5];})()"
        )
        at = "p=>{const a=zoomAnchor(p[0],p[1]);return [a.pg.id,+a.fx.toFixed(3),+a.fy.toFixed(3)];}"
        before = page.evaluate(at, p2)
        page.evaluate("p=>zoomTo(PAGE_SCALE*2.5,p[0],p[1])", p2)
        after = page.evaluate(at, p2)
        self.assertEqual(after[0], "p2")
        self.assertAlmostEqual(after[1], before[1], delta=0.01)
        self.assertAlmostEqual(after[2], before[2], delta=0.01)
        lines = page.evaluate("[...document.querySelectorAll('#doc .pv')].map(l=>l.getBoundingClientRect().width)")
        self.assertEqual([round(v) for v in lines], [round(page.evaluate("pdfAreaInnerWidth()"))] * 2)
        # Scrolled to the right end of the zoomed wide page, the jump to the narrow page brings it into view.
        page.evaluate("()=>{const L=document.querySelector('#left');L.scrollLeft=L.scrollWidth;L.scrollTop=0;}")
        page.evaluate("arrivePage(2)")
        page.wait_for_function("""() => {const r = document.getElementById('p2').getBoundingClientRect(),
          l = document.querySelector('#left').getBoundingClientRect(); return r.right > l.left && r.left < l.right && r.top < l.bottom;}""")

    def test_each_page_is_drawn_by_pdf_js_at_its_own_width(self):
        """With a real two-size PDF (528pt and 252pt) the vector canvas of each page is as wide as its own page box (704
        and 336px at print size, 702 and 334 inside the light theme's 1px border) times the device pixel ratio - so the
        narrow page is drawn as sharp as the wide one, not at the wide one's size."""
        self.size_figure((1100, 700), (525, 900))
        (self.fig.dir / helpers_figure.BUILD1 / self.fig.pdf_name).write_bytes(sized_pdf([(528, 336), (252, 432)]))
        for dpr in (1, 2):
            with self.subTest(dpr=dpr):
                page = self.on("fig", viewport={"width": 1400, "height": 1400}, device_scale_factor=dpr)
                page.wait_for_function("document.querySelectorAll('#doc .pg.drawn').length===2", timeout=15000)
                got = page.evaluate(
                    "[...document.querySelectorAll('#doc .pg')].map(p=>[p.clientWidth,p.querySelector('canvas.vb').width])"
                )
                self.assertEqual(got, [[702, 702 * dpr], [334, 334 * dpr]])

    def test_a_figure_drawn_again_at_another_size_keeps_the_scale(self):
        """When the figure is drawn again and its one-column page became a two-column one (252pt -> 528pt), the new build
        swaps in at the same scale: the grown page is as wide as the other, at print size."""
        self.size_figure((1100, 700), (525, 900))
        page = self.on("fig")
        self.assertEqual([round(p["w"]) for p in page.evaluate(PAGES)], [704, 336])
        helpers_figure.viewer_rerender(self.fig)
        d = self.fig.dir / helpers_figure.BUILD2
        for i, size in enumerate(((1100, 700), (1100, 900)), 1):
            (d / ("page-%d.png" % i)).write_bytes(blank_png(*size))
        page.evaluate("async()=>await refreshDoc()")
        settle(page)
        self.assertEqual(page.evaluate("META.pages_build"), helpers_figure.BUILD2)
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), PT_PX, places=6)
        self.assertEqual([round(p["w"]) for p in page.evaluate(PAGES)], [704, 704])

    def drawn_again_under_the_changes_view(self, device, width):
        """The figure zoomed to width px and read at 30% down its second page, the changes view opened over it and the
        figure drawn again at other sizes while it is open (same page count: a 600pt and a 528pt page, the widest grew,
        and both much taller); then back in the manuscript."""
        self.size_figure((1100, 700), (525, 900))
        page = self.on("fig", **device)
        page.evaluate("w=>zoomTo(w/528)", width)
        k = page.evaluate("PAGE_SCALE")
        self.assertEqual([round(p["w"]) for p in page.evaluate(PAGES)], [width, round(252 * k)])
        page.evaluate("""() => {const L = document.querySelector('#left'), p = document.getElementById('p2').getBoundingClientRect();
          L.scrollTop += p.top - L.getBoundingClientRect().top + 0.3 * p.height;}""")
        spot = page.evaluate("topAnchor()")
        self.assertEqual(spot["page"], 2)
        self.assertAlmostEqual(spot["frac"], 0.3, delta=0.005)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        settle(page)
        self.assertFalse(page.evaluate("document.querySelector('#left').getClientRects().length>0"))
        helpers_figure.viewer_rerender(self.fig)
        d = self.fig.dir / helpers_figure.BUILD2
        for i, size in enumerate(((1250, 1400), (1100, 1800)), 1):
            (d / ("page-%d.png" % i)).write_bytes(blank_png(*size))
        page.evaluate("async()=>await refreshDoc()")
        settle(page)
        self.assertEqual(page.evaluate("META.pages_build"), helpers_figure.BUILD2)
        self.assertEqual(page.evaluate("PAGE_SCALE"), k)
        widths = page.evaluate("[...document.querySelectorAll('#doc .pg')].map(p=>parseFloat(p.style.width))")
        self.assertEqual(widths, [round(600 * k), round(528 * k)])
        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
        page.wait_for_function("document.querySelector('#left').getClientRects().length>0")
        settle(page)
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), k, places=9)
        self.assertEqual([round(p["w"]) for p in page.evaluate(PAGES)], [round(600 * k), round(528 * k)])
        back = page.evaluate("topAnchor()")
        self.assertEqual(back["page"], 2, back)
        self.assertAlmostEqual(back["frac"], 0.3, delta=0.005, msg=back)

    def test_a_figure_drawn_again_while_the_changes_view_is_open_keeps_the_scale(self):
        """The changes view hides the PDF column, which then has no width to fit the scale to: a build with the same
        page count and other page sizes that arrived meanwhile took the scale down to the least the width of nothing
        allows (a page zoomed to 1800px came back 816px at print size). The scale stays, the pages take the new sizes at
        it, and back in the manuscript the scale is what it was - and the reading spot too: the page being read and how
        far down it, not the pixel offset the taller pages made another place."""
        self.drawn_again_under_the_changes_view(DESKTOP, 1800)

    def test_a_figure_drawn_again_under_the_changes_view_keeps_the_scale_on_a_phone(self):
        """The same on a phone, whose compact layout re-fits the pages when the column shows again: the zoom the person
        chose (ZOOMED) is not fitted away, and the reading spot stays."""
        self.drawn_again_under_the_changes_view(PHONE, 1500)

    def test_the_page_number_stands_outside_a_narrow_page(self):
        """On a phone the one-column page (252pt) is centred beside the two-column one's width: its page number stands
        outside it, left of its top, and covers none of the page; the full-width page keeps its number in its corner. On
        the desktop at print size the narrow page's number is outside too, the wide page's inside."""
        self.size_figure((1100, 700), (525, 900))
        where = """() => [...document.querySelectorAll('#doc .pg')].map(p => {const n = p.querySelector('.no').getBoundingClientRect(),
          r = p.getBoundingClientRect(); return [p.classList.contains('no-out'), n.right <= r.left, n.left >= r.left - 0.5];})"""
        for label, device in (("phone", PHONE), ("desktop", DESKTOP)):
            with self.subTest(band=label):
                page = self.on("fig", **device)
                self.assertEqual(page.evaluate(where), [[False, False, True], [True, True, False]])

    def test_a_drag_from_a_badges_press_area_on_the_page_starts_a_box(self):
        """In [선택] mode on a phone a finger that lands on the page inside a pin badge's 44px press area - the badge sits
        at the narrow page's left edge - and moves draws a box, as anywhere on the page; a tap on the badge previews the pin
        and only the explicit card button opens the sheet."""
        self.size_figure((1100, 700), (525, 900))
        script = str(self.fig.src / "src" / "B2_calendar.py")
        pid = add_pin(
            {"doc": "fig", "file": script, "lo": 1, "hi": 10, "page": 2, "frac": [0.1, 0.3, 0.3, 0.1], "note": "n"},
            ALICE,
        ).record["id"]
        page = self.on("fig", **PHONE)
        page.evaluate("document.getElementById('p2').scrollIntoView({block:'center'})")
        page.evaluate("setSelectMode(true)")
        settle(page)
        at = page.evaluate("""() => {const p = document.getElementById('p2').getBoundingClientRect(),
          b = document.querySelector('#p2 .mark-jump').getBoundingClientRect(); const x = p.left + 4, y = b.top + b.height / 2;
          const e = document.elementFromPoint(x, y); return [x, y, !!(e && e.closest('.mark-jump'))];}""")
        self.assertTrue(at[2], "the point is not on the badge's press area: %s" % at)
        cdp = page.context.new_cdp_session(page)

        def touch(kind, pts):
            cdp.send(
                "Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": 0} for x, y in pts]}
            )

        finger = Finger(cdp).down(at[0], at[1]).glide(at[0] + 80, at[1] + 48)
        page.wait_for_function("!!document.querySelector('#p2 .sel')")
        finger.up()
        settle(page)
        self.assertFalse(self.card_opened(page, pid))
        page.evaluate("cancelSelection(false)")
        settle(page)
        b = page.locator("#p2 .mark-jump").bounding_box()
        touch("touchStart", [(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)])
        touch("touchEnd", [])
        self.assert_preview(page, pid)
        page.tap(".mark-review .mark-card", timeout=5000)
        page.wait_for_selector(f'.pin.card.cur[data-id="{pid}"]', timeout=5000)
        self.assertTrue(page.evaluate("SIDE_OPEN"))

    def assert_preview(self, page, pid):
        page.wait_for_selector(f'.mark-review[data-id="{pid}"] .mark-card', timeout=5000)
        self.assertFalse(page.evaluate("SIDE_OPEN"))

    def badge_pin(self, y=0.3):
        """A pin on the figure's narrow page 2, y down the page and drawn at the page's left edge; returns its id."""
        script = str(self.fig.src / "src" / "B2_calendar.py")
        return add_pin(
            {"doc": "fig", "file": script, "lo": 1, "hi": 10, "page": 2, "frac": [0.1, y, 0.3, 0.1], "note": "n"},
            ALICE,
        ).record["id"]

    def card_opened(self, page, pid):
        """A stray click can open either the list card or the on-page preview."""
        return bool(page.locator(f'.pin.card.cur[data-id="{pid}"], .mark-review[data-id="{pid}"]').count())

    def badge_at(self, page, pid):
        """Where pin pid's badge on page 2 is: its centre, and a point on its press area inside the page."""
        return page.evaluate(
            """id => {const p = document.getElementById('p2').getBoundingClientRect(),
              b = document.querySelector('#p2 .mark-jump[data-id="' + id + '"]').getBoundingClientRect(), y = b.top + b.height / 2;
              const e = document.elementFromPoint(p.left + 4, y);
              return {press: [p.left + 4, y], badge: [b.left + b.width / 2, y], on: !!(e && e.closest('.mark-jump'))};}""",
            pid,
        )

    def long_badge_drag(self, page, kind, pid, back=False):
        """In [선택] mode on a phone: a pen or finger (kind) presses in pin pid's badge press area, moves, holds past 500ms of
        the page's clock - paused here, so the hold is the input's timing and not a wait for the page - and lets go on the
        badge: at its centre, which draws a box and asks for its lines, or with back where it pressed, which draws none (a
        box too small to be one is a click) and leaves the page as it was. Leaves the clock paused and the select mode on;
        returns the pointer's CDP session."""
        page.evaluate("document.getElementById('p2').scrollIntoView({block:'center'})")
        page.evaluate("setSelectMode(true)")
        settle(page)
        at = self.badge_at(page, pid)
        self.assertTrue(at["on"], "the press point is not on the badge's press area: %s" % at)
        cdp = page.context.new_cdp_session(page)
        page.clock.install()
        clock_still(page)
        (x, y), end = at["press"], tuple(at["press"] if back else at["badge"])
        if kind == "touch":
            finger = Finger(cdp).down(x, y)
            move = finger.move
        else:
            send_pointer(cdp, kind, "down", x, y)
            move = lambda px, py: send_pointer(cdp, kind, "move", px, py)  # noqa: E731
        for i in range(1, 6):
            move(x + 12 * i, y + 8 * i)
        page.wait_for_function("!!document.querySelector('#p2 .sel')")
        page.clock.run_for(500)  # the drag has outlasted the 400ms the badge's click used to be held off
        for point in ((x + 30, y + 20), end):
            move(*point)
        if kind == "touch":
            finger.up()  # at rest first: a release at speed starts a fling, and Chromium sends no tap during one
        else:
            time.sleep(0.15)  # the pen comes to rest before it lifts, as the finger does
            move(*end)
            send_pointer(cdp, kind, "up", *end)
        return cdp
        send_pointer(cdp, kind, "down", x, y)
        for i in range(1, 6):
            send_pointer(cdp, kind, "move", x + 12 * i, y + 8 * i)
        page.wait_for_function("!!document.querySelector('#p2 .sel')")
        page.clock.run_for(500)
        for point in ((x + 30, y + 20), end):
            send_pointer(cdp, kind, "move", *point)
        time.sleep(0.15)  # the pen comes to rest as the finger does
        send_pointer(cdp, kind, "move", *end)
        send_pointer(cdp, kind, "up", *end)
        return cdp

    def test_a_long_drag_from_a_badges_press_area_never_ends_in_the_badges_click(self):
        """In [선택] mode a pen or a finger that lands in a badge's 44px press area draws a box once it moves, and the
        badge's click must not follow it however long the drag lasted. The click came 400ms after the drag began and no
        later: a stylus that held the drag past that and let go on the badge opened its card as well as drawing the box."""
        self.size_figure((1100, 700), (525, 900))
        pid = self.badge_pin()
        for kind in ("pen", "touch"):
            with self.subTest(pointer=kind):
                page = self.on("fig", **PHONE)
                self.long_badge_drag(page, kind, pid)
                page.clock.run_for(1000)  # every short timer the drag left runs now, for settle()
                nothing_follows(page, 100)  # the click a browser sends after the release, if it sends one
                self.assertFalse(self.card_opened(page, pid), "the release clicked through to the badge")

    def test_a_tap_on_another_badge_soon_after_a_badge_drag_still_previews_it(self):
        """The hold on a badge's click is armed at the release of a drag from its press area, but only a pen's drag is
        followed by a click: a finger's is not, and its hold stayed armed for 400ms and swallowed the next tap, on another
        badge. A press that begins retires it, so a tap on the second badge 100ms and 300ms after the drag previews it -
        and the pen's own trailing click on the first badge is still eaten."""
        self.size_figure((1100, 700), (525, 900))
        first, second = self.badge_pin(0.1), self.badge_pin(0.7)
        for kind in ("pen", "touch"):
            for gap in (100, 300):
                with self.subTest(pointer=kind, gap=gap):
                    page = self.on("fig", **PHONE)
                    cdp = self.long_badge_drag(page, kind, first, back=True)
                    # A pen's release over the badge is followed by a click at once; it is eaten, before any tap.
                    self.assertFalse(self.card_opened(page, first), "the release clicked through to the first badge")
                    page.clock.run_for(gap)  # the viewer's time since the release
                    x, y = self.badge_at(page, second)["badge"]
                    send_pointer(cdp, kind, "down", x, y)
                    send_pointer(cdp, kind, "up", x, y)
                    page.clock.run_for(1000)
                    self.assert_preview(page, second)

    def test_a_tap_on_a_badge_still_opens_its_card_with_a_mouse_and_a_finger_in_or_out_of_select_mode(self):
        """A press that does not move is the badge's: a mouse (the select mode leaves the badge to it) and a finger
        tapping outside [선택] mode or in it open the list card or the preview, respectively."""
        self.size_figure((1100, 700), (525, 900))
        pid = self.badge_pin()
        for pointer, device in (("mouse", DESKTOP), ("touch", PHONE)):
            for select in (False, True):
                with self.subTest(pointer=pointer, select=select):
                    page = self.on("fig", **device)
                    page.evaluate("document.getElementById('p2').scrollIntoView({block:'center'})")
                    if select:
                        page.evaluate("setSelectMode(true)")
                        settle(page)
                    b = page.locator("#p2 .mark-jump").bounding_box()
                    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
                    self.assertFalse(self.card_opened(page, pid))
                    if pointer == "mouse":
                        page.mouse.click(x, y)
                    else:
                        cdp = page.context.new_cdp_session(page)
                        cdp.send(
                            "Input.dispatchTouchEvent",
                            {"type": "touchStart", "touchPoints": [{"x": x, "y": y, "id": 0}]},
                        )
                        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                    if pointer == "touch":
                        self.assert_preview(page, pid)
                    else:
                        page.wait_for_selector(f'.pin.card.cur[data-id="{pid}"]', timeout=5000)
                    self.assertFalse(page.evaluate("!!document.querySelector('.sel')"))

    def test_zoomed_far_in_each_page_draws_its_visible_part_at_full_resolution(self):
        """At 500% of the fit on a DPR 2 screen both a two-column page (528pt) and a one-column one (252pt) pass the canvas
        pixel ceiling: each page's base canvas stays under it and a detail canvas covers what is visible of that page,
        placed at its own % of that page; scrolled sideways, the detail is drawn again for the new part."""
        self.size_figure((1100, 700), (525, 900))
        (self.fig.dir / helpers_figure.BUILD1 / self.fig.pdf_name).write_bytes(sized_pdf([(528, 336), (252, 432)]))
        page = self.on("fig", viewport={"width": 1400, "height": 900}, device_scale_factor=2)
        page.wait_for_function("document.querySelectorAll('#doc .pg.drawn').length===2", timeout=15000)
        page.evaluate("zoomTo(fitScale()*5)")
        cover = """n => {const pg = document.getElementById('p' + n), L = document.querySelector('#left'), dt = pg.querySelector('canvas.dt');
          const vb = pg.querySelector('canvas.vb'); if (!dt || !vb) return null; const r = pg.getBoundingClientRect(), l = L.getBoundingClientRect(),
          d = dt.getBoundingClientRect(); const vis = [Math.max(r.left, l.left), Math.max(r.top, l.top), Math.min(r.right, l.left + L.clientWidth),
          Math.min(r.bottom, l.top + L.clientHeight)];
          return {base: vb.width * vb.height, covers: d.left <= vis[0] + 1 && d.top <= vis[1] + 1 && d.right >= vis[2] - 1 && d.bottom >= vis[3] - 1,
            dpx: dt.width / d.width};}"""
        for n in (1, 2):
            with self.subTest(page=n):
                page.evaluate("n=>document.getElementById('p'+n).scrollIntoView({block:'center',inline:'center'})", n)
                page.wait_for_function("f=>{const c=(%s)(f);return !!c&&c.covers;}" % cover, arg=n, timeout=15000)
                got = page.evaluate(cover, n)
                self.assertLessEqual(got["base"], 16777216)
                self.assertAlmostEqual(got["dpx"], 2, delta=0.05)
                page.evaluate("()=>{const L=document.querySelector('#left');L.scrollLeft+=L.clientWidth/2;}")
                page.wait_for_function("f=>{const c=(%s)(f);return !!c&&c.covers;}" % cover, arg=n, timeout=15000)
