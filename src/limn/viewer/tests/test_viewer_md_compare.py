"""The rendered compare of a Markdown document in the browser ([그린 비교], docs/handbook/viewer.md §변경 보기, ADR-0031):
both sides of a commit or a range drawn and compared block by block in one column, never sideways; a pin's [변경 보기] on
its source diff with [그린 비교] beside it, where the pin's blocks are ringed.

A Markdown note in a real temporary repository gets four commits after the first: a paragraph rewritten, a list item and
a table row added with a cell changed, the picture changed, and a section moved to the top. The pure rules (pairs, moves)
are test_md_compare.py's.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_md_compare.py
"""

import json
import subprocess
import time

from limn.administration import serve_documents as startup_documents
from limn.platform.text import split_lines

from helpers import blank_png, ps, req
from helpers_browser import BrowserBase, settle, until
from helpers_figure import BUILD1, viewer_build

INTRO = "이 노트는 부하 예측 모델을 새 건물로 옮길 때 무엇을 먼저 확인할지 정리한다."
INTRO2 = "이 노트는 부하 예측 모델을 새 건물로 옮길 때 먼저 확인할 것을 정리한다."
TERMS = "## 부록: 용어\n\n**체크포인트**는 대상 데이터가 한 달 늘 때마다 다시 학습한 모델이다.\n"
BODY = (
    "## 방법\n\n- Reference — 대상만으로 학습\n- 전이 — 원본으로 사전학습\n{item}\n\n"
    "| 조건 | 미세조정 |\n| --- | --- |\n| Reference | 대상 전체 |\n| 전이 | {cell} |\n{row}\n\n"
    "![구조도](figs/{pic}.png)\n\n## 결과\n\n전이의 이득은 대상 데이터가 늘면서 줄어든다.\n"
)


def note(intro, item="", cell="대상 누적", row="", pic="v1", moved=False):
    """The note: its title and intro, the method (list, table, picture) and the results, with the terms at the end or,
    moved, before the method."""
    body = BODY.format(item=item, cell=cell, row=row, pic=pic)
    return "# 노트\n\n" + intro + "\n\n" + (TERMS + "\n" + body if moved else body + "\n" + TERMS)


DRAWN = "typeof MARKDOWN_VIEW!=='undefined'&&MARKDOWN_VIEW.shown===DOC&&!!document.querySelector('#md')&&!MARKDOWN_JOB"
COMPARED = "REVISION_VIEW.format===DIFF_FORMAT.RENDERED&&!!document.querySelector('#revision-rendered .mdc-frame')&&RENDERED_COMPARE.key===revisionKey()"
SOURCED = (
    "REVISION_VIEW.format===DIFF_FORMAT.SOURCE&&REVISION_VIEW.sourceCommit===revisionKey()&&!!REVISION_VIEW.target"
)


class CompareBase(BrowserBase):
    """A Markdown document nt (notes/note.md) first and the LaTeX manuscript ms second, in a repository with the five
    commits (self.c, oldest first)."""

    def setUp(self):
        super().setUp()
        self.src = self.main.parent
        (self.src / "figs").mkdir()
        (self.src / "figs/v1.png").write_bytes(blank_png(40, 20))
        (self.src / "figs/v2.png").write_bytes(blank_png(60, 20))
        self.md = self.src / "note.md"
        self.md.write_text(note(INTRO), encoding="utf-8")
        docs = startup_documents.make_docs(["nt=노트:note.md", "ms=본문:main.tex"], self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        viewer_build(docs[1], BUILD1)
        self.git("init", "-q")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.c = [self.commit("first")]
        steps = [
            dict(intro=INTRO2),
            dict(
                intro=INTRO2,
                item="- 유사도 가중 — 월 단위 가중",
                cell="대상 최근 2개월",
                row="| 유사도 가중 | 대상 누적 + 가중 |",
            ),
            dict(
                intro=INTRO2,
                item="- 유사도 가중 — 월 단위 가중",
                cell="대상 최근 2개월",
                row="| 유사도 가중 | 대상 누적 + 가중 |",
                pic="v2",
            ),
            dict(
                intro=INTRO2,
                item="- 유사도 가중 — 월 단위 가중",
                cell="대상 최근 2개월",
                row="| 유사도 가중 | 대상 누적 + 가중 |",
                pic="v2",
                moved=True,
            ),
        ]
        for i, kw in enumerate(steps):
            self.md.write_text(note(**kw), encoding="utf-8")
            self.c.append(self.commit("step %d" % (i + 1)))

    def git(self, *args):
        """A fixture git command in the manuscript folder; its stdout, stripped."""
        return subprocess.run(
            ["git", "-C", str(self.src), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, subject):
        """Commit everything as subject; its full id."""
        self.git("add", "-A")
        self.git("commit", "-qm", subject)
        return self.git("rev-parse", "HEAD")

    def open_compare(self, **kw):
        """The viewer on the Markdown document, its changes view open on the newest commit's rendered compare."""
        page = self.open(0, **kw)
        until(page, DRAWN, 20)
        settle(page)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(page, COMPARED, 15)
        settle(page)
        return page

    def show(self, page, commit, base=""):
        """The rendered compare of commit (from base), once it is drawn."""
        page.evaluate("showRevision(%s,DIFF_FORMAT.RENDERED,%s)" % (json.dumps(commit), json.dumps(base)))
        until(page, COMPARED, 15)
        settle(page)

    def pin_on(self, lo, hi, commit):
        """A pin on lines lo..hi of the note, closed with commit as its reference and those lines as its change; its id."""
        body = json.dumps({"doc": "nt", "file": str(self.md), "lo": lo, "hi": hi, "note": "n"}).encode()
        code, _, out = self.talk(req("POST", "/api/pin", body, {"Content-Type": "application/json"}))
        self.assertEqual(code, 200, out)
        pid = json.loads(out)["id"]
        close = json.dumps({"ref": "(%s)" % commit[:7], "changes": [{"file": "note.md", "lo": lo, "hi": hi}]}).encode()
        code, _, out = self.talk(req("POST", "/api/pins/%d/close" % pid, close, {"Content-Type": "application/json"}))
        self.assertEqual(code, 200, out)
        return pid

    def pin_view(self, pid, **kw):
        """The viewer on the note with pin pid's [변경 보기] open: its source diff (ADR-0031 D6, C), loaded."""
        page = self.open(0, **kw)
        until(page, DRAWN, 20)
        until(page, "REVIEW_ALL.some(p=>p.id===%d)" % pid, 10)
        page.evaluate("showChange(%d)" % pid)
        until(page, SOURCED, 15)
        settle(page)
        return page

    def pin_rendered(self, pid, **kw):
        """pin_view, then its [그린 비교] tab pressed, once the compare has ringed the pin's blocks."""
        page = self.pin_view(pid, **kw)
        page.click("#revision-rendered-tab")
        until(page, COMPARED + "&&!!document.querySelector('#revision-rendered .mdc-pin')", 15)
        settle(page)
        return page

    def ringed_rows(self, page):
        """The ringed blocks as [kind, text without the screen reader's words and the struck-through words]."""
        return page.evaluate(
            "[...document.querySelectorAll('#revision-rendered .mdc-pin')].map(e=>{const c=e.cloneNode(true);"
            "c.querySelectorAll('.sr-only,del').forEach(x=>x.remove());return [e.dataset.mdc||'',c.textContent.trim()];})"
        )

    def marks(self, page):
        """The marked blocks on screen in order, as [kind, tag, text without the screen-reader prefix]."""
        return page.evaluate(
            "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>{const c=e.cloneNode(true);"
            "c.querySelectorAll('.sr-only').forEach(x=>x.remove());return [e.dataset.mdc,e.tagName,c.textContent.trim()];})"
        )


class ReadAgain(CompareBase):
    """The history read again while the rendered compare is on screen asks again for what did not come."""

    def read_again(self, page):
        """Read the document's history again under what is on screen."""
        page.evaluate("async () => { await loadRevisions(); }")

    def test_a_compare_that_failed_is_read_again(self):
        """The two versions did not come: they are read with the history, as a source diff that failed is."""
        page = self.open(0)
        until(page, DRAWN, 20)
        page.route("**/api/revision-source?*", lambda route: route.abort(), times=1)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(page, "/두 버전을 읽지 못했습니다/.test($('#revision-rendered').textContent)", 15)
        self.read_again(page)
        until(page, COMPARED, 15)

    def test_a_compare_whose_parser_did_not_load_is_drawn_when_it_is_read_again(self):
        """The two versions came and the parser that draws them did not: the view says so, not that it shows source lines,
        and the history read again asks for the parser again."""
        page = self.open(0)
        until(page, DRAWN, 20)
        page.route("**/md-parse.mjs*", lambda route: route.abort())
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(page, "!!document.querySelector('#revision-rendered .mdc-note')", 15)
        self.assertIn(
            "그려 비교하지 못했습니다 — Markdown 파서를 불러오지 못했습니다",
            page.locator("#revision-rendered .mdc-note").text_content(),
        )
        page.unroute("**/md-parse.mjs*")
        self.read_again(page)
        until(page, COMPARED, 15)

    def test_a_count_since_last_seen_that_failed_is_read_again(self):
        """[마지막으로 본 뒤] in the rendered compare counts with the source diff's answer. That failed: it is asked for
        with the history, the compare stays as it is, and the button has its number, not '…' for good."""
        record = json.dumps(json.dumps({"nt": {"id": self.c[2], "at": "11-17 10:00"}}))
        page = self.open(0, init="localStorage.setItem('limnRevSeen',%s)" % record)
        until(page, DRAWN, 20)
        page.route("**/api/revision-diff?*", lambda route: route.abort(), times=1)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(page, COMPARED + "&&REVISION_VIEW.seenState===SEEN_STATE.ERROR", 15)
        page.evaluate("()=>{document.querySelector('#revision-rendered .mdc-frame').dataset.kept='1';}")
        self.read_again(page)
        until(page, "REVISION_VIEW.seenState===SEEN_STATE.OK", 15)
        settle(page)
        self.assertIn("2", page.locator('#revision-range [data-range="last"]').inner_text())
        self.assertEqual(page.locator('.mdc-frame[data-kept="1"]').count(), 1)


class Compare(CompareBase):
    """What each commit's compare marks, and how it reads."""

    def test_the_changes_view_opens_on_the_rendered_compare_of_the_newest_commit(self):
        """The newest commit moved the terms section to the top: its heading and paragraph are moved blocks, their old
        place one slim line, nothing else marked; the tab row has [그린 비교] pressed and no comparison PDF."""
        page = self.open_compare()
        self.assertEqual([k for k, _, _ in self.marks(page)], ["move", "move"], self.marks(page))
        self.assertEqual(page.evaluate("document.querySelectorAll('#revision-rendered .mdc-ghost').length"), 1)
        self.assertIn(
            "블록 2개를", page.evaluate("document.querySelector('#revision-rendered .mdc-ghost').textContent")
        )
        self.assertEqual(
            page.evaluate(
                "[document.getElementById('revision-rendered-tab').getAttribute('aria-pressed'),"
                "document.getElementById('revision-pdf-tab').hidden,document.getElementById('revision-source').hidden]"
            ),
            ["true", True, True],
        )
        self.assertIn("옮김 2", page.evaluate("document.getElementById('revision-status').textContent"))

    def test_a_rewritten_paragraph_marks_its_words_and_added_blocks_are_added(self):
        """The rewrite is one block changed in place with its taken-out and added words; the next commit adds a list item
        and a table row and changes a cell (a row changed in place)."""
        page = self.open_compare()
        self.show(page, self.c[1])
        self.assertEqual([k for k, _, _ in self.marks(page)], ["mod"])
        words = page.evaluate(
            "[[...document.querySelectorAll('#revision-rendered del.mdc-w')].map(e=>e.textContent.trim()),"
            "[...document.querySelectorAll('#revision-rendered ins.mdc-w')].map(e=>e.textContent.trim())]"
        )
        self.assertEqual(words, [["무엇을", "확인할지"], ["확인할 것을"]])
        self.show(page, self.c[2])
        self.assertEqual(
            [(k, t) for k, t, _ in self.marks(page)], [("ins", "LI"), ("mod", "TR"), ("ins", "TR")], self.marks(page)
        )

    def test_picture_only_commit_uses_the_two_blobs_and_keeps_zoom_on_switch(self):
        """The working tree has a third size. Neither compared image may come from it."""
        picture = self.src / "figs/v2.png"
        picture.write_bytes(blank_png(120, 40))
        replacement = self.commit("replace the picture")
        picture.write_bytes(blank_png(180, 60))
        page = self.open_compare()
        page.set_default_timeout(6000)
        self.assertEqual(page.evaluate("REVISION_VIEW.commit"), replacement)
        pair = page.locator("#revision-rendered .md-pair")
        pair.wait_for()
        if page.locator("#revision-commits").is_visible():
            page.locator("#revision-commits-toggle").click()
        pair.scroll_into_view_if_needed()
        until(
            page,
            "document.querySelectorAll('.md-pair img').length === 2 && "
            "[...document.querySelectorAll('.md-pair img')].every(i=>i.naturalWidth)",
            8,
        )
        self.assertEqual(pair.locator("img").evaluate_all("imgs=>imgs.map(i=>i.naturalWidth)"), [60, 120])
        self.assertEqual(page.locator("#revision-rendered [data-mdc=mod]").count(), 1)
        self.assertEqual(page.locator("#revision-rendered .mdc-info").count(), 0)
        page.set_viewport_size({"width": 390, "height": 844})
        pair.locator(".md-before").click()
        self.assertTrue(pair.locator("img").first.is_visible())
        self.assertFalse(pair.locator("img").last.is_visible())
        pair.locator(".md-enlarge").first.click()
        dialog = page.locator("dialog.md-inspect")
        dialog.locator("[aria-label='확대']").click()
        viewport = dialog.locator(".md-inspect-view")
        viewport.evaluate("v=>{v.scrollLeft=35;v.scrollTop=72}")
        offset = viewport.evaluate("v=>[v.scrollLeft,v.scrollTop]")
        self.assertGreater(min(offset), 0)
        dialog.locator(".md-after").click()
        self.assertEqual(viewport.evaluate("v=>[v.scrollLeft,v.scrollTop]"), offset)
        until(page, "document.querySelector('dialog.md-inspect img')?.naturalWidth === 120", 5)
        self.assertEqual(dialog.locator("output").text_content(), "150%")
        page.keyboard.press("Escape")
        dialog.wait_for(state="detached")
        self.assertTrue(pair.locator("img").first.is_visible())

    def test_a_changed_picture_shows_both_pictures_from_git(self):
        """The picture's commit takes out the old picture and adds the new one; each comes from its own Git tree."""
        page = self.open_compare()
        self.show(page, self.c[3])
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("del", "P"), ("ins", "P")])
        until(
            page, "[...document.querySelectorAll('#revision-rendered img')].every(i=>i.complete&&i.naturalWidth>0)", 10
        )
        srcs = page.evaluate(
            "[...document.querySelectorAll('#revision-rendered img')].map(i=>new URL(i.src).pathname+new URL(i.src).search)"
        )
        self.assertEqual(len(srcs), 2)
        for url, side in zip(srcs, ("old", "new"), strict=True):
            self.assertTrue(url.startswith("/api/revision-asset?"))
            self.assertIn("side=" + side, url)
            self.assertIn("commit=" + self.c[3], url)
            self.assertNotIn("path=", url)

    def test_the_navigator_steps_through_the_changes(self):
        """[다음 바뀐 곳] goes to the next change group and rings it; at the last one it cannot be pressed."""
        page = self.open_compare()
        self.show(page, self.c[2])
        self.assertEqual(page.evaluate("document.getElementById('mdc-at').textContent"), "바뀐 곳 2곳")
        page.click("#mdc-next")
        self.assertEqual(page.evaluate("document.getElementById('mdc-at').textContent"), "바뀐 곳 1/2")
        page.click("#mdc-next")
        self.assertEqual(
            page.evaluate(
                "[document.getElementById('mdc-at').textContent,document.getElementById('mdc-next').disabled]"
            ),
            ["바뀐 곳 2/2", True],
        )
        self.assertGreater(page.evaluate("document.querySelectorAll('#revision-rendered .mdc-cur').length"), 0)

    def test_links_in_the_compare_do_not_leave_the_view(self):
        """An in-document heading link drawn in the compare is words: no data-act, so a press stays in the changes view."""
        self.md.write_text(note(INTRO2 + " [결과](#결과)로 간다.", pic="v2"), encoding="utf-8")
        last = self.commit("link")
        page = self.open_compare()
        self.show(page, last)
        self.assertEqual(
            page.evaluate("document.querySelectorAll('#revision-rendered [data-act=md-anchor]').length"), 0
        )


class RangeDisplay(CompareBase):
    """A range from the rewrite to now: every kind of change at once in one column."""

    def test_a_range_keeps_the_rendered_compare_and_paints_its_commits(self):
        """Every kind at once; the list paints the range's commits (the source diff's answer read beside the compare) and
        the status line says the range's commits and files with the blocks it changed. Mutation: leave REVISION_VIEW.rangeN out of
        sayCompareStatus (the two ends only) -> the line has no '커밋 3개', fails."""
        page = self.open_compare()
        page.evaluate("setRevisionRange(RANGE_MODE.FROM)")
        page.locator("#revision-commits .rc-row").nth(3).click()
        until(page, COMPARED + "&&!!REVISION_VIEW.base&&REVISION_VIEW.rangeIds!==null&&!!REVISION_VIEW.rangeN", 15)
        settle(page)
        kinds = sorted({k for k, _, _ in self.marks(page)})
        self.assertEqual(kinds, ["del", "ins", "mod", "move"])
        self.assertEqual(page.evaluate("document.querySelectorAll('#revision-commits .rc-row.in').length"), 3)
        self.assertEqual(page.evaluate("REVISION_VIEW.base"), self.c[-4])
        self.assertEqual(page.evaluate("REVISION_VIEW.format"), "rendered")
        status = page.evaluate("document.getElementById('revision-status').textContent")
        self.assertIn("커밋 3개 · 파일 1개", status)
        self.assertIn("바뀐 블록", status)
        self.assertEqual(
            page.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth"), True
        )


class RangeDisplayFirefox(RangeDisplay):
    """The same compare in Firefox."""

    BROWSER_ENGINE = "firefox"


class PinBlocks(CompareBase):
    """A pin closed with the table's commit, which also added a list item: its [변경 보기] opens that commit's source diff
    with the pin's hunks alone (ADR-0005 §4), and [그린 비교] beside it compares the whole commit with the pin's blocks
    ringed (ADR-0031 D6: C until the pin-only side)."""

    def table_pin(self):
        lo = next(
            i for i, ln in enumerate(self.md.read_text(encoding="utf-8").splitlines(), 1) if ln.startswith("| 전이")
        )
        return self.pin_on(lo, lo + 1, self.c[2])

    def test_a_pins_change_view_opens_its_source_diff_with_the_rendered_compare_beside_it(self):
        """The default is the source diff, the pin's own hunks with the rest folded; [그린 비교] is the visible tab next to
        [소스 diff], not pressed, and nothing is drawn for it until pressed. Mutation: open a Markdown pin on
        DIFF_FORMAT.RENDERED in loadRevisions (the PoC's A) -> the format is rendered and the source diff never loads,
        fails."""
        page = self.pin_view(self.table_pin())
        self.assertEqual(page.evaluate("REVISION_VIEW.commit"), self.c[2])
        got = page.evaluate(
            "(()=>{const r=document.getElementById('revision-rendered-tab'),s=document.getElementById('revision-source-tab');"
            "return {format:REVISION_VIEW.format,mode:REVISION_VIEW.scope&&REVISION_VIEW.scope.mode,other:!document.getElementById('revision-other-toggle').hidden,"
            "rendered:[r.hidden,r.getAttribute('aria-pressed'),r.nextElementSibling===s],source:s.getAttribute('aria-pressed'),"
            "drawn:!!document.querySelector('#revision-rendered .mdc-frame'),pane:document.getElementById('revision-rendered').hidden};})()"
        )
        self.assertEqual(
            got,
            {
                "format": "source",
                "mode": "pin",
                "other": True,
                "rendered": [False, "false", True],
                "source": "true",
                "drawn": False,
                "pane": True,
            },
        )
        self.assertIn("이 핀의 변경", page.evaluate("document.getElementById('revision-pin').textContent"))

    def test_its_rendered_compare_rings_the_pins_blocks_and_says_it_is_the_whole_commit(self):
        """[그린 비교]: the two table rows (one changed, one added) are ringed, the list item the same commit added is
        marked too (the whole commit), and the guide line says so and points back at [소스 diff]. Mutation: drop the
        whole-commit sentence from ringPinBlocks -> fails."""
        page = self.pin_rendered(self.table_pin())
        rows = page.evaluate(
            "[...document.querySelectorAll('#revision-rendered .mdc-pin')].map(e=>[e.tagName,e.dataset.mdc])"
        )
        self.assertEqual(rows, [["TR", "mod"], ["TR", "ins"]])
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("ins", "LI"), ("mod", "TR"), ("ins", "TR")])
        guide = page.evaluate("document.getElementById('revision-pin').textContent")
        self.assertIn("청색 테두리", guide)
        self.assertIn("그린 비교는 커밋 전체입니다", guide)
        page.click("#revision-source-tab")
        until(page, "REVISION_VIEW.format===DIFF_FORMAT.SOURCE", 5)
        self.assertNotIn("그린 비교는", page.evaluate("document.getElementById('revision-pin').textContent"))

    def test_a_pin_whose_change_took_a_paragraph_out_leads_to_that_paragraph(self):
        """The new version has no block at the pin's change: the one struck through is it. The commit also rewrites the
        last line, so the pin owns a part of it. The guide counts the paragraph and the navigator stands at it."""
        gone = next(ln for ln in TERMS.splitlines() if ln.startswith("**"))
        text = self.md.read_text(encoding="utf-8")
        self.md.write_text(text.replace(gone + "\n\n", "").replace("줄어든다", "작아진다"), encoding="utf-8")
        commit = self.commit("terms out")
        heading = self.md.read_text(encoding="utf-8").splitlines().index("## 부록: 용어") + 1
        page = self.pin_rendered(self.pin_on(heading, heading + 1, commit))
        self.assertEqual(self.ringed_rows(page), [["del", gone.replace("**", "")]])
        until(page, "RENDERED_COMPARE.at===0", 5)
        self.assertIn(
            "핀 #1 자리의 바뀐 블록 1곳", page.evaluate("document.getElementById('revision-pin').textContent")
        )


class Layout(CompareBase):
    """One column on every band, never wider than the screen."""

    def test_no_sideways_scroll_on_the_outer_foldable_screen(self):
        """At 344x882 (touch) the page and the compare scroll only down."""
        page = self.open_compare(viewport={"width": 344, "height": 882}, is_mobile=True, has_touch=True)
        page.evaluate("setRevisionRange(RANGE_MODE.FROM)")
        page.locator("#revision-commits .rc-row").nth(3).click()
        until(page, COMPARED + "&&!!REVISION_VIEW.base", 15)
        settle(page)
        widths = page.evaluate(
            "[document.documentElement.scrollWidth,document.documentElement.clientWidth,"
            "document.getElementById('revision-body').scrollWidth,document.getElementById('revision-body').clientWidth]"
        )
        self.assertLessEqual(widths[0], widths[1], widths)
        self.assertLessEqual(widths[2], widths[3], widths)
        for width in (320, 344, 390):
            page.set_viewport_size({"width": width, "height": 800})
            settle(page)
            bar = page.locator("#revision-controls")
            self.assertLessEqual(bar.bounding_box()["height"], 54)
            self.assertTrue(bar.locator(".revision-summary").is_visible())


STRUCT = "# 구조\n\n{warn}\n\n{quote}인용한 문장이다.\n\n{n}. 첫 항목\n{m}. 둘째 항목\n\n![{alt}](figs/v1.png)\n\n끝 문단이다.\n"
FF = "# 줄 끝\n\nA 문단이다.\r이어지는 A.\n\nB 첫 줄이다.\rB 둘째 줄.\n\nC 문단이다.\n\n{d}\n"
CODE = "# 코드\n\n```{lang}\nfunction f() {{\n  return {v};\n}}\n```\n\n끝 문단이다.\n"
TAIL = "# 끝\n\n첫 문단이다.\n\nA 문단이다.\r\r{b}{end}"


class OneNote(CompareBase):
    """A Markdown document nt (note.md) and the LaTeX manuscript, the note committed in the versions texts() gives, oldest
    first (self.c)."""

    def texts(self):
        """The note's versions, oldest first."""
        raise NotImplementedError

    def setUp(self):
        BrowserBase.setUp(self)
        self.src = self.main.parent
        (self.src / "figs").mkdir()
        (self.src / "figs/v1.png").write_bytes(blank_png(40, 20))
        self.md = self.src / "note.md"
        versions = self.texts()
        self.md.write_text(versions[0], encoding="utf-8")
        docs = startup_documents.make_docs(["nt=노트:note.md", "ms=본문:main.tex"], self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        viewer_build(docs[1], BUILD1)
        self.git("init", "-q")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.c = [self.commit("first")]
        for i, text in enumerate(versions[1:]):
            self.md.write_text(text, encoding="utf-8")
            self.c.append(self.commit("step %d" % (i + 1)))


class SameWordsOtherStructure(OneNote):
    """The same words in bold, out of a quote, in a list renumbered from 5, and an image with a new alt text."""

    def texts(self):
        return [
            STRUCT.format(warn="Warning", quote="> ", n=1, m=2, alt="옛 설명"),
            STRUCT.format(warn="**Warning**", quote="", n=5, m=6, alt="새 설명"),
        ]

    def test_each_structural_change_is_a_block_changed_that_says_what_changed(self):
        """Each of the five blocks is changed in place (none kept as it was, the commit is not 'the same drawn'), its tip
        and its screen-reader words say what changed, and the bold word is marked where it became bold."""
        page = self.open_compare()
        marks = self.marks(page)
        self.assertEqual(
            [(k, t) for k, t, _ in marks], [("mod", "P"), ("mod", "P"), ("mod", "LI"), ("mod", "LI"), ("mod", "P")]
        )
        whys = page.evaluate(
            "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>e.dataset.mdcWhy||'')"
        )
        self.assertEqual(
            whys,
            [
                "글자 모양(굵게·기울임·코드·링크)이 바뀜",
                "인용·목록 안팎으로 자리가 바뀜",
                "목록 번호가 바뀜",
                "목록 번호가 바뀜",
                "그림 대체 글이 바뀜",
            ],
        )
        self.assertIn(
            "고친 블록 (글자 모양",
            page.evaluate("document.querySelector('#revision-rendered [data-mdc] .sr-only').textContent"),
        )
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#revision-rendered strong ins.mdc-w')].map(e=>e.textContent)"
            ),
            ["Warning"],
        )
        self.assertIn("고침 5", page.evaluate("document.getElementById('revision-status').textContent"))


class PinPastOtherLineEnds(OneNote):
    """A note with a lone CR in its first paragraph and another in its second, whose last paragraph D the commit
    rewrites: git's line of D is the screen's minus two."""

    def texts(self):
        return [FF.format(d="D 문단이다."), FF.format(d="D 문단을 고쳤다.")]

    def test_a_pins_hunk_rings_the_block_it_changed_past_a_lone_cr(self):
        """A pin on D closed with that commit: its [그린 비교] rings D (changed), not C two lines above in git's numbering."""
        lines = split_lines(self.md.read_bytes().decode("utf-8"))
        lo = next(i for i, ln in enumerate(lines, 1) if ln.startswith("D "))
        page = self.pin_rendered(self.pin_on(lo, lo, self.c[1]))
        self.assertEqual(self.ringed_rows(page), [["mod", "D 문단을 고쳤다."]])


class CodeBody(OneNote):
    """A code block whose body changes (return 1; to return 2;), then whose fence language alone changes (js to python)."""

    def texts(self):
        return [CODE.format(lang="js", v=1), CODE.format(lang="js", v=2), CODE.format(lang="python", v=2)]

    def code_marks(self, page):
        """The code block's taken-out and added lines on screen: (del lines, ins lines)."""
        return page.evaluate(
            "[[...document.querySelectorAll('#revision-rendered pre del.mdc-w')].map(e=>e.textContent),"
            "[...document.querySelectorAll('#revision-rendered pre ins.mdc-w')].map(e=>e.textContent)]"
        )

    def test_a_code_blocks_changed_body_is_a_block_changed_with_its_lines_marked(self):
        """The body edit: the code block is changed in place (not "the same drawn", not "no changed block"), its old line
        put back as a line of its own and struck through, its new line marked; the status counts one changed block. The
        language edit: changed in place, its tip saying the language changed."""
        page = self.open_compare()
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "PRE")])
        self.assertEqual(
            page.evaluate("document.querySelector('#revision-rendered pre[data-mdc]').dataset.mdcWhy"),
            "코드 언어가 바뀜",
        )
        self.show(page, self.c[1])
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "PRE")])
        self.assertEqual(self.code_marks(page), [["  return 1;\n"], ["  return 2;"]])
        lines = page.evaluate(
            "(()=>{const c=document.querySelector('#revision-rendered pre').cloneNode(true);"
            "c.querySelectorAll('.sr-only').forEach(x=>x.remove());return c.textContent.split('\\n');})()"
        )
        self.assertEqual(lines, ["function f() {", "  return 1;", "  return 2;", "}", ""])
        status = page.evaluate("document.getElementById('revision-status').textContent")
        self.assertIn("고침 1", status)
        self.assertNotIn("바뀐 블록 없음", status)
        self.assertFalse(
            page.evaluate(
                "document.querySelector('#revision-rendered').textContent.includes('두 버전의 그린 문서가 같습니다')"
            )
        )


class EmptyFence(OneNote):
    """An empty python fence that gains one blank line: the fence's lines go from none to one empty line."""

    def texts(self):
        return ["# 메모\n\n```py\n```\n\n끝\n", "# 메모\n\n```py\n\n```\n\n끝\n"]

    def test_a_blank_line_added_to_an_empty_fence_is_a_change(self):
        """The commit adds a blank line inside an empty fence: the code block is changed in place, not "no changed
        block" - its key keeps the number of lines, so [] and [''] differ though both join to ''."""
        page = self.open_compare()
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "PRE")])
        self.assertNotIn("바뀐 블록 없음", page.evaluate("document.getElementById('revision-status').textContent"))


class PinInTheLastGitLine(OneNote):
    """A note whose last git line holds two lone CRs, so its paragraph B is the screen's line 7 and git's line 5, with no
    git line after it: the commit rewrites B, with and without a final newline."""

    def texts(self):
        return [
            TAIL.format(b="B 문단이다.", end="\n"),
            TAIL.format(b="B 문단을 고쳤다.", end="\n"),
            TAIL.format(b="B 문단을 또 고쳤다.", end=""),
        ]

    def ringed(self, commit):
        """The blocks a pin on B closed with commit rings in its [그린 비교], as [kind, text]."""
        self.md.write_text(self.texts()[self.c.index(commit)], encoding="utf-8")
        lines = split_lines(self.md.read_bytes().decode("utf-8"))
        lo = next(i for i, ln in enumerate(lines, 1) if ln.startswith("B "))
        self.assertEqual(lo, 7)
        page = self.pin_rendered(self.pin_on(lo, lo, commit))
        rows = self.ringed_rows(page)
        page.close()
        return rows

    def test_a_pins_hunk_in_the_last_git_line_rings_the_block_it_changed(self):
        """git's hunk [5,5] is the screen's lines 5-7 (A to B), so the pin rings B, changed - not A alone, unchanged."""
        self.assertEqual(self.ringed(self.c[1]), [["mod", "B 문단을 고쳤다."]])

    def test_the_same_without_a_final_newline(self):
        self.assertEqual(self.ringed(self.c[2]), [["mod", "B 문단을 또 고쳤다."]])


class MissingFigure(CompareBase):
    """A later local file cannot fill in for a missing committed figure."""

    def test_missing_reference_does_not_claim_a_match_or_show_the_working_copy(self):
        self.md.write_text("# Document\n\n![Chart](figs/absent.png)\n", encoding="utf-8")
        self.commit("reference an absent chart")
        (self.src / "figs/absent.png").write_bytes(blank_png(32, 32))
        page = self.open_compare()
        self.assertEqual(page.locator("#revision-rendered img[alt=Chart]").count(), 0)
        self.assertIn("Chart", page.locator("#revision-rendered .md-img").last.text_content())
        self.assertIn("그림", page.locator("#revision-rendered .mdc-info").first.text_content())


ZWSP, WJ = "​", "⁠"
HFM = "---\ntitle: {title}\nauthor: a\n---\n\n# 문서\n\nA{cc}B 문단이다.\n\n$$\nx = {x}\n$$\n\n인라인 {inl} 수식이다.\n\n끝 문단이다.\n"


class RenderedEquations(OneNote):
    """Compare source first, then typeset the surviving formulas."""

    def texts(self):
        return [
            r"기온 차이 $\Delta T$ 계산." + "\n\n$$\nx = " + str(x) + "\n$$\n\n" + r"오류 $\badcommand$."
            for x in (1, 2)
        ]

    def test_comparison_info_can_open_and_close_without_a_permanent_row(self):
        page = self.open_compare()
        status = page.locator("#revision-status")
        info = page.locator(".revision-summary")
        self.assertIn("바뀐 블록", status.text_content())
        self.assertLessEqual(status.bounding_box()["height"], 1)
        info.click()
        self.assertGreater(status.bounding_box()["height"], 10)
        info.click()
        self.assertLessEqual(status.bounding_box()["height"], 1)

    def test_math_after_comparison(self):
        page = self.open_compare()
        view = page.locator("#revision-rendered .mdc-doc")
        self.assertEqual(view.locator("p .katex").count(), 1)
        self.assertEqual(view.locator("p[data-mdc]").count(), 0)
        block = view.locator("pre.md-math-block[data-mdc=mod]")
        self.assertIn("x=2", block.locator(".katex-html").text_content().replace(" ", ""))
        self.assertIn("x = 1", block.locator("del.mdc-w").text_content())
        self.assertIn("x = 2", block.locator("ins.mdc-w").text_content())
        self.assertIn(r"$\badcommand$", view.text_content())


class InlineEquations(OneNote):
    """A token split across lines remains a single formula."""

    def texts(self):
        return [f"관측값 $x + {x}$을 구합니다.\n\n두 줄 $a +\nb$ 수식.\n" for x in (1, 2)]

    def test_inline_formula_keeps_its_word_edits(self):
        view = self.open_compare().locator("#revision-rendered .mdc-doc")
        self.assertEqual(view.locator(".katex").count(), 2)
        self.assertEqual(view.locator(".md-formula-result").get_attribute("data-tex"), "$x + 2$")
        self.assertEqual(view.locator("del.mdc-w").text_content().strip(), "1")
        self.assertEqual(view.locator("ins.mdc-w").text_content().strip(), "2")
        self.assertEqual(view.locator("p").last.locator("code").count(), 1)
        self.assertEqual(view.locator("p").last.locator("code").get_attribute("data-tex"), "$a +\nb$")


class HiddenFrontMath(OneNote):
    """The front matter's title changes, a paragraph's hidden character changes (U+200B to U+2060, nothing else), display
    math changes, and an inline formula becomes inline code of the same text: the compare draws the same blocks the
    document view does (ADR-0029 D5, ADR-0032), so each of the four is a block changed in place."""

    def texts(self):
        return [
            HFM.format(title="옛 제목", cc=ZWSP, x=1, inl="$a+b$"),
            HFM.format(title="새 제목", cc=WJ, x=2, inl="`$a+b$`"),
        ]

    def test_hidden_characters_front_matter_and_math_compare_as_blocks(self):
        """Marks in order: the front matter (its title line taken out and added), the paragraph (the old character's box
        put back struck through, the new one's added), the display math (its line), the paragraph whose formula became
        code (the formatting changed); the hidden-character notice counts the two boxes. Mutations: leave the box out of
        inlineShape and unitWords (as the screen reader's words) -> the paragraph is the same block, fails; take .md-front out
        of UNIT_SELECTOR -> the front matter is not marked, fails; name code by its tag alone in inlineName -> the last paragraph is
        the same block, fails."""
        page = self.open_compare()
        self.assertEqual(
            [(k, t) for k, t, _ in self.marks(page)], [("mod", "DIV"), ("mod", "P"), ("mod", "PRE"), ("mod", "P")]
        )
        got = page.evaluate(
            "(()=>{const q=s=>[...document.querySelectorAll('#revision-rendered '+s)];"
            "const words=s=>q(s).map(e=>{const c=e.cloneNode(true);c.querySelectorAll('.sr-only').forEach(x=>x.remove());return c.textContent;});"
            "return {front:[q('.md-front[data-mdc=mod]').length,words('.md-front del.mdc-w'),words('.md-front ins.mdc-w')],"
            "boxes:[q('p del.mdc-w .cc').map(e=>e.dataset.cc),q('p ins.mdc-w .cc').map(e=>e.dataset.cc)],"
            "names:[hiddenName(0x200b),hiddenName(0x2060)],"
            "math:[q('pre.md-math-block[data-mdc=mod]').length,words('pre.md-math-block del.mdc-w'),words('pre.md-math-block ins.mdc-w')],"
            "code:q('[data-mdc]').map(e=>e.dataset.mdcWhy||'')[3],"
            "notice:q('.mdc-info').map(e=>e.textContent).join('|')};})()"
        )
        self.assertEqual(got["front"], [1, ["title: 옛 제목\n"], ["title: 새 제목"]])
        self.assertEqual(got["boxes"], [[got["names"][0]], [got["names"][1]]])
        self.assertEqual(got["math"], [1, ["x = 1\n"], ["x = 2"]])
        self.assertEqual(got["code"], "글자 모양(굵게·기울임·코드·링크)이 바뀜")
        self.assertIn("문자 2개를 이름으로 표시했습니다", got["notice"])
        # the box put back holds the old character itself, for a copy and the screen reader, as a drawn box does
        self.assertEqual(
            page.evaluate("document.querySelector('#revision-rendered p del.mdc-w .cc .sr-only').textContent"), ZWSP
        )


class HiddenFrontMathFirefox(HiddenFrontMath):
    """The same in Firefox."""

    BROWSER_ENGINE = "firefox"


BIG = "# 큰 문서\n\n" + ("이 문단은 한도를 넘기려고 되풀이한 문장이다. " * 40 + "\n\n") * 460


class SidePastLimit(OneNote):
    """The commit makes the note larger than 1 MiB: its new side is not drawn, and the compare's place says so with the
    way to the source diff."""

    def texts(self):
        assert len(BIG.encode("utf-8")) > 1_048_576
        return ["# 큰 문서\n\n짧은 문단이다.\n", BIG]

    def test_a_side_past_one_mebibyte_sends_the_reader_to_the_source_diff(self):
        """The new side is source_too_large: the pane holds a status note naming its size and the limit, and its [소스 diff
        보기] opens the source diff. Mutation: let showRenderedCompare draw a side without lines as an empty document (skip its
        reason) -> no note, fails."""
        page = self.open(0)
        until(
            page, "typeof MARKDOWN_VIEW!=='undefined'&&MARKDOWN_VIEW.shown===DOC&&!!document.querySelector('#md')", 20
        )
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(
            page,
            "REVISION_VIEW.format===DIFF_FORMAT.RENDERED&&!!document.querySelector('#revision-rendered .mdc-note')",
            15,
        )
        note = page.locator("#revision-rendered .mdc-note")
        self.assertEqual(note.get_attribute("role"), "status")
        text = note.text_content()
        self.assertIn("새 버전이", text)
        self.assertIn("한도 1 MiB", text)
        self.assertIn("그려 비교하지 않습니다", page.locator("#revision-rendered").aria_snapshot())
        note.get_by_role("button", name="소스 diff 보기").click()
        until(page, "REVISION_VIEW.format===DIFF_FORMAT.SOURCE&&REVISION_VIEW.sourceCommit===revisionKey()", 15)
        self.assertEqual(
            page.evaluate("document.getElementById('revision-source-tab').getAttribute('aria-pressed')"), "true"
        )


class TabsAndFocus(CompareBase):
    """What a screen reader and a keyboard meet: the tabs are named buttons with their pressed state, a marked block is read
    with its kind, the notices are read, and the focus stays on the tab a key pressed."""

    def test_the_tabs_are_named_and_pressed_and_keep_the_focus(self):
        """[그린 비교] and [소스 diff] are buttons by those names, one pressed; the navigator is a named group of two
        named buttons; the moved blocks are read as moved and the legend's chips are not read. Enter on [소스 diff] and
        then on [그린 비교] switches the view and leaves the focus on the key's tab. Mutation: blur the active element in
        setRevisionFormat -> the focus falls to the body, fails."""
        page = self.open_compare()
        rendered = page.get_by_role("button", name="그린 비교", exact=True)
        source = page.get_by_role("button", name="소스 diff", exact=True)
        self.assertEqual(
            [rendered.get_attribute("aria-pressed"), source.get_attribute("aria-pressed")], ["true", "false"]
        )
        nav = page.get_by_role("group", name="바뀐 곳 이동")
        self.assertTrue(nav.get_by_role("button", name="이전 바뀐 곳").is_visible())
        self.assertTrue(nav.get_by_role("button", name="다음 바뀐 곳").is_visible())
        tree = page.locator("#revision-rendered").aria_snapshot()
        self.assertIn("옮긴 블록:", tree)
        self.assertNotIn("더함", tree)  # the legend and the gutter chips are aria-hidden: each block says its own kind
        self.assertIn("옮김 2", page.locator("#revision-status").text_content())
        self.assertEqual(page.locator("#revision-status").get_attribute("role"), "status")
        source.focus()
        page.keyboard.press("Enter")
        until(page, "REVISION_VIEW.format===DIFF_FORMAT.SOURCE&&REVISION_VIEW.sourceCommit===revisionKey()", 15)
        self.assertEqual(page.evaluate("document.activeElement&&document.activeElement.id"), "revision-source-tab")
        rendered.focus()
        page.keyboard.press("Enter")
        until(page, COMPARED, 15)
        self.assertEqual(page.evaluate("document.activeElement&&document.activeElement.id"), "revision-rendered-tab")
        self.assertEqual(rendered.get_attribute("aria-pressed"), "true")

    def test_coming_back_to_a_compare_that_could_not_be_read_reads_it_again(self):
        """A read of the two versions that failed is not kept: [그린 비교] pressed after [소스 diff] draws the compare."""
        page = self.open(0)
        until(page, DRAWN, 20)
        page.route("**/api/revision-source?*", lambda route: route.abort())
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(page, "$('#revision-rendered').textContent.includes('두 버전을 읽지 못했습니다')", 15)
        page.unroute("**/api/revision-source?*")
        page.click("#revision-source-tab")
        page.click("#revision-rendered-tab")
        until(page, COMPARED, 15)


LONG = "# 긴 문서\n\n" + "".join("문단 %d은 짧은 문장이다.\n\n" % i for i in range(3000))


class BuildPauses(OneNote):
    """A note of 3,000 paragraphs whose commit changes one of them."""

    def texts(self):
        return [LONG, LONG.replace("문단 1500은", "문단 1500을 고쳤고")]

    def test_the_compare_builds_with_its_own_context_and_pauses_like_the_document_view(self):
        """Both sides are built with a render context of their own: the document view's lines, element count, headings
        and marked count are what they were, and the build yields to the browser every MARKDOWN_LIMITS.chunk units of work
        (thousands of units per side, so several pauses). Mutations: build the sides with MARKDOWN_VIEW as their context in
        buildSide -> MARKDOWN_VIEW's headings and count change, fails; drain renderTokens without a yield -> no pause, fails."""
        page = self.open(0)
        until(page, DRAWN, 20)
        settle(page)
        before = page.evaluate(
            "(()=>{window.__keep={lines:MARKDOWN_VIEW.lines,heads:MARKDOWN_VIEW.heads,head:MARKDOWN_VIEW.heads[0].el};"
            "return [MARKDOWN_VIEW.lines.length,MARKDOWN_VIEW.els,MARKDOWN_VIEW.marked,MARKDOWN_VIEW.heads.length,MARKDOWN_VIEW.bom];})()"
        )
        page.evaluate(
            "(()=>{const y=yieldToBrowser;window.__n=0;window.yieldToBrowser=()=>{window.__n++;return y();};})()"
        )
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(page, COMPARED, 30)
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "P")])
        self.assertGreaterEqual(page.evaluate("window.__n"), 6)
        self.assertEqual(
            page.evaluate(
                "[MARKDOWN_VIEW.lines.length,MARKDOWN_VIEW.els,MARKDOWN_VIEW.marked,MARKDOWN_VIEW.heads.length,MARKDOWN_VIEW.bom]"
            ),
            before,
        )
        # the very arrays and heading the document view drew, still in article#md - not a side's like them
        self.assertEqual(
            page.evaluate(
                "[MARKDOWN_VIEW.lines===__keep.lines,MARKDOWN_VIEW.heads===__keep.heads,MARKDOWN_VIEW.heads[0].el===__keep.head,!!MARKDOWN_VIEW.heads[0].el.closest('#md')]"
            ),
            [True, True, True, True],
        )


class Rewrapped(OneNote):
    """A paragraph written on one source line, then wrapped onto two: the drawn document is the same."""

    def texts(self):
        return [
            "# 제목\n\n한 줄로 쓴 긴 문단이다 그리고 **굵게** 계속된다.\n\n끝 문단이다.\n",
            "# 제목\n\n한 줄로 쓴 긴 문단이다\n그리고 **굵게** 계속된다.\n\n끝 문단이다.\n",
        ]

    def test_a_paragraph_wrapped_on_other_source_lines_is_the_same_block(self):
        """No block is marked and the compare says both versions draw the same (the exact change is in the source
        diff). Mutation: count the renderer's line spans as structure in inlineShape -> the paragraph is changed in place,
        fails."""
        page = self.open_compare()
        self.assertEqual(self.marks(page), [])
        self.assertIn("두 버전의 그린 문서가 같습니다", page.locator("#revision-rendered").text_content())
        self.assertIn("바뀐 블록 없음", page.locator("#revision-status").text_content())


class DeletedNestedList(OneNote):
    """A list item holding a list of its own is deleted (its child with it), and so are an item of a loose list and a
    whole table: each deleted block goes back into the boxes it sat in, each box once."""

    def texts(self):
        return [
            "# 목록\n\n- 첫 항목이다\n- 부모 항목이다\n  - 자식 항목이다\n- 끝 항목이다\n\n중간 문단이다.\n\n"
            "* 느슨한 첫 항목이다\n\n  그 둘째 문단이다.\n\n* 느슨한 둘째 항목이다\n\n"
            "| 조건 | 값 |\n| --- | --- |\n| 가는 조건 | 1 |\n\n끝 문단이다.\n",
            "# 목록\n\n- 첫 항목이다\n- 끝 항목이다\n\n중간 문단이다.\n\n* 느슨한 첫 항목이다\n\n  그 둘째 문단이다.\n\n끝 문단이다.\n",
        ]

    def test_a_deleted_item_keeps_its_nested_list_and_a_deleted_table_is_one_table(self):
        """The child is drawn in a list inside its deleted parent, one level down, not beside it; the loose list's deleted
        paragraph is an item of its own, not a second paragraph of the kept one; the deleted header row and body row are
        one table. Mutation: judge a deleted block's box by the tag of its parent alone (placeTakenOut before this change) ->
        the child is a sibling of its parent, the loose item's paragraph joins the item before it and the table is two,
        fails."""
        page = self.open_compare()
        got = page.evaluate(
            "(()=>{const v=document.querySelector('#revision-rendered .mdc-doc'),own=e=>{const c=e.cloneNode(true);"
            "c.querySelectorAll('.sr-only,ul,ol').forEach(x=>x.remove());return c.textContent.trim();};"
            "const depth=e=>{let n=0;for(let a=e.parentElement;a&&a!==v;a=a.parentElement)if(/^(UL|OL)$/.test(a.tagName))n++;return n;};"
            "const items=[...v.querySelectorAll('li')].map(e=>[own(e),depth(e),e.dataset.mdc||(e.querySelector(':scope>p[data-mdc]')?'p:'+e.querySelector(':scope>p').dataset.mdc:'')]);"
            "const child=[...v.querySelectorAll('li')].find(e=>own(e)==='자식 항목이다');"
            "const up=child&&child.parentElement.closest('li');"
            "return {items,parent:up?own(up):'',"
            "tables:[...v.querySelectorAll('table')].map(t=>[...t.querySelectorAll('tr')].map(r=>r.dataset.mdc||''))};})()"
        )
        self.assertEqual(
            got["items"],
            [
                ["첫 항목이다", 1, ""],
                ["부모 항목이다", 1, "del"],
                ["자식 항목이다", 2, "del"],
                ["끝 항목이다", 1, ""],
                ["느슨한 첫 항목이다그 둘째 문단이다.", 1, ""],
                ["느슨한 둘째 항목이다", 1, "p:del"],
            ],
            got,
        )
        self.assertEqual(got["parent"], "부모 항목이다")
        self.assertEqual(got["tables"], [["del", "del"]])


class DeletedListImage(OneNote):
    """Two list items with an image each are deleted: one image of the tree, one whose file is not there."""

    def texts(self):
        return [
            "# 그림\n\n- 있는 그림 ![있는 그림](figs/v1.png)\n- 없는 그림 ![없는 설명](figs/missing.png)\n"
            "- 남는 항목이다\n\n끝 문단이다.\n",
            "# 그림\n\n- 남는 항목이다\n\n끝 문단이다.\n",
        ]

    def test_a_deleted_list_items_image_loads_or_falls_back_as_in_the_document_view(self):
        """The image that loads gets its size (md-pic-ok), and the one the server does not give becomes its alt text
        (.md-img), as the document view draws them (ADR-0031 D8). Mutation: deep-clone the item in ownElement (cloneNode(true)
        drops the image's load and error handlers) -> the missing image stays an empty box, fails."""
        page = self.open_compare()
        want = [[True, ""], [False, "그림: 없는 설명"]]
        got = (
            "[...document.querySelectorAll('#revision-rendered li[data-mdc=del]')].map(e=>"
            "[!!e.querySelector('.md-pic-ok img'),(e.querySelector('.md-img')||{}).textContent||''])"
        )
        end = time.monotonic() + 10
        while page.evaluate(got) != want and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(page.evaluate(got), want)


REWRAP_INLINE = (
    "# 강조\n\n앞 문장이다 **Bold{s}words here** 뒤 문장이다.\n\n"
    "앞 ***굵은{s}기울임*** 과 ~~지운{s}글자~~ 이다.\n\n"
    "[링크 글자{s}여기](https://example.com/a) 와 [안쪽 링크{s}글자](#끝) 끝이다.\n\n"
    "코드 `code span{s}text` 끝이다.\n\n수식 $a +{s}b$ 과 $x${s}$y$ 끝이다.\n\n![그림{s}설명](figs/v1.png) **굵게** 끝이다.\n\n"
    "# 끝\n\n끝 문단이다.\n"
)


class RewrappedInsideInline(OneNote):
    """Lines rewrapped inside bold, bold italics, a strikethrough, links, a code span, an inline formula and an image's
    alt text: the drawn document is the same."""

    def texts(self):
        return [REWRAP_INLINE.format(s=" "), REWRAP_INLINE.format(s="\n")]

    def test_a_line_break_inside_formatting_or_a_link_is_the_same_block(self):
        """No block is marked. Mutations: no merging of runs in inlineShape -> the bold, strikethrough, link and formula paragraphs
        are changed in place, fails; count every link element's target in unitReferences -> the link paragraph is, fails; merge
        a formula's pieces only when nothing lies between (as an emphasis's) -> the formula's paragraph is, fails."""
        page = self.open_compare()
        self.assertEqual(self.marks(page), [])
        self.assertIn("일부 그림 비교 불가", page.locator("#revision-status").text_content())


class TableAlignment(OneNote):
    """A table's first column goes from left to right aligned; nothing else changes."""

    def texts(self):
        return [
            "# 표\n\n| 조건 | 값 |\n| :--- | --- |\n| 가는 조건 | 1 |\n\n끝 문단이다.\n",
            "# 표\n\n| 조건 | 값 |\n| ---: | --- |\n| 가는 조건 | 1 |\n\n끝 문단이다.\n",
        ]

    def test_a_columns_new_alignment_changes_its_rows_and_says_so(self):
        """Both rows are changed in place, each saying the alignment changed, no word marked. Mutation: leave the cell's
        md-al-* class out of inlineShape -> both rows are the same, fails."""
        page = self.open_compare()
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "TR"), ("mod", "TR")])
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>e.dataset.mdcWhy||'')"
            ),
            ["표 칸 정렬이 바뀜", "표 칸 정렬이 바뀜"],
        )
        self.assertEqual(page.evaluate("document.querySelectorAll('#revision-rendered .mdc-w').length"), 0)


class AltRewrapped(OneNote):
    """A paragraph whose word becomes bold while its image's alt text is rewrapped onto two lines."""

    def texts(self):
        return [
            "# 그림\n\n![그림 설명](figs/v1.png) 굵게 끝이다.\n\n끝 문단이다.\n",
            "# 그림\n\n![그림\n설명](figs/v1.png) **굵게** 끝이다.\n\n끝 문단이다.\n",
        ]

    def test_an_alt_text_rewrapped_is_the_same_alt_text(self):
        """The paragraph is changed in place for its formatting, not for its alt text (drawn with its white space folded).
        Mutation: compare the alt texts as written (no folding in compareUnits) -> its tip says the alt text changed, fails."""
        page = self.open_compare()
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "P")])
        self.assertEqual(
            page.evaluate("document.querySelector('#revision-rendered [data-mdc]').dataset.mdcWhy"),
            "글자 모양(굵게·기울임·코드·링크)이 바뀜",
        )


CHILD_REFS = (
    "# 항목\n\n- 그림이 든 항목이다\n  > ![{alt}](figs/{pic}.png)\n- 표가 든 항목이다\n  | 열 |\n  | --- |\n"
    "  | [링크 글자](https://example.com/{to}) |\n- 끝 항목이다\n\n끝 문단이다.\n"
)


class ChildBlockRefs(OneNote):
    """Tight list items holding a quote with an image and a table with a link. The first commit changes the image's file
    and the link's target, the second the alt text, while the first item's own words become bold; the third rewrites the
    second item's words and puts another row with another link in place of its table's row."""

    def texts(self):
        return [
            CHILD_REFS.format(alt="그림", pic="v1", to="a"),
            CHILD_REFS.format(alt="그림", pic="v2", to="b"),
            CHILD_REFS.format(alt="새 그림", pic="v2", to="b").replace("- 그림이 든", "- **그림이** 든"),
            CHILD_REFS.format(alt="새 그림", pic="v2", to="c")
            .replace("- 그림이 든", "- **그림이** 든")
            .replace("- 표가 든 항목", "- 표가 든 둘째 항목")
            .replace("[링크 글자]", "[다른 말]"),
        ]

    def setUp(self):
        super().setUp()
        (self.src / "figs/v2.png").write_bytes(blank_png(60, 20))

    def test_a_child_blocks_image_link_and_alt_text_are_its_own_not_its_items(self):
        """The image and the link belong to the quote's paragraph and the table's row: the paragraph is taken out and added
        (another image), the row is changed in place with its link marked, and both items stay as they were. Then the
        bold item is changed in place for its formatting, not for the alt text its quote's image got. Mutations: count a
        list item's images and links up to the next list item (closest('li')) in unitReferences -> the items are taken out and
        added or changed, fails; take its alt texts the same way -> the bold item says its alt text changed, fails. The
        rewritten item is changed in place and its table's rows are taken out and added, no link marked as retargeted.
        Mutation: mark every link below a list item in markChangedLinks -> the added row's link says its target changed,
        fails."""
        page = self.open_compare()
        self.show(page, self.c[1])
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("del", "P"), ("ins", "P"), ("mod", "TR")])
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#revision-rendered tr[data-mdc] .mdc-wl')].map(e=>e.textContent)"
            ),
            ["링크 글자"],
        )
        self.show(page, self.c[2])
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "LI"), ("mod", "P")])
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>e.dataset.mdcWhy||'')"
            ),
            ["글자 모양(굵게·기울임·코드·링크)이 바뀜", "그림 대체 글이 바뀜"],
        )
        self.show(page, self.c[3])
        self.assertEqual([(k, t) for k, t, _ in self.marks(page)], [("mod", "LI"), ("del", "TR"), ("ins", "TR")])
        self.assertEqual(page.evaluate("document.querySelectorAll('#revision-rendered .mdc-wl,.mdc-wl-del').length"), 0)


BOXES = "# 상자\n\n> 알파 문단이다.\n>\n> 베타 문단이다.\n\n- 첫 항목이다\n- 둘째 항목이다\n\n끝 문단이다.\n"


class BoxesSplit(OneNote):
    """One quote of two paragraphs and one list of two items: the first commit splits the quote (a blank line between its
    paragraphs) and the list (the second item's bullet becomes *), the second joins them again, the third changes every
    bullet to * - one list still."""

    def texts(self):
        split = BOXES.replace("알파 문단이다.\n>\n>", "알파 문단이다.\n\n>").replace("- 둘째", "* 둘째")
        return [BOXES, split, BOXES, BOXES.replace("- ", "* ")]

    def test_a_quote_or_list_split_in_two_or_joined_is_a_change_but_new_bullets_are_not(self):
        """Every bullet changed draws the same document: nothing is marked. The split marks the two paragraphs and the
        two items as changed in place, each saying the quote or list split in two, no word marked; the join says they
        joined into one, in Korean and in English. Mutation: drop markRegroups from blockOps -> the split and the join draw
        'the same', fails."""
        page = self.open_compare()
        self.assertEqual(self.marks(page), [])
        self.assertIn("두 버전의 그린 문서가 같습니다", page.locator("#revision-rendered").text_content())
        whys = (
            "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>[e.tagName,e.dataset.mdcWhy||''])"
        )
        self.show(page, self.c[1])
        self.assertEqual([k for k, _, _ in self.marks(page)], ["mod"] * 4)
        split = "인용·목록이 둘로 갈라짐"
        self.assertEqual(page.evaluate(whys), [["P", split], ["P", split], ["LI", split], ["LI", split]])
        self.assertEqual(page.evaluate("document.querySelectorAll('#revision-rendered .mdc-w').length"), 0)
        self.assertIn(
            "고친 블록 (%s): " % split,
            page.evaluate("document.querySelector('#revision-rendered [data-mdc] .sr-only').textContent"),
        )
        self.assertIn("고침 4", page.locator("#revision-status").text_content())
        self.show(page, self.c[2])
        join = "인용·목록이 하나로 합쳐짐"
        self.assertEqual(page.evaluate(whys), [["P", join], ["P", join], ["LI", join], ["LI", join]])


class MovedApart(OneNote):
    """Two sections that stand together change places; then two paragraphs that stand together go to two places."""

    def texts(self):
        swapped = "{}\n\n{}\n\n닫는 문단은 그대로 끝에 있다.\n"
        one, two = "## 하나\n\n첫 구획의 문단이다.", "## 둘\n\n둘째 구획의 문단이다. 조금 더 길다."
        kept = ["그대로 있는 문단 %s이다." % name for name in ("가", "나", "다")]
        first, second = "먼저 있던 문단이다.", "다음에 있던 문단이다."
        apart = [[first, second, *kept], [kept[0], second, kept[1], first, kept[2]]]
        return [swapped.format(one, two), swapped.format(two, one), *("\n\n".join(x) + "\n" for x in apart)]

    def test_blocks_moved_together_leave_one_line_and_blocks_moved_apart_one_each(self):
        """What is said where a block stood is where it is now: a range only for blocks that stand together there too."""
        page = self.open_compare()
        said = "[...document.querySelectorAll('#revision-rendered .mdc-ghost')].map(e => e.textContent)"
        self.assertEqual(page.evaluate(said), ["여기 있던 블록을 L7로 옮김", "여기 있던 블록을 L3로 옮김"])
        self.show(page, self.c[1])
        self.assertEqual(page.evaluate(said), ["여기 있던 블록 2개를 L5–L7로 옮김"])


class BoxesSplitEnglish(BoxesSplit):
    """The join in the English viewer."""

    def open_compare(self, **kw):
        return super().open_compare(lang="en", **kw)

    def test_a_quote_or_list_split_in_two_or_joined_is_a_change_but_new_bullets_are_not(self):
        """The split and the join say so in English."""
        page = self.open_compare()
        whys = "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>e.dataset.mdcWhy||'')"
        self.show(page, self.c[1])
        self.assertEqual(page.evaluate(whys), ["A quote or list split in two"] * 4)
        self.show(page, self.c[2])
        self.assertEqual(page.evaluate(whys), ["Quotes or lists joined into one"] * 4)


TABLES = "# 표\n\n| 가 |\n|---|\n| 가 행이다 |\n\n| 나 |\n|---|\n| 나 행이다 |\n\n끝 문단이다.\n"


class TablesJoined(OneNote):
    """Two one-column tables: the first commit joins them (the second's header row, delimiter row and the blank line
    before them deleted), the second splits them again."""

    def texts(self):
        return [TABLES, TABLES.replace("| 가 행이다 |\n\n| 나 |\n|---|\n", "| 가 행이다 |\n"), TABLES]

    def test_tables_joined_or_split_show_as_their_header_row_alone(self):
        """The split adds the second table's header row and the join takes it out: that row is the change, the body rows
        beside it are not marked, and nothing says a quote or list split or joined - a table's boxes are not regrouped
        (markRegroups, REGROUP_BOX_TAGS). Mutation: regroup every box (REGROUP_BOX_TAGS matching any tag) -> the join marks both body
        rows changed in place, 'quotes or lists joined into one', and the split both, fails."""
        page = self.open_compare()
        whys = "[...document.querySelectorAll('#revision-rendered [data-mdc]')].map(e=>e.dataset.mdcWhy||'')"
        self.assertEqual(self.marks(page), [["ins", "TR", "나"]])
        self.assertEqual(page.evaluate(whys), [""])
        self.show(page, self.c[1])
        self.assertEqual(self.marks(page), [["del", "TR", "나"]])
        self.assertEqual(page.evaluate(whys), [""])
        # one table, the header row taken out struck through in it
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#revision-rendered table')].map(t=>t.rows.length)"), [4]
        )


class UpdateMessageRange(CompareBase):
    """This browser last saw the note at the table's commit (self.c[2]): the boot says the note changed - two commits -
    with [변경 보기], which opens just those commits, c[2] → c[4] (docs/handbook/viewer.md §새 소식). On a Markdown
    document that range opens in [그린 비교], as a range picked in the list does - unless [소스 diff] is the tab shown,
    which it keeps (§변경 보기, ADR-0031 D4)."""

    def seen(self):
        """The init script: limnSeen as this browser left it, the note seen at an older version and the table's commit."""
        rec = {"v": 1, "pin": 0, "docs": {"nt": {"ver": "src:1", "rev": self.c[2]}}}
        return "localStorage.setItem('limnSeen',%s)" % json.dumps(json.dumps(rec))

    def press_message(self, page):
        """The note's update message's [변경 보기], once the boot has said it."""
        until(page, "LINE.some(n=>n.group==='upd:nt'&&!!n.act&&n.act.label==='변경 보기')", 20)
        page.evaluate("noticeAct(LINE.find(n=>n.group==='upd:nt').n)")

    def opened(self, page, shown):
        """The view once the message's range is shown in format shown: [format, rendered pane hidden, source pane hidden,
        [그린 비교] pressed, [소스 diff] pressed]."""
        ends = "REVISION_VIEW.base===%s&&REVISION_VIEW.commit===%s" % (json.dumps(self.c[2]), json.dumps(self.c[4]))
        until(
            page,
            (COMPARED if shown == "rendered" else SOURCED.replace("&&!!REVISION_VIEW.target", "")) + "&&" + ends,
            15,
        )
        settle(page)
        return page.evaluate(
            "[REVISION_VIEW.format,document.getElementById('revision-rendered').hidden,document.getElementById('revision-source').hidden,"
            "document.getElementById('revision-rendered-tab').getAttribute('aria-pressed'),"
            "document.getElementById('revision-source-tab').getAttribute('aria-pressed')]"
        )

    def test_from_the_document_the_messages_commits_open_in_the_rendered_compare(self):
        """From the document view: the range is drawn and compared - the picture's commit and the moved section, nothing
        else. Mutation: open the message's range in the source diff (REVISION_VIEW.format=DIFF_FORMAT.SOURCE before showRange in
        loadRevisions' REVISION_VIEW.want branch, the rule §새 소식 used to state) -> fails."""
        page = self.open(0, init=self.seen())
        until(page, DRAWN, 20)
        self.press_message(page)
        self.assertEqual(self.opened(page, "rendered"), ["rendered", False, True, "true", "false"])
        self.assertEqual(sorted({k for k, _, _ in self.marks(page)}), ["del", "ins", "move"])

    def test_on_the_rendered_compare_the_messages_commits_stay_in_it(self):
        """The changes view is open on the newest commit's [그린 비교]: the message's range opens there too."""
        page = self.open_compare(init=self.seen())
        self.press_message(page)
        self.assertEqual(self.opened(page, "rendered"), ["rendered", False, True, "true", "false"])

    def test_on_the_source_diff_the_messages_commits_open_in_it(self):
        """The changes view is open on [소스 diff]: the message's range opens in the source diff, the tab kept. Mutation:
        open a Markdown range in [그린 비교] whatever the tab (showRange) -> fails."""
        page = self.open_compare(init=self.seen())
        page.click("#revision-source-tab")
        until(page, "REVISION_VIEW.format===DIFF_FORMAT.SOURCE&&REVISION_VIEW.sourceCommit===revisionKey()", 15)
        self.press_message(page)
        self.assertEqual(self.opened(page, "source"), ["source", True, False, "false", "true"])
