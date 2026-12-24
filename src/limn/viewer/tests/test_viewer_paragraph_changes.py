"""The changes of a HWP or Word document in the browser (docs/handbook/viewer.md §변경 보기, ADR-0091): each changed
paragraph as it was and as it is now, in the changes view and on a review card, on a phone and on a wide screen, in Korean
and in English.

A Word document in a real temporary repository gets four commits after the first: an edit with a paragraph put in and three
empty ones taken out, a change of the formatting alone, a file nobody can read, and one that can be read again. How the
patch pairs its paragraphs is tools/tests/paragraph_diff.test.mjs's, and the server's answers are
test_paragraph_revisions.py's.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_paragraph_changes.py
"""

import json
import subprocess
from urllib.parse import parse_qs, urlparse

from limn.runtime.documents import Doc

from helpers import add_pin, blank_png, jreq, ps
from helpers_access import ALICE, actor
from helpers_browser import VIEWPORTS, BrowserBase, settle
from helpers_office import docx

BEFORE = "본 연구는 인공지능 활용과 클라우드 운영이 성과에 미치는 영향을 자세히 탐구하고자 한다."
AFTER = "본 연구는 인공지능 활용과 클라우드 운영이 성과에 미치는 영향을 살펴본다."
ADDED = "디지털기술활용역량과 클라우드운영역량이 기업성과향상효과에 미치는 영향관계를 가설검정절차로 살펴본다."
LONG = "연구의 배경을 설명하는 긴 문단으로, 바뀌지 않았으므로 처음 일부만 보이다가 누르면 모두 보인다. " * 6 + "끝."
FIRST = ["연구 보고서", "", LONG, BEFORE, "이어지는 문단.", "", "", "", "표 앞의 문단.", "표 뒤의 문단.", "맺음말."]
EDITED = [
    "연구 보고서",
    "",
    LONG,
    AFTER,
    ADDED,
    "이어지는 문단.",
    "표 앞의 문단.",
    "표 뒤의 문단.",
    "나가는 말.",
]
WHOLE_WORDS = """() => [...document.querySelectorAll('.pd-text, .pd-same')].flatMap((box) => {
  const cut = [], walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  for (let node = walk.nextNode(); node; node = walk.nextNode())
    for (const word of node.data.matchAll(/\\S+/g)) {
      const range = document.createRange();
      range.setStart(node, word.index); range.setEnd(node, word.index + word[0].length);
      if (new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size > 1) cut.push(word[0]);
    }
  return cut;
})"""
SIDEWAYS = """() => [document.scrollingElement, ...document.querySelectorAll('#revision-body, #revision-source, #revision-diff, .card-changes')]
  .filter((box) => box && box.scrollWidth > box.clientWidth + 1).map((box) => box.id || box.className || box.tagName)"""


class ParagraphChanges(BrowserBase):
    """A Word document wd first and the LaTeX manuscript ms second, in a repository with the five commits (self.c)."""

    def setUp(self):
        """Make the documents, their blank pages and the commits first, edit, format, broken and newest."""
        super().setUp()
        src = self.main.parent
        self.word = src / "보고서.docx"
        self.word.write_bytes(docx(*FIRST))
        wd = Doc("wd", "보고서", "word", src, self.word, paths=ps.APP.C.paths)
        ms = Doc("ms", "본문", "tex", src, self.main, paths=ps.APP.C.paths)
        for each in (wd, ms):
            pages = each.dir / "pages-20260925100000"
            pages.mkdir(parents=True, exist_ok=True)
            (pages / "page-1.png").write_bytes(blank_png(1275, 1650))
            (each.dir / "pages.cur").write_text(pages.name)
        ps.APP.set_docs([wd, ms])
        self.addCleanup(ps.APP.set_docs, None)
        self.git("init", "-q", "-b", "main")
        self.c = {"first": self.commit("First version")}
        self.word.write_bytes(docx(*EDITED))
        self.c["edit"] = self.commit("Shorten the aim")
        self.word.write_bytes(docx(*EDITED, extra={"word/theme.xml": "<t/>"}))
        self.c["format"] = self.commit("Change the theme")
        self.word.write_bytes(b"not a document")
        self.c["broken"] = self.commit("Damage the file")
        self.word.write_bytes(docx(*EDITED[:-1], "나가는 말을 고쳤다."))
        self.c["newest"] = self.commit("Write it again")

    def git(self, *args):
        """Run git in the manuscript folder as Alice; its output, stripped."""
        return subprocess.check_output(
            ["git", "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args],
            cwd=self.main.parent,
            text=True,
        ).strip()

    def commit(self, subject):
        """Commit everything as subject; its full id."""
        self.git("add", "-A")
        self.git("commit", "-qm", subject)
        return self.git("rev-parse", "HEAD")

    def reviewed_pin(self, commit, lo, hi, changes=None):
        """A pin on paragraphs lo..hi with a mark on page 1, closed with commit and, when given, the paragraphs changed
        for it; its id."""
        author = actor(ALICE)
        ps.APP.people_directory.record(author)
        place = {"file": str(self.word), "page": 1, "lo": lo, "hi": hi, "note": "문장을 줄여 주세요"}
        pin = add_pin({**place, "frac": [0.2, 0.22, 0.6, 0.04]}, author, doc=ps.APP.docs[0]).record["id"]
        close = {"ref": commit[:8]}
        if changes:
            close["changes"] = [{"file": self.word.name, "lo": changes[0], "hi": changes[1]}]
        status, _, body = self.talk(jreq("POST", "/api/pins/%d/close" % pin, close))
        self.assertEqual(status, 200, body)
        return pin

    def changes(self, commit, lang="ko", screen="phone 390x844"):
        """The changes view of the Word document on one of its commits, by name."""
        page = self.open(0, lang=lang, **VIEWPORTS[screen])
        page.evaluate("setViewMode('revisions')")
        page.wait_for_function("REVISION_VIEW.rows.length > 0 && !!REVISION_VIEW.sourceCommit", timeout=15000)
        self.choose(page, commit)
        return page

    def choose(self, page, commit):
        """Show the commit of that name alone, and wait until it is drawn."""
        page.evaluate("id => showRange({mode: 'one', start: id, end: id, endSet: false})", self.c[commit])
        page.wait_for_function("id => REVISION_VIEW.sourceCommit === id", arg=self.c[commit], timeout=15000)
        settle(page)

    def comfortable(self, page):
        """Nothing on the page scrolls sideways and no word of a paragraph is cut at a line's end."""
        self.assertEqual(page.evaluate(SIDEWAYS), [])
        self.assertEqual(page.evaluate(WHOLE_WORDS), [])

    def test_a_changed_paragraph_reads_as_before_and_after(self):
        """Both versions with the changed words marked, their paragraph's number and the unchanged paragraphs beside them,
        in the interface's reading type; one under the other on a phone and side by side where the pane is wide. Nothing
        speaks of lines or offers a form these documents do not have."""
        korean = ("이전 버전 · 문단 4", "이후 버전 · 문단 4", "추가한 문단 5", "글 없는 문단 3개 삭제 · 문단 6–8", "줄")
        english = ("Before · Paragraph 4", "After · Paragraph 4", "Added paragraph 5")
        english += ("3 paragraphs without text removed · Paragraph 6–8", " line")
        for lang, screen, wide, (before, after, added, empty, never) in (
            ("ko", "phone 390x844", False, korean),
            ("en", "phone 390x844", False, english),
            ("ko", "desktop 1440x900", True, korean),
        ):
            with self.subTest(lang=lang, screen=screen):
                page = self.changes("edit", lang, screen)
                if wide:
                    page.evaluate("setSide(false)")
                    settle(page)
                view = page.locator("#revision-diff")
                pair = view.locator(".review-change-pair").first
                self.assertEqual(pair.locator("strong").all_inner_texts(), [before, after])
                self.assertEqual(pair.locator(".pd-text").all_text_contents(), [BEFORE, AFTER])
                self.assertEqual(pair.locator("mark").all_text_contents(), ["자세히 탐구하고자 한다", "살펴본다"])
                heads = view.locator("strong").all_inner_texts()
                self.assertIn(added, heads)
                self.assertEqual(view.locator(".pd-empty").all_inner_texts(), [empty])
                text = view.inner_text()
                self.assertNotIn(never, text)
                self.assertNotIn("@@", text)
                self.assertNotIn("diff --git", text)
                look = pair.locator(".pd-text").first.evaluate(
                    "e => [getComputedStyle(e).fontFamily === getComputedStyle(document.body).fontFamily,"
                    " parseFloat(getComputedStyle(e).fontSize) >= 14]"
                )
                self.assertEqual(look, [True, True])
                old, new = (pair.locator(".pd-line").nth(at).bounding_box() for at in (0, 1))
                if wide:
                    self.assertLessEqual(old["x"] + old["width"], new["x"])
                    self.assertEqual(old["y"], new["y"])
                else:
                    self.assertLessEqual(old["y"] + old["height"], new["y"])
                self.assertFalse(page.is_visible(".revision-formats"))
                self.comfortable(page)
                page.context.close()

    def test_a_paragraph_that_was_split_reads_as_one_change(self):
        """A paragraph shortened to its first sentence, the rest of it in a paragraph of its own: what it was, then its two
        parts, with only the words that went and came marked, one under the other on a phone; on a wide screen the parts
        stand together beside what they were."""
        aim, claims = "연구의 목적은 두 가지이다.", "가설 세 개를 세우고 기업 자료로 하나씩 검증하며 한계도 적는다."
        self.word.write_bytes(docx(*EDITED[:-1], "연구의 목적은 두 가지이다. 그래서 " + claims))
        self.commit("Say the aim")
        self.word.write_bytes(docx(*EDITED[:-1], aim, claims))
        self.c["split"] = self.commit("Split the aim")
        for screen, wide in (("phone 390x844", False), ("desktop 1440x900", True)):
            with self.subTest(screen=screen):
                page = self.changes("split", screen=screen)
                if wide:
                    page.evaluate("setSide(false)")
                    settle(page)
                pair = page.locator("#revision-diff .review-change-pair")
                self.assertEqual(pair.count(), 1)
                heads = ["이전 버전 · 문단 9", "이후 버전 · 문단 9", "이후 버전 · 문단 10"]
                self.assertEqual(pair.locator("strong").all_inner_texts(), heads)
                self.assertEqual(pair.locator("mark").all_text_contents(), ["그래서 "])
                old, *parts = (pair.locator(".pd-line").nth(at).bounding_box() for at in range(3))
                self.assertLess(parts[0]["y"] + parts[0]["height"], parts[1]["y"] + 1)
                self.assertEqual(parts[0]["x"], parts[1]["x"])
                if wide:
                    self.assertLessEqual(old["x"] + old["width"], parts[0]["x"])
                    self.assertEqual(old["y"], parts[0]["y"])
                else:
                    self.assertLessEqual(old["y"] + old["height"], parts[0]["y"])
                self.comfortable(page)
                page.context.close()

    def test_unchanged_paragraphs_are_quiet_and_a_long_one_unfolds(self):
        """The paragraph before a change stands beside it in the quieter colour, its first lines only until it is pressed;
        paragraphs further away and empty ones are not there."""
        page = self.changes("edit")
        view = page.locator("#revision-diff")
        beside = view.locator(".pd-same")
        self.assertEqual(
            [text.split(" ")[1] for text in beside.all_text_contents()],
            ["3", "6", "7", "8"],
        )
        colours = "e => getComputedStyle(e).color"
        self.assertNotEqual(beside.first.evaluate(colours), view.locator(".pd-text").first.evaluate(colours))
        long = beside.first
        folded = long.bounding_box()["height"]
        self.assertLess(folded, 80)
        long.locator("summary").click(timeout=5000)
        settle(page)
        self.assertGreater(long.bounding_box()["height"], folded * 2)
        self.comfortable(page)

    def test_a_commit_without_words_to_compare_says_why(self):
        """A change of the formatting alone, and a version that cannot be read on either side, are one sentence each in
        the reader's language, and no empty view."""
        for lang, only_format, unread_after, unread_before in (
            ("ko", "글은 그대로이고", "이후 버전을 읽지 못해", "이전 버전을 읽지 못해"),
            (
                "en",
                "The words are the same.",
                "The version after could not be read",
                "The version before could not be read",
            ),
        ):
            with self.subTest(lang=lang):
                page = self.changes("format", lang)
                note = page.locator("#revision-diff .pd-note")
                for commit, says in (("format", only_format), ("broken", unread_after), ("newest", unread_before)):
                    self.choose(page, commit)
                    self.assertEqual(note.count(), 1)
                    self.assertIn(says, note.inner_text())
                    self.comfortable(page)
                page.context.close()

    def test_a_card_and_the_changes_view_show_only_the_pins_paragraphs(self):
        """[변경 보기] on the card of a pin closed with its paragraphs shows those before and after; the detailed comparison
        opens on them alone with the pin's paragraph ringed, says how the rest was left out, and unfolds the rest."""
        pin = self.reviewed_pin(self.c["edit"], 4, 4, (4, 5))
        for screen in ("phone 390x844", "desktop 1440x900"):
            with self.subTest(screen=screen):
                page = self.open(0, **VIEWPORTS[screen])
                page.evaluate("setSide(true); selectSection('review'); drawPins()")
                settle(page)
                card = page.locator('#review-pins .pin[data-id="%d"]' % pin)
                if screen.startswith("phone"):
                    card.locator(".sum").click(timeout=5000)
                    settle(page)
                card.locator("[data-act=card-change]").click(timeout=5000)
                card.locator(".review-change-detail").wait_for(timeout=10000)
                heads = ["이전 버전 · 문단 4", "이후 버전 · 문단 4", "추가한 문단 5"]
                self.assertEqual(card.locator(".card-changes strong").all_inner_texts(), heads)
                self.assertEqual(card.locator("mark").all_text_contents(), ["자세히 탐구하고자 한다", "살펴본다"])
                self.assertNotIn("나가는 말", card.locator(".card-changes").inner_text())
                self.comfortable(page)
                card.locator(".review-change-detail").click(timeout=5000)
                page.wait_for_selector("#revision-diff .rd-pin", timeout=15000)
                view = page.locator("#revision-diff")
                self.assertEqual(view.locator("strong").all_inner_texts(), heads)
                self.assertEqual(view.locator(".rd-pin .pd-text").all_text_contents(), [AFTER])
                guide = page.locator("#revision-pin").inner_text()
                self.assertIn("문단", guide)
                self.assertNotIn("줄", guide.replace("문장을 줄여 주세요", ""))
                page.click("#revision-other-toggle", timeout=5000)
                self.assertIn("나가는 말.", page.locator("#revision-other .pd-text").all_text_contents())
                self.comfortable(page)
                page.context.close()

    def test_a_pin_found_by_its_place_says_so_and_one_without_words_says_why(self):
        """In a mark's note, the change of a pin closed without its paragraphs is found by the pin's place and is called a
        guess; a pin closed with a commit of formatting alone says that the words are the same."""
        for pin, says in (
            (self.reviewed_pin(self.c["edit"], 4, 4), "핀 자리로 추정"),
            (self.reviewed_pin(self.c["format"], 5, 5, (5, 5)), "글은 그대로이고"),
        ):
            with self.subTest(says=says):
                page = self.open(0)
                page.evaluate(
                    "id => {const at = document.querySelector('.mark-jump[data-id=\"' + id + '\"]'); at.click();}", pin
                )
                page.click(".mark-change", timeout=5000)
                page.wait_for_selector(".review-change-detail", timeout=10000)
                self.assertIn(says, page.inner_text(".mark-changes"))
                page.context.close()

    def test_a_changed_paragraph_leads_to_its_place_on_the_pages(self):
        """Only the newest commit offers the way, since the pages are its own. It opens the manuscript with the paragraph's
        box flashing; when the paragraph has changed since, the view stays and says that the place was not found."""
        self.word.write_bytes(docx(*EDITED[:-1], "나가는 말을 다시 고쳤다."))
        self.c["last"] = self.commit("Correct the end")
        page = self.changes("edit")
        self.assertEqual(page.locator("[data-act=paragraph-place]").count(), 0)
        self.choose(page, "last")
        asked = []

        def snippet(route):
            """The server's answer, with a box for the paragraph where a drawn PDF would have one."""
            asked.append(parse_qs(urlparse(route.request.url).query))
            answer = self.answer(route.request)
            body = json.loads(answer["body"])
            for level in body["levels"]:
                level["boxes"] = [{"page": 1, "frac": [0.2, 0.4, 0.6, 0.03]}]
            route.fulfill(**{**answer, "body": json.dumps(body)})

        page.route("**/api/snippet*", snippet)
        self.word.write_bytes(docx(*EDITED[:-1], "그사이에 바뀐 글."))
        page.click("[data-act=paragraph-place]", timeout=5000)
        page.wait_for_function("document.body.innerText.includes('이 문단의 자리를 찾지 못했습니다')", timeout=5000)
        self.assertTrue(page.evaluate("document.body.classList.contains('revision-open')"))
        self.word.write_bytes(docx(*EDITED[:-1], "나가는 말을 다시 고쳤다."))
        page.click("[data-act=paragraph-place]", timeout=5000)
        page.wait_for_selector("[data-pair-flash]", state="attached", timeout=5000)
        self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        self.assertEqual({(ask["lo"][0], ask["hi"][0]) for ask in asked}, {("9", "9")})

    def test_another_document_gets_its_own_forms_back(self):
        """The LaTeX document opened after the Word one offers its comparison PDF and its numbered lines."""
        self.main.write_text(
            self.main.read_text(encoding="utf-8").replace("Line 5 of", "Line five of"), encoding="utf-8"
        )
        self.commit("Spell a number")
        page = self.changes("edit", screen="desktop 1440x900")
        self.assertFalse(page.is_visible(".revision-formats"))
        page.click("#doc-links [data-doc=ms]")
        page.wait_for_function("DOC === 'ms' && REVISION_VIEW.rows.length > 0", timeout=15000)
        page.click("#revision-source-tab", timeout=5000)
        page.wait_for_selector("#revision-diff .rd-line.rd-add", timeout=15000)
        self.assertEqual(page.locator(".pd-line").count(), 0)
        self.assertFalse(page.evaluate("document.querySelector('#revision-diff').classList.contains('pd')"))
