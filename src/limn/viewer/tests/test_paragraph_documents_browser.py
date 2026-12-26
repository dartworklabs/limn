"""A HWP or Word document in the viewer: paragraphs where other manuscripts say lines, and the changes of its paragraphs.

The page is a blank one and the drag's answer is given, so no drawing tool is needed; the file and the server are real.

Run: uv run pytest -q src/limn/viewer/tests/test_paragraph_documents_browser.py
"""

from limn.builds.document_store import cur_pages
from limn.runtime.documents import Doc

from helpers import blank_png, ps
from helpers_browser import BrowserBase
from helpers_office import docx, hwpx

TEXTS = ["문단 %d" % n for n in range(1, 13)]


class ParagraphDocument(BrowserBase):
    """A document of twelve paragraphs beside the LaTeX manuscript."""

    def view(self, name, lang="ko"):
        """The viewer on document `name`, with a drag's answer for its paragraphs 5 to 6."""
        src = self.main.parent
        file = src / name
        file.write_bytes(docx(*TEXTS) if name.endswith(".docx") else hwpx(TEXTS))
        kind = "word" if name.endswith(".docx") else "hwp"
        doc = Doc("rp", "보고서", kind, src, file, paths=ps.APP.C.paths)
        tex = Doc("ms", "본문", "tex", src, self.main, paths=ps.APP.C.paths)
        for each in (doc, tex):
            pages = each.dir / "pages-20260925100000"
            pages.mkdir(parents=True, exist_ok=True)
            (pages / "page-1.png").write_bytes(blank_png(1275, 1650))
            (each.dir / "pages.cur").write_text(pages.name)
        ps.APP.set_docs([doc, tex])
        self.addCleanup(ps.APP.set_docs, None)
        lines = [{"n": n, "t": TEXTS[n - 1], "in": n in (5, 6)} for n in range(3, 9)]
        rung = {"key": "lines", "lo": 5, "hi": 6, "kind": "lines", "label": "드래그한 줄", "label_short": "드래그한 줄"}
        self.PICK = {
            "file": str(file), "name": name, "lo": 5, "hi": 6, "raw_lo": 5, "raw_hi": 6, "kind": "lines", "via": kind,
            "score": None, "n_lines": len(TEXTS), "snippet": lines, "quote": "문단 5", "levels": [rung],
            "default_level": 0, "pdf_build": cur_pages(doc).name,
        }  # fmt: skip
        return self.open(0, lang=lang)

    def test_the_panel_speaks_of_paragraphs(self):
        """The range line counts paragraphs, in both languages and for both kinds; the word for line is nowhere."""
        for name, lang, says, never in (
            ("보고서.hwpx", "ko", "2문단", "2줄"),
            ("보고서.docx", "ko", "2문단", "2줄"),
            ("보고서.docx", "en", "2 paragraphs", "2 lines"),
        ):
            with self.subTest(name=name, lang=lang):
                page = self.view(name, lang)
                self.open_composer(page)
                text = page.locator("#composer").inner_text()
                self.assertIn(says, text)
                self.assertNotIn(never, text)

    def test_the_note_by_a_selection_names_the_chosen_paragraph(self):
        """The place in the note box says a paragraph was picked, never a line."""
        page = self.view("보고서.docx")
        box = page.locator("#p1").bounding_box()
        page.mouse.move(box["x"] + 100, box["y"] + 100)
        page.mouse.down()
        page.mouse.move(box["x"] + 300, box["y"] + 140, steps=4)
        page.mouse.up()
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking")
        page.evaluate("Object.assign(COMPOSE.current,{scope:'raw',levels:[]});drawSelectionPopover()")
        self.assertRegex(page.locator("#sel-pop .sp-loc").text_content(), r"^1쪽 · 문단 보고서\.docx L\d")

    def test_the_changes_view_says_what_a_text_document_says_outside_git(self):
        """The tab is there, and a folder without a history is told in one sentence."""
        page = self.view("보고서.hwpx")
        page.click("#view-revisions")
        page.wait_for_function(
            "document.querySelector('#revision-list').innerText.includes('Git 변경사항을 볼 수 없습니다')"
        )
        self.assertEqual(page.locator("#revision-commits .rc-row").count(), 0)
