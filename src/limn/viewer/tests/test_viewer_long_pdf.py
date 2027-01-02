"""What a long PDF costs while it is read (docs/handbook/viewer.md §벡터 렌더링, §본문 검색).

A person reads a manuscript for hours and through hundreds of pages, so what one page costs has to end with that page:
what PDF.js keeps of a page goes when the page does, a zoom draws no page it discards, and a search draws the boxes of
the page that changed. The fixture is the 14-page PDF of test_viewer_search, in Chromium
over the in-process server.

What PDF.js keeps is read from the library's own page object (`_intentStates`, one entry for every list of operators it
holds; its decoded images go with them), because nothing on screen shows it. test_vendor_pdfjs_types.py holds the
vendored build to that name.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_long_pdf.py
"""

from limn.viewer.tests.test_viewer_search import (
    COUNTED,
    N_LONG,
    PDF_READY,
    FiveDocsBase,
    SearchBase,
    build_dir,
    long_pages,
    put_build,
    search_pdf,
)

from helpers_browser import clock_still, settle, until

# The pages PDF.js keeps operators of, the pages with a canvas up and the pages on screen, each in page order.
KEPT = """async () => {const kept = []; for (let n = 1; n <= VECTOR_PDF.doc.numPages; n++)
    if ((await VECTOR_PDF.doc.getPage(n))._intentStates.size) kept.push(n);
  const area = $('#left').getBoundingClientRect(), pages = [...document.querySelectorAll('.pg')];
  const onScreen = e => {const box = e.getBoundingClientRect(); return box.bottom > area.top && box.top < area.bottom;};
  return {kept, drawn: pages.filter(e => e.matches(':has(> canvas)')).map(e => +e.dataset.page),
    seen: pages.filter(onScreen).map(e => +e.dataset.page)};}"""


class LongPdf(SearchBase):
    """The 14-page PDF on a desktop screen."""

    def setUp(self):
        """Put the long fixture on screen as the manuscript's build."""
        super().setUp()
        self.pages_dir = put_build(self.doc, build_dir(self.doc).name, search_pdf(long_pages()), N_LONG)

    def go(self, page, number):
        """Bring page `number` to the top and wait until everything near it is drawn."""
        page.evaluate("n => {$('#left').scrollTop = document.getElementById('p' + n).offsetTop;}", number)
        page.wait_for_function("n => document.getElementById('p' + n).classList.contains('drawn')", arg=number)
        settle(page)
        page.wait_for_function(PDF_READY)


class PageData(LongPdf):
    """PDF.js holds a page's operators and images only while the page is on screen; its canvas stays for as long as the
    page is near the view."""

    def test_a_page_scrolled_away_leaves_nothing_in_pdfjs(self):
        """Read to the end, the document costs what the pages near the view cost, not what every page read so far did."""
        page = self.view()
        for number in (1, 4, 7, 10, N_LONG):
            self.go(page, number)
        got = page.evaluate(KEPT)
        self.assertIn(N_LONG, got["drawn"])
        self.assertNotIn(1, got["drawn"])  # out of reach by now
        self.assertLessEqual(set(got["kept"]), set(got["seen"]))

    def test_a_page_near_the_view_keeps_its_canvas_alone(self):
        """The strokes and pictures of the pages above and below the screen cost several times their canvases, so they
        go; a scroll onto such a page draws nothing, and a zoom there reads the page again."""
        page = self.view()
        self.go(page, 5)
        got = page.evaluate(KEPT)
        self.assertLess(set(got["seen"]), set(got["drawn"]))
        self.assertLessEqual(set(got["kept"]), set(got["seen"]))
        page.evaluate("() => {document.querySelector('#p6 > canvas').marked = true;}")
        self.go(page, 6)
        self.assertTrue(page.evaluate("document.querySelector('#p6 > canvas').marked"))
        page.evaluate("zoom(1)")
        page.wait_for_function(
            "() => document.querySelector('#p6 > canvas.vb')?.width === Math.round($('#p6').clientWidth * devicePixelRatio)"
        )
        page.wait_for_function(PDF_READY)
        self.assertIn(6, page.evaluate(KEPT)["kept"])

    def test_a_page_left_while_it_is_drawn_leaves_nothing_in_pdfjs(self):
        """A jump past a page whose drawing has begun cancels the drawing; the page is let go once that has ended."""
        page = self.view()
        for number in (6, 11, 3, N_LONG):
            page.evaluate(
                """n => new Promise(done => {$('#left').scrollTop = document.getElementById('p' + n).offsetTop;
                  const look = () => VECTOR_PDF.cur || document.getElementById('p' + n).classList.contains('drawn')
                    ? done() : requestAnimationFrame(look); look();})""",
                number,
            )
        self.go(page, N_LONG)
        until(page, "(%s)().then(({kept, seen}) => kept.length > 0 && kept.every(n => seen.includes(n)))" % KEPT)

    def test_a_page_read_for_its_letters_alone_leaves_nothing_in_pdfjs(self):
        """A quotation that lost its place is looked for on every page, drawn or not; the reading leaves the letters."""
        page = self.view()
        page.wait_for_function(PDF_READY)
        page.evaluate("async () => {for (let n = 1; n <= VECTOR_PDF.doc.numPages; n++) await dragPage(n).settled;}")
        got = page.evaluate(KEPT)
        self.assertNotIn(N_LONG, got["drawn"])
        self.assertLessEqual(set(got["kept"]), set(got["seen"]))
        self.assertTrue(page.evaluate("dragPage(14).page.edges.some(Boolean)"))

    def test_the_page_of_a_closed_preview_leaves_nothing_in_pdfjs(self):
        """A reference preview draws a page the reader has not come to; closed, only the pages on screen are kept."""
        (self.pages_dir / self.doc.pdf_name).write_bytes(search_pdf(long_pages(), references=True))
        page = self.view()
        page.locator("#p1 .pdf-ref").first.wait_for()
        page.evaluate("zoomTo(PAGE_SCALE * 3)")  # page 2, where the link goes, is out of the view's reach
        self.go(page, 1)
        self.assertEqual(page.evaluate(KEPT)["drawn"], [1])
        link = page.locator("#p1 .pdf-ref").first
        link.scroll_into_view_if_needed()
        link.click()
        page.locator(".ref-preview canvas").wait_for()
        page.keyboard.press("Escape")
        page.locator(".ref-preview").wait_for(state="detached")
        self.assertEqual(page.evaluate(KEPT), {"kept": [1], "drawn": [1], "seen": [1]})


# Records in window.__gaps the ms from the start of the zoom step before it to every page.render(), and zooms
# once a page is being drawn: one step in each of 12 frames, from the first drawing after the jump to page 9. Resolves
# after the last step.
ZOOM_WHILE_DRAWING = """async () => {
  const proto = Object.getPrototypeOf(await VECTOR_PDF.doc.getPage(1)), render = proto.render;
  window.__gaps = [];
  let stepped = 0, steps = 0, ended;
  const over = new Promise(done => {ended = done;});
  const step = () => {stepped = performance.now(); zoomTo(PAGE_SCALE * 1.03);
    if (++steps < 12) requestAnimationFrame(step); else ended();};
  proto.render = function (...args) {
    if (stepped) window.__gaps.push(performance.now() - stepped);
    else {stepped = performance.now(); queueMicrotask(step);}
    return render.apply(this, args);};
  $('#left').scrollTop = document.getElementById('p9').offsetTop;
  await over;}"""


class ZoomWhileDrawing(LongPdf):
    """A zoom that meets a page being drawn (docs/handbook/viewer.md §벡터 렌더링 '다시 그리기')."""

    def test_no_page_is_drawn_until_the_zoom_has_rested(self):
        """Every step of a pinch or a wheel zoom changes the size of every page, so a page drawn between two steps is
        thrown away: the drawing the zoom met is dropped, the next begins 150ms after a step, and the page ends drawn at
        the size the zoom left it."""
        page = self.view()
        page.wait_for_function(PDF_READY)
        page.evaluate(ZOOM_WHILE_DRAWING)
        page.wait_for_function(
            "() => document.querySelector('#p9 > canvas.vb')?.width === Math.round($('#p9').clientWidth * devicePixelRatio)"
        )
        gaps = page.evaluate("window.__gaps")
        self.assertGreaterEqual(min(gaps), 149)  # a timer may fire within the clock's rounding of its time


# PDF.js has begun to draw a page of the document just put up. While the page's clock stands it stays at that, as PDF.js
# goes on from frame to frame.
DRAWING = "!!VECTOR_PDF.cur || !!document.querySelector('.pg.drawn')"


class FirstPage(FiveDocsBase):
    """A document or a build that comes on screen has no canvas to show stretched, so its first page waits for no zoom to
    rest (docs/handbook/viewer.md §벡터 렌더링 '다시 그리기'). The page's clock stands while the pages come, and then
    runs a tenth of the wait of a zoom: what is not being drawn by then waits for something."""

    def drawn_at_once(self, page, arrive):
        """Run `arrive`, which puts other pages and their PDF up, with the clock standing; the first page is being drawn
        before 15 ms have passed on it."""
        page.wait_for_function(PDF_READY)
        page.clock.install()
        clock_still(page)
        page.evaluate("() => {window.__left = VECTOR_PDF.doc;}")
        arrive()
        page.wait_for_function("VECTOR_PDF.doc && VECTOR_PDF.doc !== window.__left && VECTOR_PDF.near.size > 0")
        page.clock.run_for(15)
        until(page, DRAWING)

    def other_build(self, pages):
        """Finish a build of `pages` pages of the manuscript on the server; returns its meta as the page reads it."""
        put_build(self.doc, "pages-20261001100000", search_pdf(long_pages(pages)), pages)

    def test_the_first_page_of_another_document_is_drawn_at_once(self):
        """Another document opens at its own width, which is no zoom of its pages."""
        page = self.view()
        self.drawn_at_once(page, lambda: page.click("#doc-links button:has-text('Response letter')"))
        self.assertEqual(page.evaluate("VECTOR_PDF.doc.numPages"), 2)

    def test_the_first_page_of_a_new_build_is_drawn_at_once(self):
        """A build with as many pages as before keeps the page boxes and gives them their width again."""
        page = self.view()
        self.other_build(N_LONG)
        self.drawn_at_once(page, lambda: page.evaluate("async () => {await refreshDoc();}"))

    def test_a_zoom_of_the_pages_left_holds_no_new_page_back(self):
        """The pages of a longer build replace those just zoomed, whose rest nothing waits for any more."""
        page = self.view()
        self.other_build(N_LONG + 1)
        self.drawn_at_once(page, lambda: page.evaluate("async () => {zoom(1); await refreshDoc();}"))
        self.assertEqual(page.evaluate("VECTOR_PDF.doc.numPages"), N_LONG + 1)


# How many of a page's hit boxes are the ones marked by MARK_BOXES, and how many it has.
MARK_BOXES = "n => document.querySelectorAll('#p' + n + ' .search-hit').forEach(box => {box.marked = true;})"
KEPT_BOXES = """n => {const boxes = [...document.querySelectorAll('#p' + n + ' .search-hit')];
  return [boxes.filter(box => box.marked).length, boxes.length];}"""


class SearchBoxes(LongPdf):
    """A search draws the boxes of the page that changed, not of every page near the view: a common letter has hundreds
    on each, and a step or a page read a hundred pages away would draw them all again."""

    def test_a_page_read_far_away_leaves_the_boxes_drawn_already(self):
        """The first pages show their hits while the rest of the document is still being read; reading it only counts on."""
        page = self.view()
        page.wait_for_function(PDF_READY)
        # What reads the document's references waits for a search that reads; with the gate shut that would be for ever.
        page.wait_for_function("INDEXES.get(VECTOR_PDF.doc)?.links")
        page.evaluate("""() => {const doc = VECTOR_PDF.doc, getPage = doc.getPage.bind(doc);
          const gate = new Promise(open => {window.__open = open;});
          doc.getPage = async n => {if (n > 3) await gate; return getPage(n);};}""")
        self.search(page, "e", "document.querySelectorAll('#p1 .search-hit').length > 0")
        drawn = page.evaluate(KEPT_BOXES, 1)[1]
        page.evaluate(MARK_BOXES, 1)
        page.evaluate("window.__open()")
        page.wait_for_function(COUNTED)
        settle(page)
        self.assertEqual(page.evaluate(KEPT_BOXES, 1), [drawn, drawn])

    def test_a_step_leaves_the_boxes_of_the_other_pages(self):
        """The next hit is on the same page: its page alone is drawn again, and the current hit's box is the one marked
        current."""
        page = self.view()
        self.search(page, "e")
        drawn = page.evaluate(KEPT_BOXES, 2)[1]
        page.evaluate(MARK_BOXES, 2)
        before = self.current(page)
        page.click("#search-next")
        settle(page)
        self.assertEqual(self.count(page).split("/")[0], "2")
        self.assertEqual(page.evaluate(KEPT_BOXES, 2), [drawn, drawn])
        self.assertGreater(drawn, 0)
        self.assertNotEqual(self.current(page), before)
        self.assertEqual(sum(hit["cur"] for hit in self.hits(page)), 1)
