"""What a long PDF costs while it is read (docs/handbook/viewer.md §벡터 렌더링).

A person reads a manuscript for hours and through hundreds of pages, so what one page costs has to end with that page:
what PDF.js keeps of a page goes when the page does. The fixture is the 14-page PDF of test_viewer_search, in Chromium
over the in-process server.

What PDF.js keeps is read from the library's own page object (`_intentStates`, one entry for every list of operators it
holds; its decoded images go with them), because nothing on screen shows it. test_vendor_pdfjs_types.py holds the
vendored build to that name.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_long_pdf.py
"""

from limn.viewer.tests.test_viewer_search import (
    N_LONG,
    PDF_READY,
    SearchBase,
    build_dir,
    long_pages,
    put_build,
    search_pdf,
)

from helpers_browser import settle, until

# The pages PDF.js keeps operators of, and the pages with a canvas up, both in page order.
KEPT = """async () => {const kept = []; for (let n = 1; n <= VECTOR_PDF.doc.numPages; n++)
    if ((await VECTOR_PDF.doc.getPage(n))._intentStates.size) kept.push(n);
  return {kept, drawn: [...document.querySelectorAll('.pg:has(> canvas)')].map(e => +e.dataset.page)};}"""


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
    """PDF.js holds a page's operators and images only while the page's canvas is up."""

    def test_a_page_scrolled_away_leaves_nothing_in_pdfjs(self):
        """Read to the end, the document costs what the pages near the view cost, not what every page read so far did."""
        page = self.view()
        for number in (1, 4, 7, 10, N_LONG):
            self.go(page, number)
        got = page.evaluate(KEPT)
        self.assertIn(N_LONG, got["drawn"])
        self.assertNotIn(1, got["drawn"])  # out of reach by now
        self.assertEqual(got["kept"], got["drawn"])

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
        until(page, "(%s)().then(({kept, drawn}) => kept.length > 0 && kept.every(n => drawn.includes(n)))" % KEPT)

    def test_a_page_read_for_its_letters_alone_leaves_nothing_in_pdfjs(self):
        """A quotation that lost its place is looked for on every page, drawn or not; the reading leaves the letters."""
        page = self.view()
        page.wait_for_function(PDF_READY)
        page.evaluate("async () => {for (let n = 1; n <= VECTOR_PDF.doc.numPages; n++) await dragPage(n).settled;}")
        got = page.evaluate(KEPT)
        self.assertNotIn(N_LONG, got["drawn"])
        self.assertEqual(got["kept"], got["drawn"])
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
        self.assertEqual(page.evaluate(KEPT), {"kept": [1], "drawn": [1]})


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
