"""A page that cannot be drawn ends with something to read, never with bare paper (docs/handbook/viewer.md §벡터 렌더링).

The server's picture of a page lies under the canvas PDF.js draws, so there is always something to fall back on; these
tests take away the canvas's side in each way a reader has met, or the picture's, and read what the screen then shows.
The measure is the shade of the middle of the page in a screenshot (`shade`), because the page itself reports such a
canvas as drawn. The PDFs are search_pdf's, with a picture written into the page's operators in ASCII, or photo_pdf; the
server's pictures are made here too, white or with a black block where the PDF has its picture.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_blank_page.py
"""

import base64
import struct
import time
import zlib

from limn.viewer.tests.test_viewer_search import PDF_READY, SearchBase, build_dir, long_pages, put_build, search_pdf

import helpers_figure
from helpers import ps
from helpers_browser import booted, settle

# Where the PDFs of this file put their picture: points from the page's lower left corner, on US Letter.
PLACE = "q 400 0 0 400 106 196 cm %s Q"
# A black picture of 64 x 64 pixels in Group 4 fax coding, which PDF.js needs a decoder for that the viewer does not
# ship. The first row says 'no white, then 64 black', each other row 'as the one above'; then the end of the block.
FAX_BITS = "001" + "00110101" + "0000001111" + "0000110111" + "11" * 63 + "000000000001" * 2
FAX = "%0*X" % (-(-len(FAX_BITS) // 8) * 2, int(FAX_BITS.ljust(-(-len(FAX_BITS) // 8) * 8, "0"), 2))
UNDECODABLE = PLACE % (
    "BI /W 64 /H 64 /BPC 1 /CS /G /F [/AHx /CCF] /DP [null << /K -1 /Columns 64 /Rows 64 >>] ID %s> EI" % FAX
)
# A JPEG of 16 x 16 dark grey pixels.
JPEG = (
    "ffd8ffe000104a46494600010100000100010000ffdb004300100b0c0e0c0a100e0d0e1211101318281a181616183123251d283a333d3c3933"
    "383740485c4e404457453738506d51575f626768673e4d71797064785c656763ffc0000b080010001001011100ffc400150001010000000000"
    "0000000000000000000006ffc40014100100000000000000000000000000000000ffda0008010100003f009301ffd9"
)
# A black square drawn as a path, which nothing can fail to decode.
SQUARE = PLACE % "0 g 0 0 1 1 re f"


def photo_pdf() -> bytes:
    """One US Letter page with JPEG over the middle, as an object of its own, the way TeX puts a
    photo on a page."""

    def stream(entries, data):
        """A stream object's body."""
        return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (entries, len(data), data)

    photo = b"/Type /XObject /Subtype /Image /Width 16 /Height 16 /BitsPerComponent 8 /ColorSpace /DeviceGray"
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /XObject << /I 5 0 R >> >> >>",
        stream(b"", (PLACE % "/I Do").encode()),
        stream(photo + b" /Filter /DCTDecode", bytes.fromhex(JPEG)),
    ]
    out, offsets = b"%PDF-1.4\n", b""
    for number, body in enumerate(bodies, 1):
        offsets += b"%010d 00000 n \n" % len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"xref\n0 6\n0000000000 65535 f \n" + offsets + b"trailer\n<< /Size 6 /Root 1 0 R >>\n"
    return out + table + b"startxref\n%d\n%%%%EOF\n" % len(out)


def page_png(dark: bool) -> bytes:
    """The server's picture of a page, 1275 x 1650: white, with a black block where PLACE is if dark."""

    def chunk(tag, data):
        """One chunk of a PNG file."""
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    white = b"\x00" + b"\xff" * 1275
    row = b"\x00" + b"\xff" * 221 + b"\x00" * 833 + b"\xff" * 221 if dark else white
    rows = white * 408 + row * 833 + white * 409
    head = struct.pack(">IIBBBBB", 1275, 1650, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


# The mean brightness, 0 to 255, of the middle tenth of an image given as base64 PNG.
MIDDLE = """async source => {const image = new Image(); image.src = 'data:image/png;base64,' + source; await image.decode();
  const canvas = document.createElement('canvas'), w = image.width / 10, h = image.height / 10;
  canvas.width = Math.ceil(w); canvas.height = Math.ceil(h); const context = canvas.getContext('2d');
  context.drawImage(image, -4.5 * w, -4.5 * h);
  const {data} = context.getImageData(0, 0, canvas.width, canvas.height);
  return data.filter((_, i) => i % 4 === 0).reduce((sum, v) => sum + v, 0) / (canvas.width * canvas.height);}"""
# The browser takes the pixels of page 1's canvas away, as one short of memory does: the canvas is emptied, then told.
LOSE = """() => {const canvas = document.querySelector('#p1 > canvas.vb'); canvas.width = canvas.width;
  canvas.dispatchEvent(new Event('contextlost'));}"""
DRAWN = "document.querySelector('#p1').classList.contains('drawn')"
CHIP = "!document.querySelector('#vec-chip').hidden"


class BlankPage(SearchBase):
    """Fourteen pages, the first with DRAWING over the middle, whose picture from the server has a black block there if
    IS_PICTURE_DARK."""

    DRAWING = UNDECODABLE
    IS_PICTURE_DARK = True

    def setUp(self):
        """Put the document on screen as the manuscript's build."""
        super().setUp()
        pdf = search_pdf(long_pages(), references=True, drawings={1: self.DRAWING})
        self.pages_dir = put_build(self.doc, build_dir(self.doc).name, pdf, 14)
        (self.pages_dir / "page-1.png").write_bytes(page_png(self.IS_PICTURE_DARK))

    def shade(self, page):
        """How bright the middle of page 1 is on screen: near 0 with its picture or square shown, above 230 where it is bare."""
        shot = page.locator("#p1").screenshot()
        reader = page.context.new_page()
        try:
            return reader.evaluate(MIDDLE, base64.b64encode(shot).decode())
        finally:
            reader.close()

    def assert_dark(self, page, below=20):
        """The middle of page 1 comes to show its picture or square. Shown again, a picture may still be on its way, and
        the browser puts one of this size on the screen some frames after it is there, once it has unpacked it."""
        end = time.monotonic() + 10
        while (seen := self.shade(page)) >= below and time.monotonic() < end:
            page.wait_for_timeout(50)
        self.assertLess(seen, below)

    def reload_holding(self, page, resource, answer):
        """Load the viewer again with every request for resource given to answer, up to the end of its boot."""
        page.route(resource, answer)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function(booted(0), timeout=20000)


class UndecodablePicture(BlankPage):
    """PDF.js leaves out a picture it has no decoder for, calls the page drawn and says nothing to the viewer."""

    def test_the_servers_picture_of_the_page_stays(self):
        """The reader sees the picture on arrival, and again after the page was scrolled out of reach and back."""
        page = self.view()
        self.assert_dark(page)
        page.evaluate("$('#left').scrollTop = document.getElementById('p14').offsetTop")
        page.wait_for_function("!VECTOR_PDF.near.has(1)")
        page.evaluate("$('#left').scrollTop = 0")
        page.wait_for_function("VECTOR_PDF.near.has(1)")
        settle(page)
        page.wait_for_function(PDF_READY)
        self.assert_dark(page)

    def test_a_picture_that_comes_after_the_drawing_takes_its_place(self):
        """The page is drawn before the server's picture has arrived; the picture stands as soon as it is there."""
        page = self.view()
        held = []
        self.reload_holding(page, "**/pages/*/page-1.png*", lambda route: held.append(route))
        page.wait_for_function(DRAWN)
        self.forward(held.pop())
        page.wait_for_function("!(%s)" % DRAWN)
        self.assert_dark(page)

    def test_the_links_of_such_a_page_work(self):
        """The page is up as a picture, and its links are laid over it as over a drawn one."""
        page = self.view()
        self.assert_dark(page)
        page.locator("#p1 .pdf-ref").first.click()
        page.locator(".ref-preview canvas").wait_for()

    def test_the_other_pages_are_drawn(self):
        """A page that shows all of its picture's ink keeps its canvas, which is sharper."""
        page = self.view()
        self.assertEqual(page.evaluate("document.querySelector('#p2').className"), "pg drawn")


class LostCanvas(BlankPage):
    """A browser empties canvases when it runs short of memory or its graphics process ends."""

    DRAWING = SQUARE

    def test_a_page_whose_canvas_was_emptied_is_drawn_again(self):
        """The server's picture shows at once, and a new canvas with the page on it follows."""
        page = self.view()
        self.assertTrue(page.evaluate("() => {(%s)(); return !(%s);}" % (LOSE, DRAWN)))
        page.wait_for_function(DRAWN)
        self.assert_dark(page)

    def test_a_browser_that_keeps_emptying_canvases_is_left_with_the_pictures(self):
        """Drawing the same page over and over would never end: after the fourth loss the pictures stand, and the
        notice of a view without vectors says so."""
        page = self.view()
        for _ in range(4):
            page.wait_for_function(DRAWN)
            page.evaluate(LOSE)
        page.wait_for_function(CHIP)
        self.assertEqual(page.locator(".pg > canvas").count(), 0)
        self.assert_dark(page)

    def test_a_browser_that_gives_no_canvas_is_left_with_the_pictures(self):
        """Out of memory for canvases, getContext answers null: the pictures stand, with the same notice."""
        page = self.view()
        page.evaluate("""() => {const get = HTMLCanvasElement.prototype.getContext;
          HTMLCanvasElement.prototype.getContext = function (...of) {return this.width > 600 ? null : get.apply(this, of);};
          zoom(1);}""")
        page.wait_for_function(CHIP)
        self.assert_dark(page)


class NetworkGone(BlankPage):
    """A phone loses its connection for a moment, a server restarts: what did not arrive is asked for again."""

    DRAWING = SQUARE

    def test_a_page_picture_that_failed_comes_with_the_network(self):
        """Neither the picture nor the PDF arrived, so the page is white; it fills once the browser is online again."""
        page = self.view()
        is_gone = [True]

        def answer(route):
            """No answer while the network is gone, the server's afterwards."""
            return route.abort() if is_gone[0] else self.forward(route)

        page.route("**/pdf?*", lambda route: route.abort())
        self.reload_holding(page, "**/pages/*/page-*.png*", answer)
        page.wait_for_function("document.querySelector('#p1 img').complete")
        self.assertGreater(self.shade(page), 230)
        is_gone[0] = False
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_function("document.querySelector('#p1 img').naturalWidth > 0")
        self.assert_dark(page)

    def test_the_pdf_is_opened_once_the_server_answers_again(self):
        """A proxy says 502 while the server restarts: the viewer tries again by itself, draws, and takes its notice of a
        view without vectors back."""
        page = self.view()
        answers = [lambda route: route.fulfill(status=502, body="")]
        self.reload_holding(page, "**/pdf?*", lambda route: (answers.pop() if answers else self.forward)(route))
        page.wait_for_function(CHIP)
        page.wait_for_function(DRAWN)
        self.assertFalse(page.evaluate(CHIP))

    def test_a_picture_that_failed_is_not_asked_for_after_the_page_has_another_build(self):
        """The pictures of the old build failed, and a new build comes before they are asked for again. Page 1 asks for its
        new picture once and goes on with that; the others have no address yet, and are given none that says nothing."""
        page = self.view()
        old, asked = "/%s/" % self.pages_dir.name, []

        def answer(route):
            """The old build's pictures are gone, the new one's are on their way."""
            if old in route.request.url:
                route.abort()
            else:
                asked.append(route)

        page.route("**/pdf?*", lambda route: route.abort())
        self.reload_holding(page, "**/pages/*/page-*.png*", answer)
        page.wait_for_function("missing.size > 1")
        put_build(self.doc, "pages-20270101000000", search_pdf(long_pages()), 14)
        page.evaluate("refreshDoc()")
        page.wait_for_function("document.querySelector('#p1 img').src.includes('pages-20270101000000')")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_timeout(300)
        self.assertEqual(page.locator('.pg > img[src=""]').count(), 0)
        self.assertEqual((len(asked), page.evaluate("missing.size")), (1, 0))
        asked[0].abort()

    def test_pdfjs_that_did_not_arrive_is_asked_for_again(self):
        """The connection was lost while PDF.js itself was on its way: it is asked for once more, not left out for as long
        as the page is open - no sharp page, no search, no outline."""
        page = self.view()
        asked = []

        def answer(route):
            """The first request loses its connection, the next one is the server's."""
            asked.append(route.request.url)
            return route.abort() if len(asked) == 1 else self.forward(route)

        self.reload_holding(page, "**/vendor/pdfjs/pdf.min.mjs*", answer)
        page.wait_for_function(CHIP)
        page.wait_for_function(DRAWN)
        self.assertEqual((len(asked), page.evaluate(CHIP)), (2, False))


class MarkdownOnScreen(BlankPage):
    """A Markdown document is on screen, which needs no PDF, while something that the others need did not arrive."""

    DRAWING = SQUARE

    def setUp(self):
        """The manuscript and a note beside it."""
        super().setUp()
        src = self.main.parent
        (src / "note.md").write_text("# Note\n\nA line.\n", encoding="utf-8")
        docs = helpers_figure.startup_documents.make_docs(
            ["ms=Manuscript:main.tex", "nt=Note:note.md"], src, ps.APP.C.paths
        )
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        pdf = search_pdf(long_pages(), references=True, drawings={1: self.DRAWING})
        put_build(docs[0], self.pages_dir.name, pdf, 14)

    def test_pdfjs_that_did_not_arrive_comes_while_a_markdown_document_is_read(self):
        """PDF.js lost its connection, and the note is on screen when it is asked for again. The manuscript opened after
        that has its sharp pages, its search and its outline. It used to stay a picture for as long as the page was open."""
        page = self.view()
        asked = []

        def answer(route):
            """The first request loses its connection, the next one is the server's."""
            asked.append(route.request.url)
            return route.abort() if len(asked) == 1 else self.forward(route)

        self.reload_holding(page, "**/vendor/pdfjs/pdf.min.mjs*", answer)
        page.wait_for_function(CHIP)
        page.evaluate("switchDoc('nt')")
        page.wait_for_function("isMarkdownDoc() && !!document.querySelector('#md h1')")
        # its chip belongs to the manuscript: the note is no picture of a PDF
        self.assertNotIn("png", page.evaluate("statusList(statusInput()).map(item=>item.kind)"))
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_function("!!VECTOR_PDF.lib", timeout=10000)
        page.evaluate("switchDoc('ms')")
        page.wait_for_function(DRAWN)
        self.assertEqual((len(asked), page.evaluate(CHIP)), (2, False))


class FirstPhotoWebKit(BlankPage):
    """WebKit's own picture decoder gives back the first picture of a page and of a worker empty, without an error. The
    server's picture is white here, so that only the canvas can show the photo."""

    BROWSER_ENGINE = "webkit"
    IS_PICTURE_DARK = False

    def setUp(self):
        """Put the page with the photo on screen."""
        super().setUp()
        put_build(self.doc, "pages-20261001100000", photo_pdf(), 1)

    def test_the_first_photo_of_a_document_is_drawn(self):
        """The canvas has the photo in it. Browsers offer their decoder on https alone, so the page is opened there."""
        page = self.view()
        page.goto("https://viewer.test/")
        page.wait_for_function(booted(0), timeout=20000)
        self.assertEqual(page.evaluate("typeof ImageDecoder"), "function")
        page.wait_for_function(DRAWN)
        self.assert_dark(page, 60)


# Compares page 1's canvas with its picture as often as told, each time with the picture newly arrived and on screen;
# returns how often the canvas was called lacking.
COMPARE_ARRIVING = """async times => {let lacking = 0; const canvas = document.querySelector('#p1 > canvas.vb');
  for (let i = 0; i < times; i++) {const picture = new Image(); picture.style.cssText = 'position:fixed;inset:0;width:100%';
    document.body.append(picture);
    await new Promise(done => {picture.onload = done; picture.src = pagePicture(canvas.parentElement).src + '&arrival=' + i;});
    if (await lacksPicture(canvas, picture)) lacking++;
    picture.remove();}
  return lacking;}"""


class ArrivingPictureWebKit(BlankPage):
    """WebKit gives an empty bitmap of a picture that has just arrived, now and then and without an error. Read as the
    page's picture it was dark all over, and the page stayed a picture, blurred when enlarged, while the document was open."""

    BROWSER_ENGINE = "webkit"
    DRAWING = SQUARE

    def test_a_picture_that_has_just_arrived_says_nothing_wrong_about_the_canvas(self):
        """The canvas shows all its picture shows, so it lacks nothing, however soon after its arrival the picture is read.
        Mutation: an empty reading taken for the picture (isEmpty in pictureCells) -> about one in six says 'lacking', fails."""
        page = self.view()
        page.wait_for_function(DRAWN)
        self.assertEqual(page.evaluate(COMPARE_ARRIVING, 40), 0)
