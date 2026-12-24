"""What a redraw leaves in the reader's hands - the note beside the chosen lines, the keyboard's focus on a pin's badge and
its undo - and that a pin link followed in an open tab reaches its pin.

The marks and a Markdown document are drawn anew by things the reader did not do: a poll that finds another person's pin,
an agent's edit of the source. The elements are new ones then, so whatever was tied to an old element has to be given to
the new one."""

from limn.viewer.tests.test_viewer_markdown import MarkdownBase, fixture_line

from helpers import add_pin, ps
from helpers_access import ALICE, actor
from helpers_browser import BrowserBase, settle

PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
DESKTOP = {"viewport": {"width": 1440, "height": 900}}
# The note popover's box and text, and the box of the first line marked as chosen (null: none).
NOTE_AT = """() => {
  const box = e => {const r = e.getBoundingClientRect(); return [r.x, r.y, r.right, r.bottom].map(Math.round);};
  const note = document.getElementById('sel-pop'), chosen = document.querySelector('#md .md-sel');
  return {open: !note.hidden, note: box(note), chosen: chosen && box(chosen), text: note.querySelector('textarea').value};
}"""
# What the focus is on: the action of the focused control and the pin it belongs to.
FOCUS = """() => {const e = document.activeElement, mark = e.closest('[data-pin]');
  return [e.dataset.act || e.tagName, e.dataset.id || (mark && mark.dataset.pin) || null];}"""


class RedrawBase(MarkdownBase):
    """The Markdown document changed by another hand while the reader is at work on it."""

    def edited(self, page, text):
        """The source is text now, and the drawing of it is on screen."""
        page.evaluate("document.getElementById('md').dataset.old='1'")
        self.write(text)
        page.evaluate("pollLight()")
        page.wait_for_function("!document.querySelector('#md').dataset.old", timeout=9000)
        settle(page)


class NoteStaysByItsLines(RedrawBase):
    """The note popover on a phone while the document it is written on is drawn again. It went to the pages' top left
    corner, since the line element it stood by was off the page and measured 0,0."""

    def noting(self):
        """A phone with a line tapped and a note begun beside it."""
        page = self.open_md(**PHONE)
        at = self.line_el(page, fixture_line("문단 둘째 줄"))
        at.scroll_into_view_if_needed()
        at.tap()
        page.wait_for_function("isSelectionPopoverOpen()", timeout=5000)
        page.fill("#sel-pop textarea", "쓰던 메모")
        settle(page)
        return page

    def test_the_note_stays_by_the_chosen_lines_of_the_new_drawing(self):
        """A paragraph is added at the end: the chosen lines are drawn where they were, and the note is where it was. A
        paragraph added above moves the lines down: the note goes down with them."""
        page = self.noting()
        was = page.evaluate(NOTE_AT)
        self.edited(page, self.md.read_text(encoding="utf-8") + "\n덧붙인 문단이다.\n")
        self.assertEqual(page.evaluate(NOTE_AT), was)
        self.edited(
            page, self.md.read_text(encoding="utf-8").replace("# 시험 문서\n", "# 시험 문서\n\n새 문단이다.\n", 1)
        )
        got = page.evaluate(NOTE_AT)
        down = got["chosen"][1] - was["chosen"][1]
        self.assertGreater(down, 0)
        self.assertEqual(got["note"][1] - was["note"][1], down)
        self.assertEqual(got["text"], "쓰던 메모")

    def test_the_note_stays_where_it_is_when_the_chosen_text_is_gone(self):
        """The chosen lines were rewritten, so the new drawing has none of them: the note is still open where it was, also
        after the window has changed. Leaving the document closes it."""
        page = self.noting()
        was = page.evaluate(NOTE_AT)
        text = self.md.read_text(encoding="utf-8")
        for line in ("문단 첫 줄이다.", "문단 둘째 줄에 **굵은 글**과 `코드`가 있다.", "문단 셋째 줄."):
            text = text.replace(line, "아주 다른 말로 고쳤다.")
        self.edited(page, text)
        for _ in range(2):
            got = page.evaluate(NOTE_AT)
            self.assertIsNone(got["chosen"])
            self.assertEqual((got["open"], got["note"], got["text"]), (True, was["note"], "쓰던 메모"))
            page.evaluate("dispatchEvent(new Event('resize'))")
            settle(page)
        page.evaluate("switchDoc('ms')")
        settle(page)
        self.assertFalse(page.evaluate(NOTE_AT)["open"])


class FocusStaysOnTheBadge(RedrawBase):
    """The keyboard's focus on a pin's number in the document's gutter."""

    def test_the_focus_stays_on_the_badge(self):
        """The marks drawn anew, and the document drawn anew: the focus is on the same pin's new badge."""
        pins = [self.save_via_api(fixture_line(text), fixture_line(text)) for text in ("첫째 항목", "둘째 항목")]
        page = self.open_md(2, **DESKTOP)
        page.focus("#md [data-act=mark-jump][data-id='%d']" % pins[1])
        want = ["mark-jump", str(pins[1])]
        page.evaluate("loadPins()")
        settle(page)
        page.evaluate("drawPinMarks()")
        self.assertEqual(page.evaluate(FOCUS), want)
        self.edited(page, self.md.read_text(encoding="utf-8") + "\n덧붙인 문단이다.\n")
        self.assertEqual(page.evaluate(FOCUS), want)


class FocusStaysOnThePdfMark(BrowserBase):
    """The keyboard's focus on a PDF page's mark - its number, or the undo of the save that made it - while the marks are
    drawn again. It fell to the page, and the next Tab began at the top."""

    def pin(self, line):
        """An open pin on line of the manuscript, with a place on page 1."""
        return add_pin(
            {
                "file": str(ps.APP.C.main),
                "name": "main.tex",
                "lo": line,
                "hi": line,
                "kind": "lines",
                "page": 1,
                "frac": [0.1, 0.1 * line, 0.5, 0.05],
                "note": "메모 %d" % line,
            },
            actor(ALICE),
        ).record["id"]

    def test_the_focus_stays_on_the_number(self):
        """Another person's pin arrives: the focus is on the same number. Once that pin is gone the focus is let go."""
        first = self.pin(1)
        page = self.open(1, **DESKTOP)
        page.focus(".mark [data-act=mark-jump]")
        self.pin(3)
        page.evaluate("loadPins()")
        page.wait_for_function("document.querySelectorAll('.mark').length===2", timeout=5000)
        self.assertEqual(page.evaluate(FOCUS), ["mark-jump", str(first)])
        page.evaluate("()=>{PINS.splice(0, 1); marks();}")
        self.assertEqual(page.evaluate(FOCUS)[0], "BODY")

    def test_the_focus_stays_when_the_pages_are_laid_out_anew(self):
        """A build with another number of pages makes every page box anew: the focus is on the same pin's new number, or
        on its undo."""
        pid = self.pin(1)
        page = self.open(1, **DESKTOP)
        page.evaluate(
            "id=>undoNote(NOTICE_PLACE.CHIP, `핀 #${id} 저장`, {label: '되돌리기', fn: () => {}},"
            " {pin: id, label: `핀 #${id}`})",
            pid,
        )
        page.wait_for_selector(".mark .nt-chip [data-act=notice-act]", timeout=5000)
        for control in ("mark-jump", "notice-act"):
            with self.subTest(control=control):
                page.focus(".mark [data-act=%s]" % control)
                page.evaluate("()=>{document.querySelector('.mark').dataset.old='1'; buildDoc();}")
                self.assertEqual(page.locator(".mark[data-old]").count(), 0)
                self.assertEqual(page.evaluate(FOCUS), [control, str(pid)])

    def test_the_focus_stays_on_the_undo(self):
        """[되돌리기] of a save keeps the focus through a redraw, and Enter then takes the pin back."""
        pid = self.pin(1)
        page = self.open(1, **DESKTOP)
        page.evaluate(
            "id=>{window.__undone=0; undoNote(NOTICE_PLACE.CHIP, `핀 #${id} 저장`,"
            " {label: '되돌리기', fn: () => {window.__undone++;}}, {pin: id, label: `핀 #${id}`});}",
            pid,
        )
        page.wait_for_selector(".mark .nt-chip [data-act=notice-act]", timeout=5000)
        page.focus(".mark .nt-chip [data-act=notice-act]")
        self.pin(3)
        page.evaluate("loadPins()")
        page.wait_for_function("document.querySelectorAll('.mark').length===2", timeout=5000)
        self.assertEqual(page.evaluate(FOCUS), ["notice-act", str(pid)])
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("window.__undone"), 1)

    def test_the_focus_goes_along_when_the_pin_moves_to_another_page(self):
        """The new build has one page fewer and the pin's text is on the page before: the pages are laid out before the
        pins' new places are read, and the focus is on the pin's number once they are."""
        pid = self.pin(1)
        page = self.open(1, **DESKTOP)
        page.evaluate(
            """id=>{setMeta({...META, pages: [META.pages[0], META.pages[0]]});
              PINS.find(p => p.id === id).page = 2; buildDoc();}""",
            pid,
        )
        self.assertEqual(page.locator("#p2 .mark").count(), 1)
        page.focus("#p2 .mark [data-act=mark-jump]")
        page.evaluate("async()=>{await refreshDoc({...META, pages: [META.pages[0]]});}")
        self.assertEqual(page.locator("#p1 .mark").count(), 1)
        self.assertEqual(page.evaluate(FOCUS), ["mark-jump", str(pid)])


class LinkInAnOpenTab(MarkdownBase):
    """A link to a pin (#doc=<key>&pin=<n>) followed in a tab that is already open: the address changes and nothing is
    loaded. With the pin's document already read by this tab, the switch wrote the address without the pin before the
    link was read: the tab showed the document's top and no card."""

    LINE = 3 + 2 * 99

    def follow(self, page, pid):
        """The link followed, until its pin's card is open and the page is at rest."""
        page.evaluate("p=>{location.hash='#doc=nt&pin='+p}", pid)
        page.wait_for_function("p=>DOC==='nt'&&OPEN_CARDS.has(p)", arg=pid, timeout=8000)
        settle(page)

    def test_the_link_goes_to_the_line_and_opens_the_card(self):
        """On the pin's own document, on another one, and on another one before the pin's was ever read; by mouse and by
        touch. The address keeps the document and drops the pin."""
        self.write("# 처음\n\n" + "\n\n".join("%d번째 문단이다." % i for i in range(1, 120)) + "\n")
        pid = self.save_via_api(self.LINE, self.LINE)
        for name, device in (("desktop", DESKTOP), ("phone", PHONE)):
            for start in ("same", "read", "unread"):
                with self.subTest(screen=name, start=start):
                    page = self.open_md(1, **device)
                    if start != "same":
                        page.evaluate("switchDoc('ms')")
                        settle(page)
                    if start == "unread":
                        page.evaluate("META_BY.delete('nt')")
                    self.follow(page, pid)
                    self.assertEqual(page.evaluate("location.hash"), "#doc=nt")
                    self.assertTrue(page.evaluate("SIDE_OPEN"))
                    # The card opens before a document just switched to is drawn, and the page goes to the line once it is.
                    in_upper_half = (
                        "([n, height])=>{const line=document.querySelector(`#md [data-line='${n}']`);"
                        " const top=line&&line.getBoundingClientRect().top; return top>0&&top<height/2;}"
                    )
                    where = [self.LINE, device["viewport"]["height"]]
                    page.wait_for_function(in_upper_half, arg=where, timeout=20000)
                    settle(page)
                    self.assertTrue(page.evaluate(in_upper_half, where))

    def test_a_link_that_also_names_a_side_document_reaches_its_pin(self):
        """#doc=nt&side=ms&pin=<n>: the side pane opens on its document, and the pin's card opens as well."""
        pid = self.save_via_api(fixture_line("첫째 항목"), fixture_line("첫째 항목"))
        page = self.open_md(1, **DESKTOP)
        page.evaluate("p=>{location.hash='#doc=nt&side=ms&pin='+p}", pid)
        page.wait_for_function("p=>OPEN_CARDS.has(p)", arg=pid, timeout=8000)
        settle(page)
        self.assertEqual(page.evaluate("[SPLIT.open, SPLIT.doc, location.hash]"), [True, "ms", "#doc=nt&side=ms"])

    def test_a_link_reaches_its_pin_while_a_phone_sheet_is_open(self):
        """Without CloseWatcher the open sheet is a history entry, and a link's new entry is no step back: the pin's card
        opens, and the back gesture then closes the sheet and stays on the document."""
        pid = self.save_via_api(fixture_line("첫째 항목"), fixture_line("첫째 항목"))
        page = self.open_md(1, init="delete window.CloseWatcher;", **PHONE)
        page.evaluate("setSide(true)")
        settle(page)
        self.assertEqual(page.evaluate("history.state && history.state.limnLayer"), 1)
        self.follow(page, pid)
        self.assertEqual(page.evaluate("[location.hash, SIDE_OPEN]"), ["#doc=nt", True])
        page.evaluate("history.back()")
        page.wait_for_function("!SIDE_OPEN", timeout=5000)
        settle(page)
        self.assertEqual(page.evaluate("[location.hash, DOC]"), ["#doc=nt", "nt"])

    def test_the_address_names_what_is_on_screen_after_a_link(self):
        """A link that names no document, an unknown one or an unknown side document: the address is put right."""
        pid = self.save_via_api(fixture_line("첫째 항목"), fixture_line("첫째 항목"))
        page = self.open_md(1, **DESKTOP)
        for link, want in (
            ("#doc=nt&side=zz", "#doc=nt"),
            ("#doc=zz", "#doc=nt"),
            ("#side=ms", "#doc=nt&side=ms"),
        ):
            with self.subTest(link=link):
                page.evaluate("()=>OPEN_CARDS.clear()")
                page.evaluate("a=>{location.hash=a}", "%s&pin=%d" % (link, pid))
                page.wait_for_function("p=>OPEN_CARDS.has(p)", arg=pid, timeout=8000)
                settle(page)
                self.assertEqual(page.evaluate("location.hash"), want)

    def test_a_link_to_a_document_alone_still_opens_it(self):
        """An address with no pin, and one whose pin is 0, open the document as before."""
        page = self.open_md(**DESKTOP)
        for address, doc in (("#doc=ms", "ms"), ("#doc=nt&pin=0", "nt")):
            page.evaluate("a=>{location.hash=a}", address)
            page.wait_for_function("d=>DOC===d", arg=doc, timeout=8000)
