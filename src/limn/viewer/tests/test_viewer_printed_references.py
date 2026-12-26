"""References that a PDF only prints (docs/handbook/viewer.md §PDF 참조 미리보기).

A manuscript made with Word, Hangul or plain LaTeX says "Figure 1" without a link. The viewer reads the pages once the
reader rests, finds the caption or the number that is meant, and lays a button over the words. The fixtures are written
by search_pdf, with drawings and links of their own, in Chromium over the in-process server. The rules that find the
words, the captions and the extents have their examples in tools/tests/printed_reference.test.mjs and object_extent.test.mjs.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_printed_references.py
"""

from limn.viewer.tests.test_viewer_long_pdf import KEPT
from limn.viewer.tests.test_viewer_search import (
    DESKTOP,
    N_LONG,
    PDF_READY,
    PHONES,
    TEXT_GATE,
    FiveDocsBase,
    SearchBase,
    build_dir,
    long_pages,
    put_build,
    search_pdf,
)

from helpers import add_pin
from helpers_access import ALICE_ACTOR
from helpers_browser import settle, until

# A line of body text from one edge of the column to the other, 72 to 540: each letter of F2 is 12pt wide.
BODY = [("F2", "이 줄은 본문의 글로 단의 왼쪽 끝에서 시작해 오른쪽 끝까지 이어진다.")]


def body(top, count=3):
    """`count` lines of body text from the baseline `top` down, 18pt apart."""
    return [(72, top - 18 * i, BODY) for i in range(count)]


# Page 1 names what pages 2 and 3 hold, and a table that is nowhere.
CITING = [
    (72, 700, [("F1", "The steps are in Figure 1, and the errors of both models are in Table 1.")]),
    *body(676),
    (72, 600, [("F2", "부하는 식 (1)이고 순서는 그림 1과 같다.")]),
    (72, 576, [("F1", "Table 7 is in no page of this document.")]),
]
FIGURE = [
    *body(740, 2),
    (230, 480, [("F1", "Figure 1: The order of the steps")]),
    *body(440),
    (220, 360, [("F1", "Q = UA + G")]),
    (525, 360, [("F1", "(1)")]),
    *body(320),
]
TABLE = [
    *body(740, 2),
    (210, 660, [("F1", "Table 1: Errors of the two models")]),
    *[(x, 630 - 18 * i, [("F1", "%d.%d" % (i, x // 100))]) for i in range(4) for x in (180, 290, 400)],
    *body(520),
]
FRAME = {2: "150 500 300 180 re S 150 500 m 450 680 l S", 3: "160 646 m 450 646 l S 160 566 m 450 566 l S"}
NAMES = "links => links.map(link => link.getAttribute('aria-label'))"
# The size of the page's part a card shows, the least room round it, how many places are marked in it, and whether all of
# them are in view.
SHOWN = """panel => {const crop = panel.querySelector('.ref-crop').getBoundingClientRect(),
    card = panel.getBoundingClientRect(), head = panel.querySelector('.ref-head').getBoundingClientRect();
  const marks = [...panel.querySelectorAll('.ref-highlight')].map(mark => mark.getBoundingClientRect());
  return {width: crop.width, height: crop.height, marks: marks.length,
    clear: Math.min(crop.left - card.left, card.right - crop.right, crop.top - head.bottom, card.bottom - crop.bottom),
    marked: marks.every(mark => mark.width > 0 && mark.top >= crop.top - 1 && mark.bottom <= crop.bottom + 1)};}"""


class PrintedPages(SearchBase):
    """The three pages above as the build on screen."""

    def open(self, dev=DESKTOP, *, pages=(CITING, FIGURE, TABLE), lang="ko", links=None, drawings=None):
        """The viewer on these pages, with the reading of the whole document done."""
        pdf = search_pdf(list(pages), drawings=FRAME if drawings is None else drawings, links=links)
        self.pages_dir = put_build(self.doc, build_dir(self.doc).name, pdf, len(pages))
        page = self.view(dev, lang=lang)
        page.set_default_timeout(8000)
        self.read(page)
        return page

    def read(self, page):
        """Wait until the document on screen has been read for its references."""
        page.wait_for_function("() => {const index = INDEXES.get(VECTOR_PDF.doc); return !!index && !!index.links;}")
        settle(page)


class PrintedReferences(PrintedPages):
    """Links made from the text of a PDF that holds none."""

    def test_words_that_name_an_object_become_buttons_in_reading_order(self):
        """Each reference with one caption is a button named after the thing; one without a caption, and the caption
        itself, stay text."""
        for lang, names in (
            ("ko", ["그림 1 미리보기", "표 1 미리보기", "식 (1) 미리보기", "그림 1 미리보기"]),
            ("en", ["Preview Figure 1", "Preview Table 1", "Preview Equation (1)", "Preview Figure 1"]),
        ):
            with self.subTest(lang):
                page = self.open(lang=lang)
                self.assertEqual(page.locator("#p1 .pdf-ref").evaluate_all(NAMES), names)
                self.assertEqual(page.locator("#p2 .pdf-ref, #p3 .pdf-ref").count(), 0)

    def test_the_preview_shows_the_object_with_its_caption_marked(self):
        """The figure's card is its drawing and caption, the table's runs from its caption to its last rule, and the
        equation's is its line with the number; none shows the text around, and the title names the thing."""
        page = self.open()
        links = page.locator("#p1 .pdf-ref")
        panel = page.locator(".ref-preview.ref-object")
        # Each object's width and height in points.
        for at, title, wide, tall in (
            (0, "그림 1 · 2쪽", 300, 204),
            (1, "표 1 · 3쪽", 290, 106),
            (2, "식 (1) · 2쪽", 320, 14),
        ):
            with self.subTest(title):
                links.nth(at).click()
                panel.locator("canvas").wait_for()
                self.assertEqual(panel.locator(".ref-head span").inner_text(), title)
                got = panel.evaluate(SHOWN)
                self.assertTrue(got["marked"] and got["marks"] == 1, got)
                self.assertGreaterEqual(got["clear"], 12)
                self.assertAlmostEqual(got["width"] / got["height"], (wide + 3) / (tall + 3), delta=0.2 * wide / tall)
                page.keyboard.press("Escape")
                panel.wait_for(state="detached")

    def test_the_page_can_be_opened_from_the_object(self):
        """[쪽 보기] turns the card into the whole page, with the caption in view and marked."""
        page = self.open()
        page.locator("#p1 .pdf-ref").first.click()
        page.locator(".ref-object").get_by_role("button", name="쪽 보기").click()
        self.shows_marked_page(page)

    def shows_marked_page(self, page):
        """The open preview is a page, not a card, and its marked caption is in view."""
        panel = page.locator(".ref-preview:not(.ref-card)")
        panel.locator(".ref-highlight").first.wait_for()
        until(
            page,
            """() => {const body = document.querySelector('.ref-body').getBoundingClientRect(),
              mark = document.querySelector('.ref-highlight').getBoundingClientRect();
              return mark.top >= body.top && mark.bottom <= body.bottom;}""",
        )

    def test_a_caption_whose_object_is_not_on_its_page_shows_the_page(self):
        """The table of a caption at a page's end is on the next page: the preview guesses none and marks the caption."""
        last = [*body(740, 34), (210, 60, [("F1", "Table 1: Errors of the two models")])]
        page = self.open(pages=(CITING, FIGURE, last), drawings={2: FRAME[2]})
        page.get_by_role("button", name="표 1 미리보기").click()
        self.shows_marked_page(page)

    def test_a_name_with_two_captions_is_no_link(self):
        """Two captions fit "Table 1": there is no telling which is meant."""
        page = self.open(pages=(CITING, FIGURE, TABLE, TABLE), drawings={**FRAME, 4: FRAME[3]})
        self.assertNotIn("표 1 미리보기", page.locator("#p1 .pdf-ref").evaluate_all(NAMES))

    def test_a_link_of_the_pdf_keeps_its_place(self):
        """Where the PDF has a link over the words, only that one is there, and the order of reading holds over both
        kinds, also on one line."""
        for rect, at, words in (("160 696 206 712", 0, "Figure 1"), ("404 696 447 712", 1, "Table 1")):
            with self.subTest(rect):
                page = self.open(links={1: [(rect, 2, 72, 700)]})
                names = ["그림 1 미리보기", "표 1 미리보기", "식 (1) 미리보기", "그림 1 미리보기"]
                names[at] = words + " 참조 미리보기"  # the PDF's own link, named by what it stands on
                self.assertEqual(page.locator("#p1 .pdf-ref").evaluate_all(NAMES), names)

    def test_a_link_to_a_float_opens_the_object_its_words_name(self):
        """LaTeX's own link to a table leads to the top of its float: the preview is the table and not the page there."""
        page = self.open(links={1: [("404 696 447 712", 3, 72, 672)]})
        page.get_by_role("button", name="참조 미리보기").click()
        page.locator(".ref-preview.ref-object canvas").wait_for()
        self.assertEqual(page.locator(".ref-head span").inner_text(), "표 1 · 3쪽")

    def test_a_link_over_a_bare_number_opens_the_equation_of_that_number(self):
        """LaTeX leads a link to a point over its equation, which the equation before it can be nearer to. The number
        printed under the link says which one is meant, also where the link covers it without its brackets or word."""
        citing = [*body(740, 2), (72, 676, [("F1", "From (2) and (1) follows the sum, and the whole is (3).")])]
        numbered = [("(1)", 640), ("(2)", 616), ("(3a)", 560), ("(3b)", 536)]
        held = [
            *body(740, 3),
            *[(220, base, [("F1", "Q = UA + G")]) for _, base in numbered],
            *[(540 - 7 * len(number), base, [("F1", number)]) for number, base in numbered],
            *body(480),
        ]
        spots = {"equation.2": ("106 674 113 688", "(2)"), "equation.1": ("145 672 162 688", "(1)")}
        spots["equation.3"] = ("345 674 353 688", "(3)")
        links = [(rect, 2, 72, 575 if name == "equation.3" else 650, name) for name, (rect, _) in spots.items()]
        page = self.open(pages=(citing, held, body(740)), drawings={}, links={1: links})
        for at, (_, number) in enumerate(spots.values()):
            with self.subTest(number):
                page.locator("#p1 .pdf-ref").nth(at).click()
                page.locator(".ref-preview.ref-object canvas").wait_for()
                self.assertEqual(page.locator(".ref-head span").inner_text(), "식 %s · 2쪽" % number)
                self.assertEqual(page.locator(".ref-highlight").count(), 2 if number == "(3)" else 1)
                page.keyboard.press("Escape")
                page.locator(".ref-preview").wait_for(state="detached")

    def test_a_sentence_at_a_pages_top_takes_no_reference_from_the_caption(self):
        """A sentence that opens a page with "Table 1." looks like a caption. The form of the document's other captions
        tells them apart, for the words alone and for the PDF's own link to the table."""
        sentence = [
            (72, 740, [("F1", "Table 1. We then compare the two models on the days of the year")]),
            *body(722, 4),
        ]
        titled = [
            *body(740, 2),
            (280, 676, [("F1", "TABLE 1")]),
            (210, 658, [("F1", "Errors of the two models")]),
            *TABLE[3:],
        ]
        other = [(x, y, [("F1", "TABLE 2")] if parts == [("F1", "TABLE 1")] else parts) for x, y, parts in titled]
        pages = (CITING, FIGURE, titled, sentence, other)
        for links, name in ((None, "표 1 미리보기"), ({1: [("404 696 447 712", 3, 72, 690)]}, "참조 미리보기")):
            with self.subTest(name):
                page = self.open(pages=pages, drawings={**FRAME, 5: FRAME[3]}, links=links)
                page.get_by_role("button", name=name).click()
                page.locator(".ref-preview.ref-object canvas").wait_for()
                self.assertEqual(page.locator(".ref-head span").inner_text(), "표 1 · 3쪽")

    def test_a_link_is_led_elsewhere_only_against_a_page_that_shows_another_object(self):
        """LaTeX can give two equations one destination: the number under the link then finds its own. A line that may
        be a sentence does not turn a link away from a page whose caption could not be read."""
        sentence = [
            (72, 740, [("F1", "Table 1. We then compare the two models on the days of the year")]),
            *body(722, 4),
        ]
        number = ("120 596 180 612", 3, 72, 700)
        for pages, link, title in (
            ((CITING, FIGURE, TABLE), number, "식 (1) · 2쪽"),
            ((CITING, FIGURE, sentence), ("404 696 447 712", 2, 72, 700), "참조 미리보기 · 2쪽"),
        ):
            with self.subTest(title):
                page = self.open(pages=pages, links={1: [link]})
                page.get_by_role("button", name="참조 미리보기").click()
                page.locator(".ref-preview canvas").wait_for()
                self.assertEqual(page.locator(".ref-head span").inner_text(), title)

    def test_on_a_phone_the_letters_of_an_object_can_be_read(self):
        """A table wider than the card scrolls inside it; its letters are at least 11px tall."""
        wide = [
            *body(740, 2),
            (210, 660, [("F1", "Table 1: Errors of the two models")]),
            *[(x, 630 - 18 * i, [("F1", "%d.%d" % (i, x // 100))]) for i in range(4) for x in range(80, 530, 60)],
            *body(520),
        ]
        rules = "72 646 m 540 646 l S 72 566 m 540 566 l S"
        page = self.open(PHONES["phone 390x844"], pages=(CITING, FIGURE, wide), drawings={2: FRAME[2], 3: rules})
        page.get_by_role("button", name="표 1 미리보기").tap()
        crop = page.locator(".ref-object .ref-crop")
        crop.locator("canvas").wait_for()
        got = crop.evaluate("e => ({wide: e.scrollWidth, seen: e.clientWidth})")
        scale = page.locator(".ref-object .ref-highlight").evaluate("e => e.getBoundingClientRect().height / 14.8")
        self.assertGreaterEqual(12 * scale, 10.9, got)
        self.assertGreater(got["wide"], got["seen"])
        page.get_by_role("button", name="전체 보기").tap()
        until(page, "() => {const e = document.querySelector('.ref-crop'); return e.scrollWidth <= e.clientWidth + 1;}")

    def test_the_keyboard_opens_a_found_reference_and_comes_back_to_it(self):
        """Enter on the button opens the preview, Escape closes it with the focus on the button."""
        page = self.open()
        link = page.locator("#p1 .pdf-ref").first
        link.focus()
        page.keyboard.press("Enter")
        page.locator(".ref-object canvas").wait_for()
        self.assertEqual(link.get_attribute("aria-expanded"), "true")
        page.keyboard.press("Escape")
        page.locator(".ref-preview").wait_for(state="detached")
        self.assertTrue(link.evaluate("e => e === document.activeElement"))

    def test_a_drag_that_starts_on_a_found_reference_picks_the_text(self):
        """The button takes a press, never a drag: the letters under it are picked with those after them."""
        page = self.open()
        box = page.locator("#p1 .pdf-ref").first.bounding_box()
        middle = box["y"] + box["height"] / 2
        page.mouse.move(box["x"] + 2, middle)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] + 60, middle, steps=8)
        page.mouse.up()
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        left, _, width, _ = page.evaluate("COMPOSE.current.frac")
        sheet = page.locator("#p1").bounding_box()
        self.assertLess(sheet["x"] + left * sheet["width"], box["x"] + 4)
        self.assertGreater(width * sheet["width"], box["width"] + 40)
        self.assertEqual(page.locator(".ref-preview").count(), 0)

    def test_the_search_finds_and_marks_words_under_a_found_reference(self):
        """The buttons change neither what the search counts nor where it draws its marks."""
        page = self.open()
        self.search(page, "Figure 1")
        self.assertEqual(self.count(page), "1/2")
        self.assertEqual(page.locator("#p1 .pdf-ref").count(), 4)


class BadgeOverLink(PrintedPages):
    """A pin's number beside a link (§모바일 레이아웃): each press goes to what is drawn there."""

    PRESSED = """link => {const box = link.getBoundingClientRect(), hits = {link: 0, badge: 0, other: 0};
      const badge = document.querySelector('.mark button.mark-jump'), disc = badge.getBoundingClientRect();
      for (let i = 0; i < 20; i++) for (let j = 0; j < 8; j++) {
        const x = box.x + (i + 0.5) * box.width / 20, y = box.y + (j + 0.5) * box.height / 8;
        if (x > disc.left - 1 && x < disc.right + 1 && y > disc.top - 1 && y < disc.bottom + 1) continue; // whole pixels
        const hit = document.elementFromPoint(x, y);
        hits[hit === link ? 'link' : hit === badge ? 'badge' : 'other']++;}
      return hits;}"""

    def pinned(self, dev, left, rect="120 597 180 611"):
        """The first page with a pin whose mark starts at `left`, a share of the page's width, on the second citing line.
        The PDF has a link of its own at `rect` on that line, over "식 (1)" unless it is given."""
        page = self.open(dev, links={1: [(rect, 2, 72, 372)]})
        frac = [left, (792 - 612) / 792, 0.3, 14 / 792]
        source = str(self.doc.main)
        add_pin({"file": source, "lo": 4, "hi": 4, "page": 1, "frac": frac, "note": "Check"}, ALICE_ACTOR)
        page.evaluate("loadPins()")
        page.locator("#p1 .mark button.mark-jump").wait_for()
        settle(page)
        return page

    def presses_go_to_what_is_drawn(self, left):
        """Everywhere outside the drawn number a press on the link is the link's, and the number's middle is its own."""
        page = self.pinned(PHONES["phone 390x844"], left)
        hits = page.get_by_role("button", name="참조 미리보기").evaluate(self.PRESSED)
        self.assertGreater(hits["link"], 0, hits)
        self.assertEqual(hits["badge"] + hits["other"], 0, hits)
        badge = page.locator("#p1 .mark button.mark-jump")
        middle = """badge => {const box = badge.getBoundingClientRect();
          return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === badge;}"""
        self.assertTrue(badge.evaluate(middle))
        badge.tap()
        page.locator(".mark-review .mark-card").wait_for()
        self.assertEqual(page.locator(".ref-preview").count(), 0)

    def test_a_link_at_the_start_of_a_pinned_line_gets_its_presses(self):
        """On a phone the number's press area is 44px wide: it covered the link that the pinned line opens with."""
        self.presses_go_to_what_is_drawn(118 / 612)

    def test_a_link_before_and_after_the_number_gets_its_presses(self):
        """The mark starts inside the link, or just after it."""
        self.presses_go_to_what_is_drawn(150 / 612)

    def test_a_number_that_would_hide_a_link_moves_off_it(self):
        """LaTeX links the digits alone, and a narrow screen draws them smaller than the pin's number: the number stands
        beside them, and moves no further than it is tall."""
        page = self.pinned(PHONES["phone 320x720"], 146 / 612, "146 598 164 609")
        got = page.evaluate(
            """() => {const badge = document.querySelector('.mark button.mark-jump').getBoundingClientRect();
              return [...document.querySelectorAll('#p1 .pdf-ref')].map(link => {const box = link.getBoundingClientRect(),
                wide = Math.min(box.right, badge.right) - Math.max(box.left, badge.left),
                tall = Math.min(box.bottom, badge.bottom) - Math.max(box.top, badge.top);
                return wide > 0 && tall > 0 ? wide * tall / (box.width * box.height) : 0;});}"""
        )
        self.assertLessEqual(max(got), 0.5, got)
        moved = """() => {const mark = document.querySelector('.mark').getBoundingClientRect(),
            badge = document.querySelector('.mark button.mark-jump').getBoundingClientRect();
          return Math.max(mark.top - badge.bottom, badge.top - mark.bottom, mark.left - badge.right, badge.left - mark.right);}"""
        self.assertLessEqual(page.evaluate(moved), 15)


class ReadingInTheBackground(PrintedPages):
    """What the reading costs the reader, and when it ends."""

    def test_pages_read_for_their_references_leave_nothing_in_pdfjs(self):
        """The whole of a long document is read, and PDF.js keeps only the pages on screen."""
        self.pages_dir = put_build(self.doc, build_dir(self.doc).name, search_pdf(long_pages()), N_LONG)
        page = self.view()
        self.read(page)
        page.wait_for_function(PDF_READY)
        got = page.evaluate(KEPT)
        self.assertNotIn(N_LONG, got["drawn"])
        self.assertLessEqual(set(got["kept"]), set(got["seen"]))

    def test_no_page_is_read_while_the_viewer_draws_or_the_reader_is_active(self):
        """The reading waits for the drawing, a search and the reader's hands, also when they begin in the idle moment
        it was waiting for. The 600ms is a bounded wait for something that must not happen: a page is read some 300ms
        after the last of these."""
        page = self.open()
        page.evaluate(TEXT_GATE)
        page.evaluate("__text.all()")
        page.evaluate(
            """() => {const idle = window.requestIdleCallback.bind(window);
              window.requestIdleCallback = (go, options) => idle(deadline => {
                if (!window.__begun) {window.__begun = true; VECTOR_PDF.pumping = true;} go(deadline);}, options);
              INDEXES.delete(VECTOR_PDF.doc); SEARCH_TEXT.delete(VECTOR_PDF.doc); void indexReferences(VECTOR_PDF.doc);}"""
        )
        page.wait_for_function("window.__begun")
        page.wait_for_timeout(600)
        self.assertEqual(page.evaluate("__text.asked"), [])
        page.evaluate(
            """() => {const scroll = () => document.querySelector('#left').dispatchEvent(new Event('scroll'));
              scroll(); // before the drawing ends: a slow machine would find a moment of rest before the first tick
              window.__busy = setInterval(scroll, 50); VECTOR_PDF.pumping = false;}"""
        )
        page.wait_for_timeout(600)
        self.assertEqual(page.evaluate("__text.asked"), [])
        page.evaluate("clearInterval(__busy)")
        page.wait_for_function("!!INDEXES.get(VECTOR_PDF.doc)?.links")
        self.assertEqual(page.evaluate("__text.asked"), [1, 2, 3])

    def test_pages_the_search_has_read_are_not_read_again(self):
        """The text a search has read serves the references too: PDF.js is asked for none of it."""
        page = self.open()
        self.search(page, "Figure 1")
        page.evaluate(TEXT_GATE)
        page.evaluate("() => {INDEXES.delete(VECTOR_PDF.doc); void indexReferences(VECTOR_PDF.doc);}")
        page.wait_for_function("!!INDEXES.get(VECTOR_PDF.doc)?.links")
        self.assertEqual(page.evaluate("INDEXES.get(VECTOR_PDF.doc).links.map(page => page.links.length)"), [4, 0, 0])
        self.assertEqual(page.evaluate("__text.asked"), [])

    def test_a_document_past_the_limit_is_not_read(self):
        """Of 1001 pages none is asked for: a part of them would not tell which captions stand alone."""
        page = self.open()
        got = page.evaluate(
            """async () => {const asked = [], long = {numPages: 1001, getPage: number => {asked.push(number); return Promise.reject();}};
              const known = await indexReferences(long); return {known, asked, links: printedLinks(long, 1).links.length};}"""
        )
        self.assertEqual(got, {"known": False, "asked": [], "links": 0})

    def test_no_link_is_made_from_a_part_of_the_document(self):
        """With a page still to be read, a second caption may follow: the words stay text until all pages are known."""
        page = self.open()
        page.evaluate(TEXT_GATE)
        page.evaluate(
            """() => {document.querySelectorAll('.pg').forEach(host => releaseReferences(host));
              INDEXES.delete(VECTOR_PDF.doc); SEARCH_TEXT.delete(VECTOR_PDF.doc);}"""
        )
        page.evaluate(
            """async () => {const host = document.getElementById('p1'), first = await VECTOR_PDF.doc.getPage(1);
              void readReferences(host, VECTOR_PDF.doc, first, first.getViewport({scale: 1}));}"""
        )
        page.wait_for_function("__text.asked.includes(1)")
        page.evaluate("__text.open(1)")
        page.wait_for_function("__text.asked.includes(2)")
        page.evaluate("__text.open(2)")
        page.wait_for_function("__text.asked.includes(3)")
        self.assertEqual(page.locator("#p1 .pdf-ref").count(), 0)
        page.evaluate("__text.all()")
        page.locator("#p1 .pdf-ref").first.wait_for()


class OtherDocumentWhileReading(FiveDocsBase):
    """A document left before its pages are read."""

    def test_reading_stops_when_another_document_is_opened(self):
        """No further page of the document that was left is asked for its text."""
        page = self.view()
        page.wait_for_function("INDEXES.get(VECTOR_PDF.doc)?.links")
        page.evaluate(TEXT_GATE)
        page.evaluate(
            "() => {window.__left = VECTOR_PDF.doc; INDEXES.delete(__left); SEARCH_TEXT.delete(VECTOR_PDF.doc); void indexReferences(__left);}"
        )
        page.wait_for_function("__text.asked.length === 1")
        other = page.evaluate("DOCS.map(doc => doc.key).find(key => key !== DOC)")
        page.evaluate("key => switchDoc(key)", other)
        page.wait_for_function("VECTOR_PDF.doc !== __left")
        page.evaluate("__text.all()")
        page.wait_for_function("!INDEXES.get(__left)?.reading")
        self.assertEqual(page.evaluate("__text.asked.length"), 1)

    def test_the_pages_of_a_document_that_was_left_are_let_go(self):
        """A drawn page has a layer with its reference buttons and their listeners. A tab that stays open for days comes
        to many documents: nothing of the pages of one that it has left may stay in memory."""
        page = self.view()
        # asks for a plain value: a locator's wait keeps a handle on the node it found
        page.wait_for_function("!!document.querySelector('#p1 .ref-layer')")
        page.evaluate(
            "window.__left = [...document.querySelectorAll('.pg, .ref-layer')].map(node => new WeakRef(node))"
        )
        other = page.evaluate("DOCS.map(doc => doc.key).find(key => key !== DOC)")
        page.evaluate("key => switchDoc(key)", other)
        page.wait_for_function("!window.__left.some(node => node.deref()?.isConnected)")
        settle(page)
        page.context.new_cdp_session(page).send("HeapProfiler.collectGarbage")
        kept = "window.__left.flatMap(node => node.deref()?.className ?? [])"
        self.assertEqual(page.evaluate(kept), [])
