"""The Markdown surface in the browser (docs/handbook/viewer.md §Markdown 화면, docs/adr/0025-html-document-surface.md).

A Markdown document (kind markdown) is drawn by the viewer from GET /api/source - parsed in the worker GET /md-parse.mjs
serves, built with DOM calls only - and pinned by its source lines. These tests drive the real viewer against the
in-process server (BrowserBase) and check what a person sees and what the server stores:

- the drawing: every block and line carries the server's line numbers, for every line separator the server splits on;
- the security fixtures: raw HTML, scripts, handlers, javascript: and data: links, remote images and every other link that
  is not another origin's http(s), mailto or an in-document heading are inert, and no request leaves the viewer;
- picks: a click or tap on a block, a drag over lines, a line that cannot be told inside a block, a table row, a heading;
  the ladder (lines, block, section), the save with no page, frac or pdf_build, the marks and badges, the outline;
- the limits (MARKDOWN_LIMITS): each fixture of the spec's table gives a drawn document or the plain source-line view within the
  time limit, the elements under the limit, and every source line in the view or the notice saying why not;
- the IME rule on the surface's keys and on a redraw; the page-only controls hidden; the changes view's source diff.

The pure rules (inlineLines, linkHref) are in test_md_surface.py; the enforced page policy over this surface in
test_viewer_csp.py.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_markdown.py
"""

import json
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from limn.administration import serve_documents as startup_documents
from limn.platform.text import split_lines

import helpers_csp
from helpers import add_pin, jreq, ps, req
from helpers_access import ALICE, actor
from helpers_browser import (
    BrowserBase,
    clock_now,
    clock_still,
    hold_pin_reads,
    ime_compose,
    ime_end_with,
    press_marks_key,
    settle,
    until,
)
from helpers_figure import BUILD1, viewer_build
from helpers_outline import outline_pdf
from helpers_trace import laid_out, traced

# Resolves when the Markdown document on screen is drawn (a document, the line view or a notice) and no parse is in flight.
DRAWN = "typeof MARKDOWN_VIEW!=='undefined'&&MARKDOWN_VIEW.shown===DOC&&!!document.querySelector('#md')&&!MARKDOWN_JOB"
# DRAWN with the source on screen, drawn or as the line view: a notice (a read that failed, a limit) is drawn too, and
# a wait that must see the document waits for this.
SHOWN = DRAWN + "&&!document.querySelector('#md.md-note')&&!!document.querySelector('#md [data-line],#md [data-lo]')"

# A document with every block kind, inline constructs whose lines can and cannot be told, a table, and the security cases:
# raw HTML blocks and tags, script and handlers, javascript:/data:/ftp:/custom-scheme links, relative and scheme-relative
# paths, the viewer's own origin and loopback in several spellings through inline, reference and autolink tokens, a remote
# image. Lines are referred to by number below.
FIXTURE = """# 시험 문서

문단 첫 줄이다.
문단 둘째 줄에 **굵은 글**과 `코드`가 있다.
문단 셋째 줄.

## 목록

- 첫째 항목
- 둘째 항목
  - 하위 항목

1. 번호 하나
2. 번호 둘

## 표

| 종류 | 값 |
| --- | ---: |
| 가 | 1 |
| 나 | 2 |

## 코드와 인용

```python
def pick(lo, hi):
    return lo, hi
```

> 인용 첫 줄
> 인용 둘째 줄

## 여러 줄 인라인

강조가 *줄을 넘어
이어진다* 그래도 줄은 맞는다.

코드 표시가 `줄을
넘으면` 뒤의 글도 제 줄에 있다.
문단의 셋째 줄이다.

## 보안

<div onclick="window.__mdRan=1"><script>window.__mdRan=2</script><img src="https://tracker.example/x.png" onerror="window.__mdRan=3"></div>

인라인 <b onmouseover="window.__mdRan=4">태그</b>와 <script>window.__mdRan=5</script> 글.
[자바](javascript:window.__mdRan=6) [데이터](data:text/html,<script>parent.__mdRan=7</script>) [그림 데이터](data:image/png;base64,AAAA)
[에프](ftp://example.org/f) <ftp://example.org/g> [앱](myapp://open) [상대](docs/x.md) [뿌리](/api/pins) [스킴](//evil.example/x)
[자기](http://viewer.test/api/meta) [자기점](http://viewer.test./api/meta) [대문자](HTTP://VIEWER.TEST/api/pins) [루프](http://localhost.:18999/api/pins)
[참조][r1] [참조점][r2] <http://127.0.0.1.:18999/api/meta> <http://viewer.test./api/meta> [자격](https://u:p@example.org/)
[밖](https://example.org/a) [메일](mailto:alice@example.com) [제목으로](#코드와-인용)
![원격 그림](https://tracker.example/pixel.png)

[r1]: http://LOCALHOST..:18999/api/meta
[r2]: http://viewer.test./api/source?doc=nt

---

마지막 문단.
"""
# The links the fixture lets open, each as the browser gets it: another origin's http(s), mailto - and no other.
OPEN_LINKS = ["https://example.org/a", "mailto:alice@example.com"]


RULE = FIXTURE.split("\n").index("---") + 1  # the thematic break's line


def fixture_line(text: str) -> int:
    """The 1-based line of FIXTURE that holds text."""
    return next(i for i, ln in enumerate(FIXTURE.split("\n"), 1) if text in ln)


def server_lines(path: Path) -> list[str]:
    """The file's lines as the server numbers them (limn.platform.files.tex_lines: the UTF-8 text, split_lines)."""
    return split_lines(path.read_bytes().decode("utf-8"))


def records(state: Path) -> list[dict]:
    """The live pin records in the state folder's pins.jsonl."""
    f = state / "pins.jsonl"
    return [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()] if f.exists() else []


class MarkdownBase(BrowserBase):
    """BrowserBase with a Markdown document nt (notes.md, MD_TEXT) first and the LaTeX manuscript ms second (its two-page build
    on screen), so the viewer opens on the Markdown document."""

    MD_TEXT = FIXTURE

    def setUp(self):
        super().setUp()
        self.src = self.main.parent
        self.md = self.src / "notes.md"
        self.write(self.MD_TEXT)
        docs = startup_documents.make_docs(["nt=노트:notes.md", "ms=본문:main.tex"], self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.nt, self.ms = docs
        viewer_build(self.ms, BUILD1)

    def write(self, text):
        """notes.md as text (str) or bytes."""
        if isinstance(text, bytes):
            self.md.write_bytes(text)
        else:
            self.md.write_text(text, encoding="utf-8")

    def open_md(self, n_open=0, **kw):
        """The viewer on the Markdown document, once it is drawn."""
        page = self.open(n_open, **kw)
        page.wait_for_function(DRAWN, timeout=20000)
        settle(page)
        return page

    def redraw(self, page, timeout=20000):
        """Draw the document again (buildMarkdownDoc) and wait until that draw is on screen. A redraw keeps the old drawing in #md
        while it reads the source and parses it, and DRAWN already holds for that old drawing: waiting on DRAWN alone let a
        check read the previous source's drawing whenever the read was slow (a limit case read the limit of the case before it).
        Every draw puts a new #md in #doc (showDocumentNode), so the wait is for an #md other than the one on screen before."""
        page.evaluate("window.__mdBefore=document.querySelector('#md'); buildMarkdownDoc()")
        page.wait_for_function("document.querySelector('#md')!==window.__mdBefore&&" + DRAWN, timeout=timeout)

    def wait_held(self, page, held):
        """Wait until a request has come to the route that keeps it in held."""
        until(page, lambda: len(held) > 0)

    def line_el(self, page, n):
        """A locator for source line n's element on screen (its line span, else the smallest block that starts there)."""
        return page.locator("#md [data-line='%d']" % n).first

    def pick_line(self, page, n):
        """Click source line n and wait for the composer to show it."""
        self.line_el(page, n).click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo>0", timeout=5000)
        return page.evaluate(
            "({lo:COMPOSE.current.lo,hi:COMPOSE.current.hi,scope:COMPOSE.current.scope,"
            "levels:COMPOSE.current.levels.map(l=>[l.level,l.lo,l.hi,l.env||null])})"
        )

    def save_via_api(self, lo, hi, **extra):
        """A line pin on notes.md through POST /api/pin, as an agent makes one (no pick)."""
        body = json.dumps({"doc": "nt", "file": str(self.md), "lo": lo, "hi": hi, "note": "n", **extra}).encode()
        code, _, out = self.talk(req("POST", "/api/pin", body, {"Content-Type": "application/json"}))
        self.assertEqual(code, 200, out)
        return json.loads(out)["id"]

    def save(self, page, note="고쳐 주세요"):
        """Type note into the composer and save; wait for the new pin in the list."""
        n = page.evaluate("PINS.length")
        page.fill("#note", note)
        page.click("#btn-save")
        page.wait_for_function("PINS.length>%d" % n, timeout=8000)
        settle(page)


class Drawing(MarkdownBase):
    """The document is drawn from its source with the server's line numbers."""

    def test_pin_toggle_stays_next_to_settings_without_pdf_search_or_page_count(self):
        for w, h, touch in ((1440, 900, False), (814, 901, False), (768, 1024, True), (1024, 768, True)):
            with self.subTest(width=w):
                page = self.open_md(viewport={"width": w, "height": h}, has_touch=touch)
                for _ in range(2):
                    gap = page.eval_on_selector(
                        "#doc-nav",
                        """nav => nav.getBoundingClientRect().right
                        - parseFloat(getComputedStyle(nav).paddingRight)
                        - nav.querySelector('#btn-settings').getBoundingClientRect().right""",
                    )
                    self.assertAlmostEqual(gap, 0, delta=1)
                    self.assertEqual(page.locator("#nav-side + #btn-settings").count(), 1)
                    page.click("#nav-side")
                    settle(page)

    def test_every_block_and_line_carries_the_servers_lines(self):
        """Headings, paragraphs, items, the table's rows, the code block's lines, the quote, the raw HTML placeholder and the
        rule each carry their source range, and every line span's text is on the server's line it names."""
        page = self.open_md()
        lines = server_lines(self.md)
        # Each text node under a line span, and the line it names: the drawn text without its markup (**, `) is still a
        # run of the source line, piece by piece (an image's stand-in words are the viewer's, not the source's).
        got = page.evaluate(
            "[...document.querySelectorAll('#md [data-line]')].flatMap(e=>{const w=document.createTreeWalker(e,NodeFilter.SHOW_TEXT),out=[];"
            "for(let t=w.nextNode();t;t=w.nextNode())if(!t.parentElement.closest('.md-img'))out.push([+e.dataset.line,t.data]); return out;})"
        )
        self.assertGreater(len(got), 20)
        for n, text in got:
            for piece in text.split("\n"):
                self.assertIn(piece.strip(), lines[n - 1], (n, piece))
        kinds = page.evaluate(
            "Object.fromEntries([...document.querySelectorAll('#md [data-kind]')].map(e=>[e.dataset.kind+':'+e.dataset.lo,+e.dataset.hi]))"
        )
        for kind, lo, hi in (
            ("heading", 1, 1),
            ("paragraph", 3, 5),
            ("item", fixture_line("첫째 항목"), fixture_line("첫째 항목")),
            ("table", fixture_line("| 종류"), fixture_line("| 나 |")),
            ("row", fixture_line("| 가 |"), fixture_line("| 가 |")),
            ("code", fixture_line("```python"), fixture_line("    return") + 1),
            ("quote", fixture_line("인용 첫"), fixture_line("인용 둘째")),
            ("html", fixture_line("<div onclick"), fixture_line("<div onclick")),
            ("rule", RULE, RULE),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(kinds.get("%s:%d" % (kind, lo)), hi)
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md pre [data-line]')].map(e=>+e.dataset.line)"),
            [fixture_line("def pick"), fixture_line("    return")],
        )

    def test_a_line_end_inside_a_code_span_a_tag_a_link_or_an_image_keeps_every_line(self):
        """A code span, a raw tag, a link's address and an image's description may run over a line end that makes no break
        in the text. Every word drawn is under the line it is written on all the same - in the span, in the tag, and in what
        follows them - and no part of the paragraph stands for all of it. The span is one <code> still. An image, which no
        line can be told in, carries the lines of its description."""
        body = {
            "code": "a1 `b1\nb2\nb3` c3\nd4\n",
            "tag": 'a1 <b\ntitle="b2"> c2 *e2\nf3*\n',
            "link": "a1 [b1\nb2](https://example.org/\n'T') c3\nd4\n",
            "image": "a1 ![b1\nb2](https://example.org/p.png) c2\nd3\n",
        }
        page = self.open_md()
        for name, text in body.items():
            with self.subTest(name):
                self.write(text)
                self.redraw(page)
                words = page.evaluate(
                    "(()=>{const w=document.createTreeWalker(document.querySelector('#md'),NodeFilter.SHOW_TEXT),out=[];"
                    "for(let t=w.nextNode();t;t=w.nextNode()){const at=linesAt(t);"
                    "if(!t.parentElement.closest('.md-img'))for(const m of t.data.match(/[a-f]\\d/g)||[])out.push([m,at.lo,at.hi]);}"
                    "return out;})()"
                )
                self.assertGreater(len(words), 2)
                for word, lo, hi in words:
                    self.assertEqual((lo, hi), (int(word[1]), int(word[1])), word)
        self.assertEqual(
            page.evaluate("(()=>{const l=linesAt(document.querySelector('#md .md-img'));return [l.lo,l.hi];})()"),
            [1, 2],
        )
        self.write(body["code"])
        self.redraw(page)
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md code')].map(e=>e.textContent)"), ["b1 b2 b3"]
        )

    def test_line_numbers_match_the_server_for_every_separator(self):
        """CRLF and a lone CR end a line; a form feed, a vertical tab, U+2028, U+2029, the three record separators and NEL
        are characters of theirs, as for an editor and git. The server numbers lines so, and the viewer's data-line names
        the same line for every text."""
        seps = ["\r\n", "\r", "\f", "\v", " ", " ", "\x1c", "\x1d", "\x1e", "\x85"]
        body = "# 머리\n\n" + "".join("줄%d 글%s" % (i, s) for i, s in enumerate(seps)) + "끝 줄\n"
        self.write(body)
        page = self.open_md()
        lines = server_lines(self.md)
        self.assertEqual(len(lines), 5)  # the heading, a blank line, one after the CRLF, one after the CR and the rest
        self.assertEqual(page.evaluate("MARKDOWN_VIEW.lines.length"), len(lines))
        got = page.evaluate(
            "[...document.querySelectorAll('#md [data-line],#md [data-lo]')].map(e=>[+(e.dataset.line||e.dataset.lo),+(e.dataset.line||e.dataset.hi),e.textContent])"
        )
        for i in range(len(seps)):
            text = "줄%d 글" % i
            hits = [(lo, hi) for lo, hi, t in got if text in t and lo == hi]
            n = next(k for k, ln in enumerate(lines, 1) if text in ln)
            self.assertIn((n, n), hits, text)

    def test_the_outline_and_strip_follow_the_headings(self):
        """The outline lists the headings with their lines (L<line>); picking one scrolls it to the top and the strip and the
        outline's current entry name it."""
        page = self.open_md()
        entries = page.evaluate("OUTLINE_ENTRIES.map(e=>[e.title,e.pageLabel,e.depth])")
        self.assertEqual(entries[0], ["시험 문서", "L1", 0])
        self.assertIn(["표", "L%d" % fixture_line("## 표"), 1], entries)
        i = [e[0] for e in entries].index("코드와 인용")
        page.click("#outline-items button[data-index='%d']" % i)
        page.wait_for_function("document.querySelector('#section-current').textContent==='코드와 인용'", timeout=5000)
        self.assertEqual(page.evaluate("OUTLINE_SELECTED"), i)

    def test_the_page_only_controls_are_hidden_and_the_search_is_the_browsers(self):
        """No page count, page jump, zoom buttons, [선택], Limn search or PDF download on screen; Ctrl+F is left to the
        browser (not taken by the page)."""
        page = self.open_md()
        for sel in ("#nav-page", "#section-page", "#doc-search", "#btn-zoom-in", "#btn-select"):
            with self.subTest(sel=sel):
                self.assertFalse(page.locator(sel).is_visible())
        taken = page.evaluate(
            "(()=>{const e=new KeyboardEvent('keydown',{key:'f',code:'KeyF',ctrlKey:true,metaKey:true,bubbles:true,cancelable:true});"
            "document.body.dispatchEvent(e); return e.defaultPrevented;})()"
        )
        self.assertFalse(taken)
        self.assertEqual(page.evaluate("document.querySelectorAll('#doc .pg,#doc .pv').length"), 0)

    def test_switching_to_the_latex_document_and_back_draws_each(self):
        """The LaTeX manuscript's pages replace the column and the column comes back, at the line it was read at."""
        page = self.open_md()
        page.evaluate("document.querySelector('#md [data-kind=table]').scrollIntoView({block:'start'})")
        page.wait_for_function("MARKDOWN_VIEW.at>=%d" % fixture_line("## 표"), timeout=5000)
        page.evaluate("switchDoc('ms')")
        page.wait_for_function(
            "DOC==='ms'&&document.querySelectorAll('#doc .pg').length===2&&!document.querySelector('#md')",
            timeout=10000,
        )
        self.assertFalse(page.evaluate("document.body.classList.contains('md-surface')"))
        page.evaluate("switchDoc('nt')")
        page.wait_for_function(DRAWN, timeout=10000)
        self.assertGreaterEqual(page.evaluate("readingLine()"), fixture_line("## 표") - 2)


# YAML front matter (ADR-0032): its '# 주석 줄' would be a heading, and the block a rule and a setext heading, if it were
# not read as front matter.
FRONT_FIXTURE = """---
title: 실험 노트
tags: [markdown, front-matter]
# 주석 줄
---

# 본문 제목

첫 문단이다.
"""


class FrontMatter(MarkdownBase):
    """A document that opens with YAML front matter shows it as one block of its own, md:front, with its lines as written."""

    MD_TEXT = FRONT_FIXTURE

    def test_the_front_matter_is_one_block_with_its_lines_and_no_heading(self):
        """The box carries lines 1-5 (both '---' lines), each inner line is a line span with the server's text, its head line
        names it in the screen's language, every source line is on screen, and the outline starts at the first real heading:
        the YAML comment is no heading, and no rule or setext heading is drawn."""
        page = self.open_md()
        lines = server_lines(self.md)
        box = page.evaluate(
            "(()=>{const b=document.querySelector('#md [data-kind=front]'); return b&&{lo:+b.dataset.lo,hi:+b.dataset.hi,"
            "head:b.querySelector('.md-front-l').textContent,lang:b.querySelector('.md-front-l').lang,"
            "lines:[...b.querySelectorAll('[data-line]')].map(e=>[+e.dataset.line,e.textContent])};})()"
        )
        self.assertEqual((box["lo"], box["hi"]), (1, 5))
        self.assertEqual(box["head"], "머리 정보 · YAML 3줄")
        self.assertEqual(box["lang"], page.evaluate("document.documentElement.lang"))
        self.assertEqual(box["lines"], [[n, lines[n - 1] + "\n"] for n in (2, 3, 4)])
        self.assertEqual(page.evaluate("document.querySelectorAll('#md hr,#md h2').length"), 0)
        self.assertEqual(page.evaluate("OUTLINE_ENTRIES.map(e=>[e.title,e.pageLabel])"), [["본문 제목", "L7"]])
        shown = page.evaluate(
            "[...document.querySelectorAll('#md [data-line],#md [data-lo]')].flatMap(e=>e.dataset.line?[+e.dataset.line]:"
            "Array.from({length:+e.dataset.hi-+e.dataset.lo+1},(_,i)=>+e.dataset.lo+i))"
        )
        self.assertEqual(sorted({n for n in shown}), [n for n, ln in enumerate(lines, 1) if ln.strip()])

    def test_a_tap_on_a_front_matter_line_picks_the_block_and_saves_md_front(self):
        """A tap on a YAML line offers that line and the front matter block (no section: it is above the first heading), the
        block by default; the saved pin is lines 1-5, kind md:front, scope block, with no page; pins.md names md:front."""
        page = self.open_md()
        got = self.pick_line(page, 3)
        self.assertEqual((got["lo"], got["hi"], got["scope"]), (1, 5, "block"))
        self.assertEqual(got["levels"], [["raw", 3, 3, None], ["block", 1, 5, "front"]])
        self.assertEqual(
            page.evaluate("COMPOSE.current.quote"), "title: 실험 노트 tags: [markdown, front-matter] # 주석 줄"
        )
        self.assertEqual(
            page.evaluate("getComputedStyle(document.querySelector('#md .md-front pre .ln')).whiteSpace"), "pre-wrap"
        )
        self.save(page)
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual((rec["lo"], rec["hi"], rec["kind"], rec["scope"]), (1, 5, "md:front", "block"))
        self.assertNotIn("page", rec)
        md = self.talk(req("GET", "/pins.md"))[2].decode()
        row = next(ln for ln in md.splitlines() if ln.startswith("| ") and "L1-L5" in ln)
        self.assertIn("md:front", row)
        self.assertIn("| — |", row)


# TeX math kept as written (ADR-0032): the lab's t-star pair, which emphasis ate; currency, escaped dollars and a code
# span, which stay what they were; display math; inline math over a line end; math in a table and in a list.
MATH_FIXTURE = r"""# 수식 노트

중단 시점 $t^*$ 는 오차가 처음 늘어나는 달이고, $t^*=\infty$ 는 끝까지 늘지 않는다는 뜻이다.
가격은 $5 와 $10 이고, 이스케이프한 \$x\$ 는 글자다.
`$code$` 는 코드다.

$$
\mathrm{Gain}(t) = \frac{\mathrm{MSE}_{\text{no-TL}} - \mathrm{MSE}_{\text{arm}}}{\mathrm{MSE}_{\text{no-TL}}}
$$

여러 줄에 걸친 $a_1 +
b_2$ 뒤 문장.
마지막 줄.

| 기호 | 뜻 |
| --- | --- |
| $x_i$ | 건물 $i$ 의 *부하* |

- 목록의 $\Delta_{ij}$ 와 \(y_{i,t}\)
"""
MATH_LINE = MATH_FIXTURE.split("\n").index("$$") + 1  # the display math's opening line


class Math(MarkdownBase):
    """TeX math with no renderer to draw it (ADR-0036 D2's first fallback: the bundle does not load - an old cache, a
    stripped install, a network error): the source shows, every character of it, the lines around it hold, and display math
    is a block, md:math - the whole of ADR-0032 D7, which is what the viewer falls back to. The request for
    /vendor/katex/katex.mjs is refused here, so this is that path and not an accident. The drawn math this fixture gives
    when the bundle does load is test_viewer_markdown_math.py's."""

    MD_TEXT = MATH_FIXTURE

    def route(self, route):
        """The KaTeX module is refused: no renderer, so math stays as its characters."""
        if "/vendor/katex/" in route.request.url:
            return route.abort()
        return super().route(route)

    def test_no_renderer_leaves_every_formula_as_characters(self):
        """With the module refused nothing is drawn and no stylesheet is added, so the fixture reads exactly as it did
        before ADR-0036. Mutation: draw math anyway when the module is missing -> .md-tex appears, fails."""
        page = self.open_md()
        self.assertEqual(page.evaluate("document.querySelectorAll('#md .md-tex').length"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('#md .katex').length"), 0)
        self.assertEqual(page.evaluate("[...document.styleSheets].filter(s=>/katex/.test(s.href||'')).length"), 0)
        self.assertEqual(page.evaluate("renderContextOf(document.querySelector('#md')).tex"), 0)

    def test_math_shows_its_source_and_every_line_is_the_servers(self):
        """Each math span is a code-face element with its source text, delimiters included, and no emphasis takes a '*' or
        '_' of it; currency, escaped dollars and a code span stay what they were. The display math is one block over its
        three lines, each a line span; inline math over a line end keeps the text after it on its own line, and every
        drawn line names the server's line its text is on."""
        page = self.open_md()
        lines = server_lines(self.md)
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md code.md-math')].map(e=>e.textContent)"),
            ["$t^*$", "$t^*=\\infty$", "$a_1 +", "b_2$", "$x_i$", "$i$", "$\\Delta_{ij}$", "\\(y_{i,t}\\)"],
        )
        first = page.evaluate("document.querySelector(\"#md [data-line='3']\").closest('p').innerText")
        self.assertIn("$t^*$ 는 오차가 처음 늘어나는 달이고, $t^*=\\infty$ 는", first)
        self.assertIn("가격은 $5 와 $10 이고, 이스케이프한 $x$ 는 글자다.", first)
        self.assertEqual(page.evaluate("document.querySelectorAll('#md p em').length"), 0)
        self.assertEqual(page.evaluate("document.querySelector('#md td em').textContent"), "부하")
        self.assertEqual(page.evaluate("document.querySelector('#md p code:not(.md-math)').textContent"), "$code$")
        box = page.evaluate(
            "(()=>{const b=document.querySelector('#md [data-kind=math]'); return b&&{tag:b.tagName,lo:+b.dataset.lo,hi:+b.dataset.hi,"
            "lines:[...b.querySelectorAll('[data-line]')].map(e=>[+e.dataset.line,e.textContent])};})()"
        )
        self.assertEqual((box["tag"], box["lo"], box["hi"]), ("PRE", MATH_LINE, MATH_LINE + 2))
        self.assertEqual(box["lines"], [[n, lines[n - 1] + "\n"] for n in range(MATH_LINE, MATH_LINE + 3)])
        # Each text node under a line span and the line it names (as Drawing's): a piece of math is its source, other text
        # may have had its escapes ('\$') read and its markup (`) left out.
        spans = page.evaluate(
            "[...document.querySelectorAll('#md [data-line]')].flatMap(e=>{const w=document.createTreeWalker(e,NodeFilter.SHOW_TEXT),out=[];"
            "for(let t=w.nextNode();t;t=w.nextNode())out.push([+e.dataset.line,t.data]); return out;})"
        )
        for n, text in spans:
            for piece in text.split("\n"):
                read = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", lines[n - 1])
                self.assertTrue(piece.strip() in lines[n - 1] or piece.strip() in read, (n, piece))
        two = lines.index("b_2$ 뒤 문장.") + 1
        self.assertEqual([t.strip() for n, t in spans if n == two and t.strip()], ["b_2$", "뒤 문장."])
        self.assertEqual([t.strip() for n, t in spans if n == two + 1 and t.strip()], ["마지막 줄."])
        shown = page.evaluate(
            "[...document.querySelectorAll('#md [data-line],#md [data-lo]')].flatMap(e=>e.dataset.line?[+e.dataset.line]:"
            "Array.from({length:+e.dataset.hi-+e.dataset.lo+1},(_,i)=>+e.dataset.lo+i))"
        )
        self.assertEqual(sorted(set(shown)), [n for n, ln in enumerate(lines, 1) if ln.strip()])
        style = page.evaluate(
            "(()=>{const m=getComputedStyle(document.querySelector('#md code.md-math')),c=getComputedStyle(document.querySelector('#md p code:not(.md-math)'));"
            "return {font:m.fontFamily===c.fontFamily,tint:m.backgroundColor,code:c.backgroundColor,"
            "wrap:getComputedStyle(document.querySelector('#md .md-math-block .ln')).whiteSpace};})()"
        )
        self.assertTrue(style["font"])
        self.assertEqual(style["tint"], "rgba(0, 0, 0, 0)")
        self.assertNotEqual(style["code"], style["tint"])
        self.assertEqual(style["wrap"], "pre-wrap")

    def test_a_tap_on_display_math_picks_the_block_and_saves_md_math(self):
        """A tap on a line of the display math offers that line, the math block and the section, the block by default; its
        quote is the TeX as written; the saved pin is the block's lines, kind md:math, scope block, and pins.md names it."""
        page = self.open_md()
        got = self.pick_line(page, MATH_LINE + 1)
        self.assertEqual((got["lo"], got["hi"], got["scope"]), (MATH_LINE, MATH_LINE + 2, "block"))
        self.assertEqual(
            got["levels"][:2],
            [["raw", MATH_LINE + 1, MATH_LINE + 1, None], ["block", MATH_LINE, MATH_LINE + 2, "math"]],
        )
        self.assertEqual(got["levels"][2][0], "section")
        quote = page.evaluate("COMPOSE.current.quote")
        self.assertTrue(quote.startswith("$$ \\mathrm{Gain}(t) = \\frac{\\mathrm{MSE}_{\\text{no-TL}}"), quote)
        self.assertTrue(quote.endswith("$$"), quote)
        self.save(page)
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual(
            (rec["lo"], rec["hi"], rec["kind"], rec["scope"]), (MATH_LINE, MATH_LINE + 2, "md:math", "block")
        )
        md = self.talk(req("GET", "/pins.md"))[2].decode()
        row = next(ln for ln in md.splitlines() if ln.startswith("| ") and "L%d-L%d" % (MATH_LINE, MATH_LINE + 2) in ln)
        self.assertIn("md:math", row)


class FromAnotherDocument(MarkdownBase):
    """Arriving on the Markdown document from the LaTeX one while work for either is still in flight."""

    def hold_routes(self, page, part):
        """Route every request, holding back those whose URL holds part until the test forwards them (returned list)."""
        held = []

        def route(r):
            if part in r.request.url:
                return held.append(r)
            return self.route(r)

        page.route("**/*", route)
        return held

    def test_view_on_a_pin_waits_for_the_document_to_be_drawn(self):
        """[보기] on a Markdown pin while the LaTeX document is on screen: switchDoc settles before the source is read and
        drawn, so the jump waits for the draw - the pin's first line lands at the reading depth, not at the top the
        document was left at."""
        line = fixture_line("> 인용 첫")
        pid = self.save_via_api(line, line)
        page = self.open_md(1)
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&document.querySelectorAll('#doc .pg').length===2", timeout=10000)
        held = self.hold_routes(page, "/api/source")
        # the switch's own promise, settled after the jump's (registered on it first by the wrapper, so it runs first)
        page.evaluate(
            "(()=>{const s=switchDoc; window.switchDoc=k=>{const p=s(k); window.__sw=p.then(()=>1); return p;};"
            " jumpPin(%d);})()" % pid
        )
        page.evaluate("window.__sw")  # switched, the jump asked; the source read is still held
        self.assertEqual(page.evaluate("[DOC,!!document.querySelector('#md')]"), ["nt", False])
        self.assertEqual(len(held), 1)
        for r in held:
            self.forward(r)
        page.wait_for_function(SHOWN + "&&DOC==='nt'", timeout=10000)
        settle(page)
        got = page.evaluate(
            "(()=>{const L=document.getElementById('left'),lr=L.getBoundingClientRect(),"
            "r=document.querySelector(\"#md [data-line='%d']\").getBoundingClientRect();"
            " return [L.scrollTop>0,Math.round(r.top-(lr.top+lr.height*0.30))];})()" % line
        )
        self.assertTrue(got[0])
        self.assertLessEqual(abs(got[1]), 2, got)

    def test_the_latex_pdf_still_opening_does_not_take_the_outline(self):
        """Leaving the LaTeX document while its PDF is still being read: the Markdown document's outline is its headings
        after that read ends - the PDF's open, outline and pages are the document left behind's."""
        (Path(self.ms.dir) / BUILD1 / self.ms.pdf_name).write_bytes(outline_pdf(2, [("PDF 장", 0, [])]))
        page = self.open_md()
        page.wait_for_function("!!window.__pinVec.lib", timeout=10000)
        page.evaluate(
            "(()=>{window.__vo=[]; window.__lo=[]; const v=openVectorDocument,o=loadOutline;"
            " window.openVectorDocument=()=>{const p=v(); window.__vo.push(p); return p;};"
            " window.loadOutline=(d,g)=>{const p=o(d,g); window.__lo.push(p); return p;};})()"
        )
        held = self.hold_routes(page, "/pdf?")
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&document.querySelectorAll('#doc .pg').length===2", timeout=10000)
        self.wait_held(page, held)  # it is asked for once a page's picture is there (pdf/flow-pictures.ts)
        self.assertEqual(len(held), 1)
        page.evaluate("switchDoc('nt')")
        page.wait_for_function(SHOWN + "&&DOC==='nt'", timeout=10000)
        heads = page.evaluate("MARKDOWN_VIEW.heads.map(h=>h.title)")
        self.assertEqual(page.evaluate("OUTLINE_ENTRIES.map(e=>e.title)"), heads)
        for r in held:
            self.forward(r)
        page.evaluate("Promise.all(window.__vo)")  # the PDF's open ends (and the Markdown document's, at once)
        page.evaluate("Promise.all(window.__lo)")  # and any outline read it started
        self.assertEqual(page.evaluate("[OUTLINE_DOC,OUTLINE_ENTRIES.map(e=>e.title)]"), ["nt", heads])


class Security(MarkdownBase):
    """The security fixture is drawn inert: nothing runs, nothing is fetched, only the allowed links open."""

    def route(self, route):
        """Record every request the page makes to another host before aborting it."""
        u = urlparse(route.request.url)
        if u.netloc != "viewer.test":
            self.away.append(route.request.url)
            return route.abort()
        return super().route(route)

    def setUp(self):
        self.away = []
        super().setUp()

    def test_raw_html_scripts_and_handlers_are_inert(self):
        """The raw HTML block is a placeholder with its line, inline tags are code text; no script, img, iframe, object or
        embed element and no on* attribute is in the document; nothing it holds has run; no dialog opened."""
        dialogs = []
        page = self.open_md()
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.locator("#md b, #md .md-html, #md .md-html-in").first.hover()
        got = page.evaluate(
            "({bad:document.querySelectorAll('#md script,#md img,#md iframe,#md object,#md embed,#md style,#md link').length,"
            "on:[...document.querySelectorAll('#md *')].filter(e=>[...e.attributes].some(a=>/^on/i.test(a.name))).length,"
            "ran:window.__mdRan||0,html:[...document.querySelectorAll('#md .md-html')].map(e=>e.textContent),"
            "inl:[...document.querySelectorAll('#md .md-html-in')].map(e=>e.textContent)})"
        )
        self.assertEqual((got["bad"], got["on"], got["ran"]), (0, 0, 0))
        self.assertEqual(len(got["html"]), 1)
        self.assertIn("HTML 1줄 · 그리지 않습니다", got["html"][0])
        self.assertIn('<b onmouseover="window.__mdRan=4">', got["inl"])
        self.assertEqual(dialogs, [])

    def test_only_another_origins_web_link_and_mailto_open(self):
        """Every link element of the document is one of OPEN_LINKS, opening a new tab without referrer or opener; the in-
        document heading link is a button-like anchor; every other link token - javascript:, data:, ftp:, a custom scheme,
        relative and scheme-relative paths, the viewer's own origin in any spelling, loopback with a trailing dot, through
        inline, reference and autolink tokens, a URL with credentials - is inert text naming its target."""
        page = self.open_md()
        got = page.evaluate(
            "[...document.querySelectorAll('#md a[href]')].map(a=>[a.getAttribute('href'),a.target,a.rel])"
        )
        self.assertEqual([g[0] for g in got], OPEN_LINKS)
        self.assertTrue(all(t == "_blank" and r == "noopener noreferrer" for _, t, r in got))
        inert = page.evaluate("[...document.querySelectorAll('#md .md-rel')].map(e=>e.dataset.tip)")
        # markdown-it's own denylist leaves javascript: and data:text/html as plain text (no link token at all).
        text = page.evaluate("document.querySelector('#md').textContent")
        self.assertIn("[자바](javascript:window.__mdRan=6)", text)
        for target in (
            "data:image/png",
            "ftp://example.org/f",
            "ftp://example.org/g",
            "myapp://open",
            "docs/x.md",
            "/api/pins",
            "//evil.example/x",
            "http://viewer.test/api/meta",
            "http://viewer.test./api/meta",
            "HTTP://VIEWER.TEST/api/pins",
            "http://localhost.:18999/api/pins",
            "http://LOCALHOST..:18999/api/meta",
            "http://viewer.test./api/source",
            "http://127.0.0.1.:18999/api/meta",
            "https://u:p@example.org/",
        ):
            with self.subTest(target=target):
                self.assertTrue(any(target.lower() in t.lower() for t in inert), (target, inert))
        self.assertEqual(page.evaluate("document.querySelectorAll('#md .md-anchor[data-act=md-anchor]').length"), 1)

    def test_nothing_is_fetched_from_another_host(self):
        """The remote images (an img in the raw HTML, a Markdown image) are never fetched: the image is its alt text with its
        address and why in the tip (a tree image does load, test_viewer_markdown_assets.py), and the page asked no host but
        its own."""
        page = self.open_md()
        settle(page)
        self.assertEqual(self.away, [])
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md .md-img')].map(e=>[e.textContent,e.dataset.tip])"),
            [["그림: 원격 그림", "원격 그림은 불러오지 않습니다 · https://tracker.example/pixel.png"]],
        )

    def test_an_in_document_link_goes_to_its_heading_and_its_enter_asks_the_input_method_first(self):
        """[제목으로](#코드와-인용) scrolls that heading to the top on Enter - but not on the Enter that ended a Hangul
        composition: here the field it composed in leaves the document as the composition ends and the focus lands on the
        link (the case imeTail keeps: the key goes on where the focus went, docs/handbook/viewer.md §조합을 끝내는 키), as
        ibus-hangul hands that Enter on (ime_end_with). The global key path asks imeKey before it activates the link."""
        page = self.open_md()
        page.evaluate(
            "(()=>{const a=document.querySelector('#md .md-anchor'),i=document.createElement('input'); i.id='md-probe'; a.after(i);"
            "i.addEventListener('compositionend',()=>{a.focus(); i.remove();},{once:true}); i.focus();})()"
        )
        cdp = page.context.new_cdp_session(page)
        ime_compose(cdp, "ㄱ", "가")
        ime_end_with(cdp, "Enter", "가")
        settle(page)
        self.assertTrue(page.evaluate("document.activeElement.classList.contains('md-anchor')"))
        self.assertNotEqual(page.evaluate("document.querySelector('#section-current').textContent"), "코드와 인용")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#section-current').textContent==='코드와 인용'", timeout=5000)


class HeadingLinks(MarkdownBase):
    """Links inside a document, by the names GitHub gives its headings."""

    HEADINGS = {
        '<a name="install"></a>Install it': "install-it",
        "Setup <sub>beta</sub> notes": "setup-beta-notes",
        "हिन्दी शीर्षक": "हिन्दी-शीर्षक",
        "Cafe\u0301": "cafe\u0301",
        "넓이 10 m² ½": "넓이-10-m-",
        "Build ![상태](https://ci.example/badge.svg)": "build-",
        "![로고](missing.png) Limn": "-limn",
        "`a_b` and **c.d**": "a_b-and-cd",
    }
    MD_TEXT = "# 노트\n\n" + "".join("## %s\n\n본문\n\n" % h for h in HEADINGS)

    def test_a_heading_is_found_by_githubs_name_for_it(self):
        """A heading's name is its text alone, as GitHub reads it: a raw HTML tag and an image give nothing to it, a
        combining mark is part of its word, and '²' or '½' is no digit. A link by that name goes to the heading."""
        page = self.open_md()
        for at, (heading, slug) in enumerate(self.HEADINGS.items(), start=1):
            with self.subTest(heading=heading):
                self.assertEqual(page.evaluate("id=>goToSlug(encodeURIComponent(id))", slug), at)


class ByteOrderMark(MarkdownBase):
    """A file saved with a byte-order mark before its first character, as Windows editors do."""

    def test_the_first_line_is_read_as_markdown(self):
        """The mark is no part of the first line's text: a heading there is a heading, in the outline too, a list is a list
        and a fence a code block, each on line 1."""
        page = self.open_md()
        for text, kind in (("# 제목\n\n본문\n", "h1"), ("- 하나\n- 둘\n", "li"), ("```\nx\n```\n", "pre")):
            with self.subTest(kind=kind):
                self.write("\ufeff" + text)
                self.redraw(page)
                self.assertEqual(
                    page.evaluate("k=>document.querySelector('#md '+k)?.closest('[data-lo]').dataset.lo", kind), "1"
                )
                if kind == "h1":
                    self.assertEqual(page.evaluate("MARKDOWN_VIEW.heads.map(h=>h.title)"), ["제목"])

    def test_the_mark_is_shown_in_no_text_but_that_of_line_1(self):
        """A paragraph on line 1 begins with the mark, as the file does. One further down - after an empty line, or after a
        link's address, which draws nothing - does not."""
        page = self.open_md()
        for text, first in (
            ("본문\n", "\ufeff본문"),
            ("\n본문\n", "본문"),
            ("[가]: https://a.example\n\n본문\n", "본문"),
        ):
            with self.subTest(text=text):
                self.write("\ufeff" + text)
                self.redraw(page)
                self.assertEqual(page.evaluate("document.querySelector('#md p').textContent"), first)


class InertAddresses(MarkdownBase):
    """What the tips of links and images that are not opened call their target."""

    MD_TEXT = (
        "# 노트\n\n[규정](부록/운영규정.txt) [밖](../상위/계획.md) [몫](할인%2350%25.txt)\n\n"
        "![](../상위/배치도.png) ![표](부록/표.한글)\n\n"
        "[줄](가%0A나.txt) [뜻](a%2523.txt) [숨김](가%E2%80%AE나.txt) [빈칸](가%20나.txt)\n\n"
        "[해](규정[2024]{안}^2.txt) [괄호](<가 [나].txt>)\n"
    )

    def test_a_tip_names_the_path_as_it_is_written(self):
        """A path of Hangul, or with brackets in it, is read as it is written, not in the percent codes markdown-it puts
        it in; a '#', a '%', a line break or a character that reorders text in a file's name keeps its code; an image
        without an alt text shows the same."""
        page = self.open_md()
        tips = page.evaluate("[...document.querySelectorAll('#md .md-rel,#md .md-img')].map(e=>e.dataset.tip)")
        self.assertEqual(
            [tip.split(" · ")[1] for tip in tips],
            ["부록/운영규정.txt", "../상위/계획.md", "할인%2350%25.txt", "../상위/배치도.png", "부록/표.한글"]
            + ["가%0A나.txt", "a%2523.txt", "가%E2%80%AE나.txt", "가 나.txt"]
            + ["규정[2024]{안}^2.txt", "가 [나].txt"],
        )
        self.assertEqual(page.locator("#md .md-img").first.text_content(), "그림: ../상위/배치도.png")


class Picking(MarkdownBase):
    """Picks, the ladder and the saved pin."""

    def test_a_line_pick_borrows_only_the_composer_when_the_pin_list_is_closed(self):
        page = self.open_md()
        page.click("#nav-side")
        settle(page)
        self.pick_line(page, 4)
        self.assertTrue(page.locator("#note").is_visible())
        self.assertTrue(page.locator("#list").is_hidden())
        self.save(page)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertTrue(page.locator("#list").is_hidden())

    def test_a_click_picks_the_block_with_the_three_rungs_and_saves_no_page(self):
        """A click on a paragraph's line: the composer offers the line, the paragraph (default) and the heading's section; the
        saved pin is that block's lines, kind md:paragraph, scope block, and carries no page, frac or pdf_build; pins.md writes
        '—' in its page column; the line gets a mark and a gutter badge, and the card's head names no page."""
        page = self.open_md()
        got = self.pick_line(page, 4)
        self.assertEqual((got["lo"], got["hi"], got["scope"]), (3, 5, "block"))
        self.assertEqual([lv[0] for lv in got["levels"]], ["raw", "block", "section"])
        self.assertEqual(got["levels"][0][1:3], [4, 4])
        self.assertEqual(got["levels"][1][3], "paragraph")
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md .md-sel')].map(e=>+(e.dataset.line||e.dataset.lo))"),
            [3, 4, 5],
        )
        # Each rung says what it takes, after its lines (no 'undefined'); the chosen lines have a primary outline over their
        # tint, apart from a pin's; the location line names no page and no 'Markdown'.
        tips = page.evaluate(
            "[...document.querySelectorAll('#c-levels button')].map(b=>[b.dataset.tip,b.getAttribute('aria-description')||b.dataset.tip])"
        )
        self.assertEqual(len(tips), 3)
        for tip, desc in tips:
            with self.subTest(tip=tip):
                self.assertRegex(tip, r"^L\d+(-L\d+)? · \S")
                self.assertNotIn("undefined", tip + desc)
        self.assertIn("블록", tips[1][0])
        self.assertIn("제목", tips[2][0])
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#md .md-sel')).outlineStyle"), "solid")
        self.assertTrue(page.evaluate("document.getElementById('c-page').hidden"))
        self.save(page)
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual(
            (rec["lo"], rec["hi"], rec["kind"], rec["scope"], rec["doc"]), (3, 5, "md:paragraph", "block", "nt")
        )
        for field in ("page", "frac", "pdf_build"):
            self.assertNotIn(field, rec)
        md = self.talk(req("GET", "/pins.md"))[2].decode()
        row = next(ln for ln in md.splitlines() if ln.startswith("| ") and "L3-L5" in ln)
        self.assertIn("| — |", row)
        self.assertIn("md:paragraph", row)
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md .md-badge')].map(b=>b.textContent)"), [str(rec["id"])]
        )
        self.assertEqual(page.evaluate("document.querySelectorAll('#md .md-pin').length"), 3)
        head = page.evaluate("document.querySelector('.pin .go-all .lbl').textContent")
        self.assertEqual(head, "No. %d · “%s…”" % (rec["id"], rec["quote"][:40].rstrip()))
        page.locator(".pin .b-fold").evaluate("e => e.click()")
        head = page.evaluate("document.querySelector('.pin .go-all .lbl').textContent")
        self.assertEqual(head, "No. %d · L3-L5" % rec["id"])

    def test_quoted_passage_survives_save_reload_and_context_switch(self):
        """The browser selection crosses emphasis and a soft break. Both quote controls switch to the source context."""
        page = self.open_md()
        page.set_default_timeout(6000)
        page.evaluate("""() => {
          const first = document.querySelector('#md [data-line="3"]').firstChild;
          const last = document.querySelector('#md [data-line="4"] strong').firstChild;
          getSelection().setBaseAndExtent(last, last.length, first, 3);
          first.parentElement.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
        }""")
        page.wait_for_function("COMPOSE.current && COMPOSE.current.scope === 'raw'", timeout=5000)
        quote = page.locator("#c-quote .q-t").text_content()
        self.assertEqual(quote, "첫 줄이다. 문단 둘째 줄에 굵은 글")
        read = """name => {
          const ink = CSS.highlights.get('limn-md-' + name);
          return ink ? [...ink].map(range => range.toString().replace(/\\s+/g,' ')) : [];
        }"""
        self.assertEqual(page.evaluate(read, "choice"), [quote])
        self.assertEqual(page.locator("#md .md-exact").count(), 2)
        page.locator("#c-quote").click()
        self.assertEqual(page.evaluate(read, "choice"), [])
        self.assertEqual(page.locator("#md .md-sel:not(.md-exact)").count(), 2)
        page.locator("#c-quote").click()
        self.assertEqual(page.evaluate(read, "choice"), [quote])
        self.save(page)
        self.assertEqual(page.evaluate(read, "open"), [quote])
        self.assertEqual(page.evaluate(read, "choice"), [])
        page.reload()
        page.wait_for_selector("#md .md-badge")
        settle(page)  # boot draws the badges once more, and a press across that redraw reaches no badge
        self.assertEqual(page.evaluate(read, "open"), [quote])
        self.assertEqual(page.locator("#md .md-pin").count(), 0)
        page.locator("#md .md-badge").click()
        card_quote = page.locator(".pin.cur .quote")
        card_quote.click()
        self.assertEqual(page.evaluate(read, "open"), [])
        self.assertEqual(page.locator("#md .md-pin").count(), 2)
        card_quote.click()
        self.assertEqual(page.evaluate(read, "open"), [quote])
        self.assertEqual(page.locator("#md .md-badge").count(), 1)

    def test_ambiguous_passage_keeps_the_live_occurrence_and_falls_back_after_reload(self):
        """Only the live range distinguishes two identical words on the same source line."""
        self.write("one again two again three")
        page = self.open_md()
        page.evaluate("""() => {
          const text = document.querySelector('#md [data-line="1"]').firstChild;
          getSelection().setBaseAndExtent(text,14,text,19);
          text.parentElement.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
        }""")
        page.wait_for_function("COMPOSE.current && COMPOSE.current.quote === 'again'", timeout=5000)
        self.assertEqual(page.evaluate("[...CSS.highlights.get('limn-md-choice')][0].startOffset"), 14)
        self.save(page)
        page.reload()
        page.wait_for_selector("#md .md-badge", timeout=6000)
        self.assertFalse(page.evaluate("CSS.highlights.has('limn-md-open')"))
        self.assertEqual(page.locator("#md .md-pin").count(), 1)

    def test_a_quote_at_the_storage_limit_can_be_a_prefix(self):
        """A long drag must not silently shrink to its first 160 characters on reload."""
        self.write("Long " + "x" * 160 + " tail.")
        self.save_via_api(1, 1, kind="lines", scope="raw", quote="x" * 160)
        page = self.open_md(1)
        self.assertFalse(page.evaluate("CSS.highlights.has('limn-md-open')"))
        self.assertEqual(page.locator("#md .md-pin").count(), 1)

    def test_saved_passage_tracks_wrapped_words_and_ignores_other_lines(self):
        """Another occurrence outside the source lines cannot move the badge to a different paragraph."""
        self.write("Other phrase here.\n\n" + "Middle " * 34 + "phrase here. More words.")
        self.save_via_api(3, 3, kind="lines", scope="raw", quote="phrase here")
        page = self.open_md(1)
        for width in (1400, 520):
            page.set_viewport_size({"width": width, "height": 850})
            page.wait_for_function(
                """() => {
              const ink = CSS.highlights.get('limn-md-open');
              if (!ink || ink.size !== 1) return false;
              const [range] = ink;
              const badge = document.querySelector('#md .md-badges');
              return range.toString() === 'phrase here' && range.startContainer.parentElement.dataset.line === '3'
                && Math.abs(range.getBoundingClientRect().top - badge.getBoundingClientRect().top) < 2;
            }""",
                timeout=5000,
            )
        self.write("Other phrase here.\n\nThere are no matching words now.")
        self.redraw(page)
        self.assertFalse(page.evaluate("CSS.highlights.has('limn-md-open')"))
        self.assertEqual(page.locator("#md .md-pin").count(), 1)

    def test_a_drag_picks_the_lines_it_covers(self):
        """A mouse drag from line 3 into line 4 picks lines 3-4 at the chosen-lines rung; a triple click that ends at the
        start of the next block does not take that block's line."""
        page = self.open_md()
        # A source line's span may begin on the visual row where the line before it ends (its soft break is a space): the
        # drag runs from line 3's first box to the middle of line 4's last one.
        x0, y0, x1, y1 = page.evaluate(
            "(()=>{const r=n=>[...document.querySelector(`#md [data-line='${n}']`).getClientRects()],a=r(3)[0],b=r(4).at(-1);"
            "return [a.left+2,a.top+a.height/2,b.left+b.width/2,b.top+b.height/2];})()"
        )
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y1, steps=6)
        page.mouse.up()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.scope==='raw'", timeout=5000)
        self.assertEqual(page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi]"), [3, 4])
        page.evaluate("discardSelection()")
        page.locator("#md [data-line='%d']" % fixture_line("인용 첫")).click(click_count=3)
        # The last release's pick, not the second press's word, is what the triple click chose: wait until it has run.
        settle(page)
        self.assertEqual(
            page.evaluate("[COMPOSE.current.scope,COMPOSE.current.lo,COMPOSE.current.hi]"),
            ["raw", fixture_line("인용 첫"), fixture_line("인용 둘째")],
        )

    def test_an_end_that_takes_nothing_of_its_line_leaves_that_line_out(self):
        """A selection takes the lines it shows something of. Safari puts the start of a drag that begins at a line's first
        letter at the end of the line before, so the pick began a line too early there and its block with it; an end at a
        line's first letter left that line out already. A picture has no letters and is something all the same: a selection
        that ends after one or begins before one takes its line."""
        page = self.open_md()
        picture = '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"><rect width="20" height="10"/></svg>'
        page.route("**/api/asset?**", lambda route: route.fulfill(body=picture, content_type="image/svg+xml"))
        self.write("첫째 줄\n둘째 줄 ![그림](p.png)\n![그림](p.png) 셋째 줄\n\n다음 문단.\n넷째 줄\n")
        self.redraw(page)
        until(page, "[...document.querySelectorAll('#md img')].filter(i=>i.complete&&i.naturalWidth).length===2")
        pick = (
            "([from,to])=>{const line=n=>document.querySelector(`#md [data-line='${n}']`),r=document.createRange();"
            "const put=([n,at],start)=>{const l=line(n),img=l.querySelector('img');let e=img;while(e&&e.parentNode!==l)e=e.parentNode;"
            "const k=at==='first'?0:at==='last'?l.childNodes.length:[...l.childNodes].indexOf(e)+(at==='after'?1:0);"
            "start?r.setStart(l,k):r.setEnd(l,k);};put(from,true);put(to,false);"
            "const s=getSelection();s.removeAllRanges();s.addRange(r);discardSelection();s.removeAllRanges();s.addRange(r);"
            "const c=pickSelection(null)&&COMPOSE.current;return c&&[[c.lo,c.hi],c.levels.map(l=>[l.lo,l.hi])];}"
        )
        for name, ends, lines, levels in (
            ("start past a line", ((1, "last"), (3, "last")), [2, 3], [[2, 3], [1, 3]]),
            ("start past a paragraph", ((3, "last"), (6, "last")), [5, 6], [[5, 6]]),
            ("start before a line's last picture", ((2, "before"), (3, "last")), [2, 3], [[2, 3], [1, 3]]),
            ("end after a line's first picture", ((2, "first"), (3, "after")), [2, 3], [[2, 3], [1, 3]]),
            ("end before a line's first picture", ((1, "first"), (3, "before")), [1, 2], [[1, 2], [1, 3]]),
            ("nothing but the break between two lines", ((1, "last"), (2, "first")), [1, 1], [[1, 1], [1, 3]]),
        ):
            with self.subTest(name):
                self.assertEqual(page.evaluate(pick, [list(end) for end in ends]), [lines, levels])

    def test_a_triple_click_picks_its_lines_when_each_press_lands_before_the_last_ones_pick(self):
        """A triple click on the quote's first line picks the quote's two lines at the chosen-lines rung even when each
        press lands before the page has run the pick the release before it deferred - a busy page, where the browser takes
        input ahead of timers. That pick belongs to its own press: run after the next press went down, it took that press's
        selection, and its note-field focus took the selection away, so the click that followed counted as a tap and
        chose the quote's block instead (Chromium and Firefox alike). The page's clock stands still, so that order is the
        test's, not the machine's."""
        page = self.open_md(clock=clock_now())
        box = self.line_el(page, fixture_line("인용 첫")).bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        clock_still(page)
        for n in (1, 2, 3):
            page.mouse.down(click_count=n)
            page.clock.run_for(1)  # what the release before left runs now, after this press
            page.mouse.up(click_count=n)
        page.clock.resume()
        settle(page)
        self.assertEqual(
            page.evaluate("[COMPOSE.current.scope,COMPOSE.current.lo,COMPOSE.current.hi]"),
            ["raw", fixture_line("인용 첫"), fixture_line("인용 둘째")],
        )

    def test_a_triple_click_on_the_last_paragraph_picks_its_line(self):
        """A triple click on the document's last paragraph picks its line at the chosen-lines rung, as on any other
        paragraph. Chromium ends that selection past the document's article, in the element after it - there is no next
        block inside it to end at (Firefox ends it in the paragraph) - and a selection reaching out of #md was dropped
        whole, so the first click's block pick stood. Only the part of a selection inside the document counts now, and the
        quote is that part's text."""
        page = self.open_md()
        last = fixture_line("마지막 문단.")
        # Where the selection ends as the third press is released, before the pick moves the focus to the note field.
        page.evaluate(
            "window.__mdEnd=null;document.addEventListener('mouseup',()=>{const s=getSelection();"
            "if(s.rangeCount)__mdEnd=document.getElementById('md').contains(s.getRangeAt(0).endContainer);},true)"
        )
        page.locator("#md [data-line='%d']" % last).click(click_count=3)
        settle(page)
        if self.BROWSER_ENGINE != "firefox":
            self.assertIs(page.evaluate("__mdEnd"), False)  # the case this test is for
        self.assertEqual(
            page.evaluate("[COMPOSE.current.scope,COMPOSE.current.lo,COMPOSE.current.hi]"), ["raw", last, last]
        )
        self.assertEqual(page.evaluate("COMPOSE.current.quote"), "마지막 문단.")

    def test_a_selection_from_outside_the_document_into_it_picks_only_the_documents_lines(self):
        """A selection that starts outside the article (above it, in the document column) and ends inside it picks the
        lines from the document's first line to the line it ends in. One with both ends outside the article picks nothing,
        as before: one that does not touch it, and select-all (on a touch screen a resting selection is picked, so a
        keyboard's select-all would otherwise open the composer on the whole document)."""
        page = self.open_md()
        page.evaluate("discardSelection()")
        got = page.evaluate(
            "(()=>{const md=document.getElementById('md'),r=document.createRange(),l=md.querySelector(\"[data-line='4']\");"
            "r.setStartBefore(md); r.setEnd(l.firstChild,1); const s=getSelection(); s.removeAllRanges(); s.addRange(r);"
            "const ok=pickSelection(null); return [ok,COMPOSE.current&&COMPOSE.current.lo,COMPOSE.current&&COMPOSE.current.hi];})()"
        )
        self.assertEqual(got, [True, 1, 4])
        page.evaluate("discardSelection()")
        outside = page.evaluate(
            "(()=>{const r=document.createRange(),c=document.getElementById('bar1');r.selectNodeContents(c);"
            "const s=getSelection(); s.removeAllRanges(); s.addRange(r); return pickSelection(null);})()"
        )
        self.assertFalse(outside)
        everything = page.evaluate(
            "(()=>{const s=getSelection(); s.selectAllChildren(document.body); return [pickSelection(null),!!COMPOSE.current];})()"
        )
        self.assertEqual(everything, [False, False])
        # From above the article to its very start: cut back, nothing of the document is left.
        empty = page.evaluate(
            "(()=>{const md=document.getElementById('md'),r=document.createRange();r.setStartBefore(md);r.setEnd(md,0);"
            "const s=getSelection(); s.removeAllRanges(); s.addRange(r); return [pickSelection(null),!!COMPOSE.current];})()"
        )
        self.assertEqual(empty, [False, False])

    def test_a_selection_past_the_end_takes_a_last_block_with_no_text(self):
        """A selection from the first paragraph to past the article takes the document's last block even when that block
        has no character of its own - a closing thematic break, an empty fenced code block. Cut back to that block's end, the
        selection did not end at the start of a next block (the rule that leaves such a line out is for an end inside the
        document), so the block's lines stay in."""
        page = self.open_md()
        for name, text, hi in (("rule", "첫 문단.\n\n---\n", 3), ("empty code", "첫 문단.\n\n```\n```\n", 4)):
            with self.subTest(last=name):
                self.write(text)
                self.redraw(page)
                settle(page)
                got = page.evaluate(
                    "(()=>{const md=document.getElementById('md'),r=document.createRange(),l=md.querySelector(\"[data-line='1']\");"
                    "r.setStart(l.firstChild,0); r.setEndAfter(md); const s=getSelection(); s.removeAllRanges(); s.addRange(r);"
                    "return [pickSelection(null),COMPOSE.current&&COMPOSE.current.lo,COMPOSE.current&&COMPOSE.current.hi];})()"
                )
                self.assertEqual(got, [True, 1, hi])
                page.evaluate("discardSelection()")

    def test_a_cut_back_selection_starts_at_a_line_and_quotes_the_rendered_text(self):
        """Cut back at its start, a selection begins at the document's first line, not at the first block: from above the
        article into the first line of a three-line paragraph it picks that one line. Cut back at its end, its quote is the
        text as rendered: two paragraphs through the article's end quote with a space between them (a range's own text runs
        the paragraphs together)."""
        page = self.open_md()
        self.write("첫째 줄\n둘째 줄\n셋째 줄\n\n마지막 문단.\n")
        self.redraw(page)
        settle(page)
        into_first = page.evaluate(
            "(()=>{const md=document.getElementById('md'),r=document.createRange(),l=md.querySelector(\"[data-line='1']\");"
            "r.setStartBefore(md); r.setEnd(l.firstChild,2); const s=getSelection(); s.removeAllRanges(); s.addRange(r);"
            "return [pickSelection(null),COMPOSE.current&&COMPOSE.current.lo,COMPOSE.current&&COMPOSE.current.hi];})()"
        )
        self.assertEqual(into_first, [True, 1, 1])
        page.evaluate("discardSelection()")
        through_end = page.evaluate(
            "(()=>{const md=document.getElementById('md'),r=document.createRange(),l=md.querySelector(\"[data-line='3']\");"
            "r.setStart(l.firstChild,0); r.setEndAfter(md); const s=getSelection(); s.removeAllRanges(); s.addRange(r);"
            "return [pickSelection(null),COMPOSE.current&&COMPOSE.current.lo,COMPOSE.current&&COMPOSE.current.hi,"
            "COMPOSE.current&&COMPOSE.current.quote];})()"
        )
        self.assertEqual(through_end, [True, 3, 5, "셋째 줄 마지막 문단."])
        # The quote is what the selection's own text would be for the part inside the document, whatever the blocks are.
        for name, text in (
            ("paragraphs", "First paragraph.\n\nLast paragraph.\n"),
            ("html", "First paragraph.\n\n<div>hidden HTML</div>\n"),
        ):
            with self.subTest(blocks=name):
                page.evaluate("discardSelection()")
                self.write(text)
                self.redraw(page)
                settle(page)
                quote, want = page.evaluate(
                    "(()=>{const md=document.getElementById('md'),s=getSelection(),f=md.querySelector(\"[data-line='1']\");"
                    "const r=document.createRange(); r.setStart(f.firstChild,0); r.setEndAfter(md); s.removeAllRanges(); s.addRange(r);"
                    "pickSelection(null); const q=COMPOSE.current&&COMPOSE.current.quote;"
                    "const els=lineElements(),e=els[els.length-1],r2=document.createRange(); r2.setStart(f.firstChild,0);"
                    "r2.setEnd(e,e.childNodes.length); s.removeAllRanges(); s.addRange(r2);"
                    "return [q,s.toString().replace(/\\s+/g,' ').trim().slice(0,160)];})()"
                )
                self.assertEqual(quote, want)

    def test_a_tap_on_a_block_no_longer_than_its_lines_picks_the_block(self):
        """A tap on a block whose lines are all the tapped lines - a raw HTML block's placeholder, a one-line paragraph -
        picks the block as a tap on any block does: the block's rung stands first with the chosen lines merged into it, and
        the pin is md:<kind>, scope block (it was saved as lines). A drag over the same one line still picks the line."""
        page = self.open_md()
        ladder = "COMPOSE.current.levels.map(l=>[l.level,l.lo,l.hi,l.env||null,l.merged||[]])"
        html, last = fixture_line("<div onclick="), fixture_line("마지막 문단.")
        for where, kind, n in (
            ("#md .md-html[data-lo='%d']" % html, "html", html),
            ("#md [data-line='%d']" % last, "paragraph", last),
        ):
            with self.subTest(kind=kind):
                page.locator(where).click()
                page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===%d" % n, timeout=5000)
                self.assertEqual(
                    page.evaluate("[COMPOSE.current.scope,COMPOSE.current.lo,COMPOSE.current.hi]"), ["block", n, n]
                )
                self.assertEqual(page.evaluate(ladder)[0], ["block", n, n, kind, ["raw"]])
                self.save(page)
                rec = records(ps.APP.C.state)[-1]
                self.assertEqual((rec["lo"], rec["hi"], rec["kind"], rec["scope"]), (n, n, "md:" + kind, "block"))
        box = page.locator("#md [data-line='%d']" % last).bounding_box()
        assert box
        y = box["y"] + box["height"] / 2
        page.mouse.move(box["x"] + 1, y)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] - 1, y, steps=5)
        page.mouse.up()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.scope==='raw'", timeout=5000)
        settle(page)
        self.assertEqual(page.evaluate(ladder)[0], ["raw", last, last, None, ["block"]])

    def test_a_table_cell_picks_its_row_and_the_block_is_the_table(self):
        """A click in a cell: the chosen lines are its row's one line; the block rung is the whole table (md:table)."""
        page = self.open_md()
        page.locator("#md td", has_text="나").click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo>0", timeout=5000)
        levels = page.evaluate("COMPOSE.current.levels.map(l=>[l.level,l.lo,l.hi,l.env])")
        row = fixture_line("| 나 |")
        self.assertEqual(levels[0][:3], ["raw", row, row])
        self.assertEqual(levels[1], ["block", fixture_line("| 종류"), row, "table"])

    def test_a_heading_tap_picks_its_section(self):
        """A click on a heading chooses its section: from the heading to the line before the next heading of its level."""
        page = self.open_md()
        page.locator("#md h2", has_text="목록").click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo>0", timeout=5000)
        lo = fixture_line("## 목록")
        self.assertEqual(
            page.evaluate("[COMPOSE.current.scope,COMPOSE.current.lo,COMPOSE.current.hi]"),
            ["section", lo, fixture_line("2. 번호 둘")],
        )

    def test_a_pick_beside_a_code_span_over_a_line_end_takes_its_own_line(self):
        """A word on the line where a code span that began a line earlier ends is that line's: its pick takes the line, not
        the paragraph, and the pin saved on it marks that line alone - the line's part of the span with it."""
        page = self.open_md()
        lo = fixture_line("코드 표시가") + 1
        page.locator("#md [data-line='%d']" % lo).last.dblclick()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.scope==='raw'", timeout=5000)
        self.assertEqual(page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi]"), [lo, lo])
        self.save_via_api(lo, lo, kind="lines", scope="raw")
        page.reload()
        page.wait_for_selector("#md .md-badge")
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#md .md-pin')].map(e=>[e.dataset.line,e.textContent.trim()])"
            ),
            [[str(lo), "넘으면"], [str(lo), "뒤의 글도 제 줄에 있다."]],
        )

    def test_a_triple_click_takes_its_paragraph_whatever_block_follows(self):
        """A triple click on a paragraph takes the paragraph's lines, however the browser ends the selection: at the start
        of the next block, or - before a table or a rule, in Chromium - in the document's column between the two, which is
        on no line; the pick was then refused, and the first click's one line stayed. The lines between the two blocks that
        nothing is drawn of (a code block's opening fence, a reference definition) are not in the selection either."""
        page = self.open_md()
        for name, block in (
            ("table", "| a | b |\n| - | - |\n| c | d |"),
            ("rule", "***"),
            ("code", "```py\nx = 1\n```"),
            ("definition", "[r]: https://example.org\n\nnext"),
            ("html blocks", "<div>\n\n<p>x</p>\n\n</div>"),
            ("image", "![x](https://example.org/a.png)"),
        ):
            with self.subTest(name):
                self.write("first line of the paragraph\nsecond line of it\n\n%s\n\nlast\n" % block)
                self.redraw(page)
                page.evaluate("discardSelection()")
                page.locator("#md [data-line='1']").click(click_count=3)
                settle(page)
                self.assertEqual(
                    page.evaluate("[COMPOSE.current.scope,COMPOSE.current.lo,COMPOSE.current.hi]"), ["raw", 1, 2]
                )

    def test_review_on_a_line_badge_keeps_the_document_and_draft(self):
        author = actor(ALICE)
        ps.APP.people_directory.record(author)
        line = fixture_line("문단 둘째 줄")
        pin = add_pin(
            {"doc": "nt", "file": str(self.md), "lo": line, "hi": line, "note": "Check this line"}, author
        ).record["id"]
        code, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", {"reply": "Done"}))
        self.assertEqual(code, 200, body)
        page = self.open_md()
        page.locator("#md .md-badge.rv").click(timeout=5000)
        page.click(".mark-review .mark-change", timeout=5000)
        page.wait_for_selector(".review-change-detail", timeout=5000)
        self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        self.assertFalse(page.is_visible(".review-change-pair"))
        page.click(".mark-review .mark-reply")
        page.fill(".mark-review .r-text", "단위를 확인해 주세요")
        page.keyboard.press("Escape")
        self.assertFalse(page.is_visible(".mark-review"))
        page.locator("#md .md-badge.rv").click()
        page.click(".mark-review .mark-reply")
        self.assertEqual(page.input_value(".mark-review .r-text"), "단위를 확인해 주세요")

    def test_a_badge_opens_the_card_and_view_comes_back_to_the_line(self):
        """The gutter badge of a pin opens its card; the card's [보기] scrolls the pin's first line to the reading depth and
        flashes its lines."""
        self.save_via_api(fixture_line("인용 첫"), fixture_line("인용 둘째"))
        page = self.open_md(1)
        page.locator("#md .md-badge").click()
        page.wait_for_selector(".pin.cur", timeout=5000)
        # [보기] and the card's number speak of the document, not a PDF
        for sel in (".pin.cur button[data-act=view]", ".pin.cur .n.go"):
            with self.subTest(sel=sel):
                self.assertNotIn("PDF", page.locator(sel).first.get_attribute("data-tip"))
        page.evaluate("document.getElementById('left').scrollTop=0")
        page.locator(".pin.cur button[data-act=view]").first.click()
        page.wait_for_function("document.querySelectorAll('#md .md-flash').length>0", timeout=5000)

    def test_a_drag_over_two_blocks_offers_them_whole_and_saves_lines(self):
        """A drag from the paragraph's second line into the first list item: the ladder is the chosen lines, the two blocks
        whole ('블록 2개', the paragraph's first line to the item's) and the section; that rung saves as lines (scope lines -
        the server has no scope for several blocks)."""
        page = self.open_md()
        item = fixture_line("첫째 항목")
        x0, y0, x1, y1 = page.evaluate(
            "(()=>{const a=document.querySelector(\"#md [data-line='4']\").getClientRects()[0],"
            "b=[...document.querySelector(\"#md li[data-lo='%d']\").getClientRects()].at(-1);"
            "return [a.left+4,a.top+a.height/2,b.right-4,b.top+b.height/2];})()" % item
        )
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y1, steps=8)
        page.mouse.up()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.levels.length===3", timeout=5000)
        levels = page.evaluate("COMPOSE.current.levels.map(l=>[l.level,l.lo,l.hi,l.label])")
        self.assertEqual([lv[0] for lv in levels], ["raw", "blocks", "section"])
        self.assertEqual(levels[0][1:3], [4, item])
        self.assertEqual(levels[1], ["blocks", 3, item, "블록 2개"])
        page.click("#c-levels [data-act=level][data-level=blocks]")
        page.wait_for_function("COMPOSE.current.scope==='blocks'", timeout=5000)
        self.save(page)
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual((rec["lo"], rec["hi"], rec["scope"], rec["kind"]), (3, item, "lines", "lines"))

    def test_a_drag_over_a_pins_badge_quotes_only_the_documents_text(self):
        """A pin's badge layer stands between the blocks (in line order, drawPinMarks): a drag from the paragraph into the pinned
        list item crosses it, and the quote is the document's text without the badge's number."""
        item = fixture_line("첫째 항목")
        self.save_via_api(item, item)
        page = self.open_md(1)
        x0, y0, x1, y1 = page.evaluate(
            "(()=>{const a=document.querySelector(\"#md [data-line='4']\").getClientRects()[0],"
            "b=[...document.querySelector(\"#md li[data-lo='%d']\").getClientRects()].at(-1);"
            "return [a.left+4,a.top+a.height/2,b.right-4,b.top+b.height/2];})()" % item
        )
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y1, steps=8)
        page.mouse.up()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.hi===%d" % item, timeout=5000)
        quote = page.evaluate("COMPOSE.current.quote")
        self.assertIn("첫째 항목", quote)
        self.assertNotRegex(quote, r"\d")

    def test_stacked_badges_each_take_the_press_on_them(self):
        """Two pins on one first line stack their badges 2px apart: each badge's own top, middle and bottom go to it -
        toward the other one its press reaches only half the gap - and a lone badge answers at least --mark-hit tall."""
        self.save_via_api(3, 5)
        self.save_via_api(3, 3)
        for device in ({}, {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}):
            with self.subTest(touch=bool(device)):
                page = self.open_md(2, **device)
                self.assertEqual(page.evaluate("document.querySelectorAll('#md .md-badges').length"), 1)
                got = page.evaluate(
                    "[...document.querySelectorAll('#md .md-badge')].map(b=>{const r=b.getBoundingClientRect(),x=r.left+r.width/2,"
                    "at=y=>{const e=document.elementFromPoint(x,y); return e&&e.closest('.md-badge')===b;};"
                    "return [at(r.top+0.5),at(r.top+r.height/2),at(r.bottom-0.5)];})"
                )
                self.assertEqual(got, [[True, True, True], [True, True, True]])

    def test_the_lost_save_answer_is_found_by_its_request_key(self):
        """A save whose answer never arrives finds the pin on the server by its key, even with no page. The lookup
        never creates a second pin."""
        page = self.open_md()
        self.pick_line(page, 4)
        page.fill("#note", "답을 잃은 저장")
        # The server stores the pin (answer() hands the request to it), and the answer is lost on the way back.
        page.route("**/api/pin", lambda route: (self.answer(route.request), route.abort()), times=1)
        page.click("#btn-save")
        page.wait_for_function("PINS.length===1&&!COMPOSE.current", timeout=8000)
        self.assertEqual(len(records(ps.APP.C.state)), 1)

    def test_the_list_orders_pinned_lines_by_line(self):
        """[위치순] orders a Markdown document's pins by their lines (they have no page)."""
        for lo, hi in ((fixture_line("마지막 문단"),) * 2, (3, 5), (fixture_line("| 가 |"),) * 2):
            self.save_via_api(lo, hi)
        page = self.open_md(3)
        got = page.evaluate("orderPins(PINS,LIST_ORDER.PAGE).map(p=>p.lo)")
        self.assertEqual(got, sorted(got))
        self.assertEqual(len(got), 3)


class EditingAndSuggestions(MarkdownBase):
    """The edit card, a re-place and a suggested edit on a Markdown pin."""

    def test_the_edit_card_ladder_is_the_documents_and_a_replace_picks_new_lines(self):
        """An edit card on a pin of lines 3-5 offers the document's rungs (the paragraph, its section); [위치 다시 잡기] takes
        the next line clicked as the candidate, and applying it moves the pin to that block, still with no page."""
        pid = self.save_via_api(3, 5, scope="block", kind="md:paragraph")
        page = self.open_md(1)
        page.evaluate("openEdit(%d)" % pid)
        page.wait_for_function("EDITOR.current&&EDITOR.current.levels.length>1", timeout=5000)
        self.assertEqual(
            page.evaluate("EDITOR.current.levels.map(l=>[l.level,l.lo,l.hi])"),
            [["raw", 3, 5], ["section", 1, RULE + 2]],
        )
        page.evaluate("startRepick()")
        page.wait_for_function("!!REPICK", timeout=5000)
        self.assertIn("문서에서 고르세요", page.evaluate("document.getElementById('banner').textContent"))
        self.line_el(page, fixture_line("인용 첫")).click()
        page.wait_for_function("REPICK&&REPICK.cand", timeout=5000)
        page.click("[data-act=rp-apply]")
        page.wait_for_function("PINS.find(p=>p.id===%d).lo===%d" % (pid, fixture_line("인용 첫")), timeout=8000)
        rec = next(r for r in records(ps.APP.C.state) if r["id"] == pid)
        self.assertEqual(
            (rec["lo"], rec["hi"], rec["kind"]), (fixture_line("인용 첫"), fixture_line("인용 둘째"), "md:quote")
        )
        self.assertNotIn("page", rec)

    def test_the_highlight_stays_on_the_picked_text_when_the_source_changes(self):
        """The highlight says what the note will be pinned to, and a save follows the picked text. So when lines are
        added above, a picked block, a dragged passage and the candidate of a re-place keep their marks on their own
        text, not on what now has their numbers; and when the picked text itself is edited no other text is marked."""
        marked = """() => ({
          lines: [...document.querySelectorAll('#md .md-sel')].map(e => e.textContent.trim()),
          passage: [...(CSS.highlights.get('limn-md-choice') || [])].map(r => r.toString().replace(/\\s+/g, ' ')),
        })"""
        drag = """() => {
          const first = document.querySelector('#md [data-line="3"]').firstChild;
          const last = document.querySelector('#md [data-line="4"] strong').firstChild;
          getSelection().setBaseAndExtent(first, 0, last, last.length);
          first.parentElement.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
        }"""
        pid = self.save_via_api(3, 5, scope="block", kind="md:paragraph")
        item = fixture_line("첫째 항목")

        def block(page):
            self.pick_line(page, 4)

        def passage(page):
            page.evaluate(drag)
            page.wait_for_function("COMPOSE.current && COMPOSE.current.scope === 'raw'")

        def candidate(page):
            page.evaluate("openEdit(%d)" % pid)
            page.wait_for_function("EDITOR.current&&EDITOR.current.levels.length>1")
            page.evaluate("startRepick()")
            page.wait_for_function("!!REPICK")
            self.line_el(page, item).click()
            page.wait_for_function("REPICK&&REPICK.cand")

        for pick in (block, passage, candidate):
            with self.subTest(pick=pick.__name__):
                self.write(self.MD_TEXT)
                page = self.open_md(1)
                page.set_default_timeout(6000)
                pick(page)
                before = page.evaluate(marked)
                self.assertTrue(before["lines"])
                self.assertEqual(bool(before["passage"]), pick is passage)
                self.write("앞에 더한 문단.\n\n둘째로 더한 문단.\n\n" + self.MD_TEXT)
                self.redraw(page)
                self.assertEqual(page.evaluate(marked), before)
                self.write(self.MD_TEXT.replace("문단 둘째 줄", "고쳐 쓴 줄").replace("첫째 항목", "고친 항목"))
                self.redraw(page)
                self.assertEqual(page.evaluate(marked), {"lines": [], "passage": []})

    def test_a_replace_candidate_is_marked_on_the_document_and_one_line_reads_as_one(self):
        """During [위치 다시 잡기] the candidate's lines are marked on the document as chosen lines (as the PDF surface draws
        its box), the banner names a one-line candidate as L9 - not L9-L9 - and Esc takes the mark away with the re-place."""
        pid = self.save_via_api(3, 5, scope="block", kind="md:paragraph")
        item = fixture_line("첫째 항목")
        page = self.open_md(1)
        page.evaluate("openEdit(%d)" % pid)
        page.wait_for_function("EDITOR.current&&EDITOR.current.levels.length>1", timeout=5000)
        page.evaluate("startRepick()")
        page.wait_for_function("!!REPICK", timeout=5000)
        self.line_el(page, item).click()
        page.wait_for_function("REPICK&&REPICK.cand", timeout=5000)
        banner = page.evaluate("document.getElementById('banner').textContent")
        self.assertIn("L3-L5", banner)
        self.assertIn("새 L%d" % item, banner)
        self.assertNotIn("L%d-L%d" % (item, item), banner)
        marked = page.evaluate("[...document.querySelectorAll('#md .md-sel')].map(e=>+(e.dataset.line||e.dataset.lo))")
        self.assertTrue(marked)
        self.assertEqual(set(marked), {item})
        page.keyboard.press("Escape")
        page.wait_for_function("!REPICK", timeout=5000)
        self.assertEqual(page.evaluate("document.querySelectorAll('#md .md-sel').length"), 0)

    def test_a_suggested_edit_shows_and_saves_the_markdown_source(self):
        """[제안 수정] on lines of the document fills its editor with the lines' Markdown source (not the drawn text), and the
        saved pin carries the suggestion against that base."""
        page = self.open_md()
        self.line_el(page, 4).click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===3", timeout=5000)
        page.click("#c-levels [data-act=level][data-level=raw]")
        page.wait_for_function("COMPOSE.current.scope==='raw'&&COMPOSE.current.lo===4", timeout=5000)
        page.click("#c-sg-tg")
        page.wait_for_function("SUGGEST_DRAFT.on&&SUGGEST_DRAFT.base", timeout=5000)
        self.assertEqual(page.evaluate("SUGGEST_DRAFT.base"), "문단 둘째 줄에 **굵은 글**과 `코드`가 있다.")
        page.fill("#c-sg-text", "문단 둘째 줄에 **굵은 글**과 `코드`가 함께 있다.")
        self.save(page, "제안")
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual(rec["suggest"]["base"], "문단 둘째 줄에 **굵은 글**과 `코드`가 있다.")
        self.assertNotIn("page", rec)


class Redrawing(MarkdownBase):
    """The source changing on disk, and the IME rule on a redraw."""

    def test_an_edited_source_is_drawn_again_at_the_reading_line(self):
        """A change to notes.md reaches the screen within a light poll: the new text is drawn, the reading spot kept."""
        page = self.open_md()
        page.evaluate("document.querySelector('#md pre').scrollIntoView({block:'start'})")
        before = page.evaluate("readingLine()")
        self.write(FIXTURE.replace("문단 셋째 줄.", "문단 셋째 줄을 고쳤다."))
        page.evaluate("pollLightOnce()")
        page.wait_for_function(
            "document.querySelector('#md').textContent.includes('문단 셋째 줄을 고쳤다.')", timeout=8000
        )
        self.assertLessEqual(abs(page.evaluate("readingLine()") - before), 1)

    def test_a_failed_read_leaves_the_reading_place_for_the_next_drawing(self):
        """The source changes, one read of it fails and the notice stands in for the document, then a read answers: the
        document comes back at the place it was read at, not at its start. The same when the changes view is opened and
        closed over the notice."""
        page = self.open_md(viewport={"width": 1440, "height": 500})
        place = "(e=>e.getBoundingClientRect().top-$('#left').getBoundingClientRect().top)(document.querySelector('#md pre'))"
        page.evaluate("$('#left').scrollTop+=%s" % place)
        settle(page)
        self.assertAlmostEqual(page.evaluate(place), 0, delta=1)
        failing = []

        def source(route):
            if failing:
                route.abort()
            else:
                route.fallback()

        page.route("**/api/source*", source)
        for view in (False, True):
            with self.subTest(changes_view=view):
                failing.append(True)
                self.write(FIXTURE + "\n%s 끝\n" % view)
                page.evaluate("pollLightOnce()")
                until(page, "!!document.querySelector('#md.md-note')")
                if view:
                    page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
                    settle(page)
                    page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
                    settle(page)
                failing.clear()
                page.evaluate("pollLightOnce()")
                until(page, DRAWN + "&&document.querySelector('#md').textContent.includes('%s 끝')" % view)
                settle(page)
                self.assertAlmostEqual(page.evaluate(place), 0, delta=1)

    def test_a_read_that_failed_is_asked_again_on_the_next_poll(self):
        """An edit whose source read fails once (the request aborted) leaves the notice; once reads answer again, the next
        light polls read and draw the new text - a read that failed does not count as the source read at that time."""
        page = self.open_md()
        self.write(FIXTURE.replace("문단 셋째 줄.", "문단 셋째 줄을 고쳤다."))
        failed = []

        def source(route):
            if urlparse(route.request.url).path == "/api/source" and not failed:
                failed.append(route.request.url)
                return route.abort()
            return self.route(route)

        page.route("**/*", source)
        page.evaluate("pollLightOnce()")
        page.wait_for_function("!!document.querySelector('#md.md-note')", timeout=8000)
        self.assertEqual(page.evaluate("document.querySelector('#md').textContent"), "원문을 읽지 못했습니다")
        self.assertEqual(len(failed), 1)
        for _ in range(2):
            page.evaluate("pollLightOnce()")
        page.wait_for_function(
            "document.querySelector('#md').textContent.includes('문단 셋째 줄을 고쳤다.')", timeout=8000
        )

    def test_a_read_that_failed_on_a_return_to_the_document_is_asked_again(self):
        """Back on the Markdown document after the LaTeX one, its unchanged source's read fails once: the notice is shown,
        and the next light polls read and draw it again - the earlier visit's read does not stand for the failed one."""
        page = self.open_md()
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&!document.querySelector('#md')", timeout=10000)
        down = [True]  # every source read fails until reads answer again; the switch back may ask more than once
        failed = []

        def source(route):
            if urlparse(route.request.url).path == "/api/source" and down[0]:
                failed.append(route.request.url)
                return route.abort()
            return self.route(route)

        page.route("**/*", source)
        page.evaluate("switchDoc('nt')")
        page.wait_for_function("!!document.querySelector('#md.md-note')", timeout=10000)
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#md').textContent"), "원문을 읽지 못했습니다")
        self.assertGreaterEqual(len(failed), 1)
        down[0] = False
        for _ in range(3):
            page.evaluate("pollLightOnce()")
        # DRAWN alone holds for the notice too (it is #md.md-note): wait for the document itself.
        page.wait_for_function(
            DRAWN + "&&!document.querySelector('#md.md-note')&&!!document.querySelector('#md pre')", timeout=8000
        )

    def test_a_redraw_waits_while_a_field_in_the_document_is_composing(self):
        """A redraw would replace every node of #doc: while a field in it composes (here a field put there, as any field
        the surface may hold), the old document stays; when the composition ends the redraw runs."""
        page = self.open_md()
        page.evaluate(
            "(()=>{const i=document.createElement('input'); i.id='md-probe'; document.querySelector('#md').appendChild(i);})()"
        )
        page.focus("#md-probe")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.imeSetComposition", {"text": "가", "selectionStart": 1, "selectionEnd": 1})
        page.evaluate("buildMarkdownDoc()")
        settle(page)
        self.assertTrue(page.evaluate("MARKDOWN_DRAW_WAITING&&!!document.getElementById('md-probe')"))
        cdp.send("Input.insertText", {"text": "가"})
        page.wait_for_function("!MARKDOWN_DRAW_WAITING&&!document.getElementById('md-probe')&&" + SHOWN, timeout=8000)

    def test_a_note_composing_in_the_composer_keeps_its_text_across_a_redraw(self):
        """The composer is outside the document: a redraw while its note composes leaves the note's text, focus and
        composition alone."""
        page = self.open_md()
        self.pick_line(page, 4)
        page.focus("#note")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.imeSetComposition", {"text": "고", "selectionStart": 1, "selectionEnd": 1})
        page.evaluate("buildMarkdownDoc()")
        page.wait_for_function("!MARKDOWN_DRAW_WAITING&&" + SHOWN, timeout=8000)
        cdp.send("Input.insertText", {"text": "고"})
        self.assertEqual(
            page.evaluate("[document.activeElement.id,document.getElementById('note').value]"), ["note", "고"]
        )


# The spec's limit fixtures (§결정 5): name -> (source, what the screen must be: 'drawn', 'lines' (the line view), a
# notice's limit, or None for either drawn or the line view - a fixture whose parse time is near the limit on a slow machine).
REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:\s")  # a link reference definition's line


def nested_list(depth: int) -> str:
    return "".join("  " * i + "- 항목 %d\n" % i for i in range(depth)) + "\n뒤 문단\n"


LIMIT_CASES = {
    "long line": ("a" * 400_000 + "\n", "drawn"),
    "emphasis openers": ("*a" * 100_000 + "\n", None),
    "underscore runs": ("_a_ " * 60_000 + "\n", None),
    "brackets": ("[" * 300_000 + "\n", None),
    "backticks": ("`a" * 100_000 + "\n", None),
    "html openers": ("<a" * 100_000 + "\n", None),
    "entities": ("&amp;" * 60_000 + "\n", None),
    "nested list under the limit": (nested_list(8), "drawn"),
    "nested list over the limit": (nested_list(12), "nesting"),
    "nested quote under the limit": (">" * 17 + " q\n\n뒤\n", "drawn"),
    "nested quote over the limit": (">" * 25 + " q\n\n뒤\n", "nesting"),
    "narrow table": ("| a |\n| - |\n" + "| x |\n" * 6_100, "blocks"),
    "wide table": ("|" + " c |" * 500 + "\n|" + " - |" * 500 + "\n" + ("|" + " x |" * 500 + "\n") * 20, "blocks"),
    "reference definitions": (
        "".join("[r%d]: https://example.org/%d\n" % (i, i) for i in range(20_000)) + "\n끝\n",
        "drawn",
    ),
    "too many inline tokens": ("*a* " * 45_000 + "\n", "inlines"),
    "too many elements": ("![a](b)" * 61_000 + "\n", "elements"),
    # Front matter and display math (ADR-0032): every line of theirs is an element, counted with the rest. Near the line
    # view's limit they are drawn; with the emphasis after them the document is over the element limit and is shown as lines.
    # The display math here is far past MARKDOWN_LIMITS.tex, so it is its characters, a line each (ADR-0039) - handed to KaTeX whole
    # it held the page for seconds; the longest formula that is drawn is the last fixture.
    "front matter near the line limit": ("---\n" + "k: v\n" * 45_000 + "---\n", "drawn"),
    "display math near the line limit": ("$$\n" + "x\n" * 45_000 + "$$\n", "drawn"),
    "front matter over the element limit": (
        "---\n" + "k: v\n" * 40_000 + "---\n\n" + "*a* " * 22_000 + "\n",
        "elements",
    ),
    "display math over the element limit": ("$$\n" + "x\n" * 40_000 + "$$\n\n" + "*a* " * 22_000 + "\n", "elements"),
    "inline math openers without a close": ("\\(" * 100_000 + "\n", None),
    "display math openers without a close": ("\\[\n" * 8_000, None),
    "display math at the TeX limit": ("$$" + "x" * 10_000 + "$$\n", "drawn"),
}
SYSTEM_FONT = {"html openers"}  # the cases whose layout in the bundled font outlasts the viewer's work many times over


# Wraps the parse worker so that a test can keep a new source from being drawn while window.__hold is set.
HOLD_PARSE = """(()=>{const post=Worker.prototype.postMessage;
  Worker.prototype.postMessage=function(...a){if(window.__hold){window.__held=()=>post.apply(this,a);return;} post.apply(this,a);};})();"""


class SourceChangedSincePick(MarkdownBase):
    """The source edited around a pick: the pin goes on the text that was picked, whichever version was on screen."""

    ABOVE = "새 줄 하나.\n\n"

    def setUp(self):
        """MarkdownBase's document, whose lines 3-5 are the paragraph picked here."""
        super().setUp()
        self.paragraph = FIXTURE.split("\n")[2:5]

    def drawn_now(self, page):
        """Poll once and wait until the source as it is on disk is on screen."""
        page.evaluate("pollLightOnce()")
        page.wait_for_function(
            "document.querySelector('#md').textContent.includes('새 줄 하나.')&&" + DRAWN, timeout=8000
        )
        settle(page)

    def saved_text(self):
        """The one pin the server has: its first and last line, and what stands there in the file now."""
        (rec,) = records(ps.APP.C.state)
        return rec["lo"], rec["hi"], self.md.read_text(encoding="utf-8").split("\n")[rec["lo"] - 1 : rec["hi"]]

    def test_a_pick_saved_after_the_document_was_drawn_again_is_on_the_picked_text(self):
        """Two lines came in above and the new source was drawn while the note was typed."""
        page = self.open_md()
        self.pick_line(page, 4)
        self.write(self.ABOVE + FIXTURE)
        self.drawn_now(page)
        self.save(page)
        self.assertEqual(self.saved_text(), (5, 7, self.paragraph))

    def test_a_pick_made_while_a_newer_source_is_being_drawn_is_of_the_text_on_screen(self):
        """The newer source is read but not drawn yet, so the click is on the old drawing: the panel shows none of the
        newer source's lines at the old numbers, and the pin goes on the text that was clicked."""
        page = self.open_md(init=HOLD_PARSE)
        self.write(self.ABOVE + FIXTURE)
        page.evaluate("window.__hold=true; void pollLightOnce()")
        page.wait_for_function("!!window.__held", timeout=8000)
        got = self.pick_line(page, 4)
        shown = page.inner_text("#c-range")
        page.evaluate("window.__hold=false; window.__held()")
        self.assertEqual((got["lo"], got["hi"]), (3, 5))
        self.assertNotIn("새 줄 하나.", shown)
        self.assertNotIn(FIXTURE.split("\n")[0], shown)
        self.drawn_now(page)
        self.save(page)
        self.assertEqual(self.saved_text(), (5, 7, self.paragraph))

    def test_the_message_asking_for_another_pick_goes_with_that_pick(self):
        """The picked paragraph was taken out: nothing is saved and the panel asks to pick again. A click on another
        paragraph is that pick: the message goes and the note stays."""
        page = self.open_md()
        self.pick_line(page, 4)
        self.write(self.ABOVE + "\n".join(FIXTURE.split("\n")[5:]))
        page.fill("#note", "다시 볼 것")
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving&&!!document.querySelector('.nt-banner')", timeout=8000)
        self.assertIn("자리를 다시 골라 주세요", page.inner_text(".nt-banner"))
        self.drawn_now(page)
        self.line_el(page, 1).click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===1", timeout=5000)
        self.assertEqual(page.locator(".nt-banner").count(), 0)
        self.assertEqual(page.input_value("#note"), "다시 볼 것")

    def test_a_save_while_cut_off_keeps_no_lines_of_a_source_that_was_replaced(self):
        """The record kept for later holds its lines' own text, read from the source this tab holds. That source is a newer
        one than the pick's, so nothing is queued: the panel asks for another pick, the note stays, and the pick made on
        the new drawing is kept."""
        page = self.open_md()
        self.pick_line(page, 4)
        self.write(self.ABOVE + FIXTURE)
        self.drawn_now(page)
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()", timeout=10000)
        page.fill("#note", "끊긴 동안")
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving&&!!document.querySelector('.nt-banner')", timeout=12000)
        self.assertIn("자리를 다시 골라 주세요", page.inner_text(".nt-banner"))
        self.assertEqual(page.evaluate("OFF.n"), 0)
        self.assertEqual(page.input_value("#note"), "끊긴 동안")
        self.line_el(page, 6).click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===5", timeout=5000)
        self.assertEqual(page.locator(".nt-banner").count(), 0)  # picked again, as it asked
        page.click("#btn-save")
        page.wait_for_function("OFF.n===1", timeout=12000)
        self.assertEqual(
            page.evaluate("async()=>(await offAll()).map(r=>[r.note,r.lines.text])"),
            [["끊긴 동안", "\n".join(self.paragraph)]],
        )

    def test_a_line_pin_kept_while_cut_off_offers_its_undo_by_its_lines(self):
        """A kept line pin has no mark on the document yet. Its [되돌리기] stands right under the lines it was made on,
        inside the document's area, not only in the status line's list; a press takes the pin back out of the queue."""
        page = self.open_md()
        self.pick_line(page, 4)
        lines = page.locator("#md .md-sel").last.bounding_box()
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()", timeout=10000)
        page.fill("#note", "끊긴 동안")
        page.click("#btn-save")
        undo = page.locator("#sel-mode>.nt-chip [data-act=notice-act]")
        undo.wait_for(state="visible", timeout=12000)
        top = undo.bounding_box()["y"]
        self.assertTrue(0 <= top - (lines["y"] + lines["height"]) <= 40, (top, lines))
        undo.click()
        page.wait_for_function("OFF.n===0", timeout=8000)
        self.assertEqual(page.evaluate("[...NOTICES.values()].filter(notice=>notice.undo).length"), 0)

    FAILED_READS = "[...NOTICES.values()].filter(notice=>notice.title.startsWith('원문 읽기 실패')).length"

    def test_lines_the_server_did_not_answer_for_are_read_once_it_answers_again(self):
        """A line picked while the server is gone shows '…' for the source lines nobody gave it, and says that the read
        failed. The first poll the server answers reads them: the lines come and the message goes, with no press."""
        page = self.open_md()
        page.route("**/api/**", lambda route: route.abort())
        self.pick_line(page, 4)
        page.wait_for_function(self.FAILED_READS + "===1", timeout=5000)
        self.assertIn("…", page.locator("#c-xp").inner_text())
        page.unroute("**/api/**")
        page.evaluate("()=>{pollLight()}")
        page.wait_for_function(self.FAILED_READS + "===0", timeout=8000)
        self.assertNotIn("…", page.locator("#c-xp").inner_text())


class Limits(MarkdownBase):
    """Each limit fixture gives a drawn document or the plain source-line view, in time, under the element limit, with every
    source line on screen or the notice saying why not."""

    MD_TEXT = "# 처음\n"

    def check(self, page, want, n_lines):
        """The screen after a draw: the elements under the limit, and every source line in a data-line or data-lo..hi, or
        the line view's head line naming its limit."""
        got = page.evaluate(
            "({limit:MARKDOWN_VIEW.limit,els:document.querySelectorAll('#md *').length,"
            "lines:[...document.querySelectorAll('#md [data-line]')].map(e=>+e.dataset.line),"
            "ranges:[...document.querySelectorAll('#md [data-lo]')].map(e=>[+e.dataset.lo,+e.dataset.hi]),"
            "head:(document.querySelector('#md .md-limit')||{}).textContent||''})"
        )
        self.assertLessEqual(got["els"], 60_000 + 10)
        covered = set(got["lines"])
        for lo, hi in got["ranges"]:
            covered |= set(range(lo, hi + 1))
        lines = server_lines(self.md)
        # A link reference definition is no block: markdown-it keeps it for the links and draws nothing, as GitHub does.
        missing = [n for n, ln in enumerate(lines, 1) if ln.strip() and not REFERENCE.match(ln) and n not in covered]
        self.assertEqual(missing, [])
        if want == "drawn":
            self.assertIsNone(got["limit"])
        elif want is None:
            self.assertIn(got["limit"], (None, "time", "blocks", "inlines", "elements", "nesting"))
        else:
            self.assertEqual(got["limit"], want)
            self.assertIn("원문 줄로 보입니다", got["head"])
        return got

    def test_every_limit_fixture_is_drawn_or_shown_as_lines_in_time(self):
        """The time is the viewer's own: reading, parsing, building. The joined '<a' are set in a system font (SYSTEM_FONT),
        since the browser takes the square of their number to lay them out in the bundled one, which says nothing about
        the limits (viewer.md §한도와 원문 줄 보기). The font changes on the first, small document: on a fixture the browser
        would lay all of it out again, in the time of the next one."""
        page = self.open_md()
        fonts = ""
        for name, (text, want) in LIMIT_CASES.items():
            with self.subTest(name=name):
                font = "sans-serif" if name in SYSTEM_FONT else ""
                if font != fonts:
                    self.write(self.MD_TEXT)
                    self.redraw(page)
                    page.evaluate("f=>document.documentElement.style.setProperty('--font-sans', f)", font)
                    fonts = font
                self.write(text)
                t0 = time.monotonic()
                self.redraw(page)
                took = time.monotonic() - t0
                self.check(page, want, len(server_lines(self.md)))
                self.assertLess(took, 15, name)

    def test_one_long_inline_run_or_code_block_yields_inside_and_a_newer_draw_stops_it(self):
        """'*x* ' 30,000 times is one inline token of 119,999 children (30,002 elements) and a fenced block of 30,000
        lines one token: the build yields inside each, never more than two chunks' elements apart, and a draw started at a
        yield inside one stops the older draw - only the newer one is shown."""
        page = self.open_md()
        page.evaluate(
            "(()=>{const y=yieldToBrowser,s=showDocumentNode; window.yieldToBrowser=()=>{const w=window.__md; w.y.push(MARKDOWN_VIEW.els);"
            "if(w.race&&w.y.length===w.race){w.race=0; buildMarkdownDoc();} return y();};"
            "window.showDocumentNode=n=>{window.__md.shown.push(n.dataset.limit||'drawn'); return s(n);};})()"
        )
        chunk = page.evaluate("MARKDOWN_LIMITS.chunk")
        cases = {"inline": "*x* " * 30_000 + "\n", "code": "```\n" + "x\n" * 30_000 + "```\n"}
        for name, text in cases.items():
            with self.subTest(name=name):
                self.write(text)
                page.evaluate("window.__md={y:[],shown:[],race:0}; buildMarkdownDoc()")
                page.wait_for_function("window.__md.shown.length>0&&" + SHOWN, timeout=20000)
                y = page.evaluate("window.__md.y")
                self.assertEqual(page.evaluate("window.__md.shown"), ["drawn"])
                self.assertGreater(len(y), 10)
                gaps = [b - a for a, b in zip([0, *y[:-1]], y, strict=True)]
                self.assertLessEqual(max(gaps), 2 * chunk, gaps[:5])
                page.evaluate("window.__md={y:[],shown:[],race:5}; buildMarkdownDoc()")
                page.wait_for_function("window.__md.shown.length>0&&" + SHOWN, timeout=20000)
                settle(page)
                self.assertEqual(page.evaluate("[window.__md.race,window.__md.shown]"), [0, ["drawn"]])

    def test_a_parse_past_the_time_limit_is_stopped_and_the_lines_are_shown(self):
        """A parse that never answers (the module made to hang) is stopped at MARKDOWN_LIMITS.ms: the line view says so, and the
        next draw starts a fresh worker."""
        # The stand-in has what the worker's mdParser calls (the rulers, for its own rules) and a parse that hangs.
        hang = (
            b"const ruler={before(){},at(){},enableOnly(){},getRules(){return [()=>false];}};"
            b"export default function(){return {block:{ruler},inline:{ruler},parse(){for(;;){}}}};"
        )
        self.write("# 제목\n\n본문 한 줄\n")
        page = self.open(0)

        def module(route):
            if "/vendor/markdown-it/" in route.request.url and self.hang:
                return route.fulfill(status=200, headers={"content-type": "text/javascript"}, body=hang)
            return self.route(route)

        self.hang = True
        page.route("**/vendor/markdown-it/**", module)
        page.evaluate(
            "stopMarkdownParse(null); MARKDOWN_WORKER&&MARKDOWN_WORKER.terminate(); MARKDOWN_WORKER=null; buildMarkdownDoc()"
        )
        page.wait_for_function("MARKDOWN_VIEW.limit==='time'&&" + DRAWN, timeout=15000)
        self.assertIn("2초", page.evaluate("document.querySelector('#md .md-limit').textContent"))
        self.assertEqual(
            page.evaluate("[...document.querySelectorAll('#md [data-line]')].map(e=>e.textContent)"),
            ["# 제목\n", "\n", "본문 한 줄\n"],
        )
        self.hang = False

    def test_a_parser_that_is_slow_to_arrive_still_draws_the_document(self):
        """The parser's module comes later than MARKDOWN_LIMITS.ms, over a slow connection: the document waits for it and is
        drawn. The limit is on the parse; the time its code takes to arrive says nothing about the document."""
        page = self.open(0)
        held = []
        page.route("**/vendor/markdown-it/**", lambda route: held.append(route))
        page.evaluate(
            "stopMarkdownParse(null); MARKDOWN_WORKER&&MARKDOWN_WORKER.terminate(); MARKDOWN_WORKER=null; setShownDocument(''); buildMarkdownDoc(); 0"
        )
        self.wait_held(page, held)
        page.wait_for_timeout(page.evaluate("MARKDOWN_LIMITS.ms") + 300)
        self.assertEqual(len(held), 1)
        held[0].fallback()
        page.wait_for_function(DRAWN, timeout=15000)
        self.assertIsNone(page.evaluate("MARKDOWN_VIEW.limit"))
        self.assertEqual(page.evaluate("document.querySelector('#md h1').textContent"), "처음")

    def test_a_parser_that_does_not_load_shows_the_lines(self):
        """The module failing to load (404) leaves the line view with its own head line."""
        page = self.open(0)
        page.route("**/vendor/markdown-it/**", lambda r: r.fulfill(status=404, body=b"no"))
        page.evaluate(
            "stopMarkdownParse(null); MARKDOWN_WORKER&&MARKDOWN_WORKER.terminate(); MARKDOWN_WORKER=null; buildMarkdownDoc()"
        )
        page.wait_for_function("MARKDOWN_VIEW.limit==='load'&&" + DRAWN, timeout=15000)
        self.assertIn("파서를 불러오지 못해", page.evaluate("document.querySelector('#md .md-limit').textContent"))

    def test_a_document_shown_as_lines_is_drawn_once_the_parser_loads(self):
        """The parser's module failed to load and the document stands as its lines. While it still fails, a light poll leaves
        those lines as they are; once it loads, the next one draws the document, its source unchanged."""
        page = self.open(0)
        page.route("**/vendor/markdown-it/**", lambda route: route.fulfill(status=404, body=b"no"))
        page.evaluate(
            "stopMarkdownParse(null); MARKDOWN_WORKER&&MARKDOWN_WORKER.terminate(); MARKDOWN_WORKER=null; buildMarkdownDoc()"
        )
        page.wait_for_function("MARKDOWN_VIEW.limit==='load'&&" + DRAWN, timeout=15000)
        page.evaluate("window.__lines=document.querySelector('#md')")
        with page.expect_request("**/vendor/markdown-it/**", timeout=15000):
            page.evaluate("pollLightOnce()")
        page.wait_for_function("!MARKDOWN_JOB", timeout=15000)
        settle(page)
        self.assertTrue(page.evaluate("document.querySelector('#md')===window.__lines"))
        page.unroute("**/vendor/markdown-it/**")
        page.evaluate("pollLightOnce()")
        page.wait_for_function("MARKDOWN_VIEW.limit===null&&" + DRAWN, timeout=15000)
        self.assertEqual(page.evaluate("document.querySelector('#md h1').textContent"), "처음")

    def test_the_byte_limit_is_a_notice_with_the_size(self):
        """A source of 1 MiB is drawn (or shown as lines); 1 MiB + 1 byte is the server's 413, said in the document's place
        with its size and the limit; the pins list stays."""
        page = self.open_md()
        self.write(b"a" * (1024 * 1024 - 1) + b"\n")
        page.evaluate("buildMarkdownDoc()")
        page.wait_for_function(SHOWN + "&&document.querySelector('#md').textContent.length>=1024*1024-1", timeout=20000)
        self.assertNotEqual(page.evaluate("MARKDOWN_VIEW.limit"), "bytes")
        self.write(b"a" * (1024 * 1024) + b"\n")
        page.evaluate("buildMarkdownDoc()")
        page.wait_for_function("MARKDOWN_VIEW.limit==='bytes'&&" + DRAWN, timeout=20000)
        self.assertEqual(
            page.evaluate("document.querySelector('#md').textContent"), "이 문서는 1 MiB라 그리지 않습니다(한도 1 MiB)"
        )

    def test_more_lines_than_the_line_view_takes_is_a_notice_of_its_own(self):
        """A source of 60,001 short lines in one paragraph passes the element limit and has more lines than the line view
        draws: the notice names the count and the limit."""
        page = self.open_md()
        self.write("가\n" * 60_001)
        page.evaluate("buildMarkdownDoc()")
        page.wait_for_function("MARKDOWN_VIEW.limit==='lines'&&" + DRAWN, timeout=20000)
        self.assertEqual(
            page.evaluate("document.querySelector('#md').textContent"),
            "이 문서는 원문이 60,001줄이라 그리지 않습니다(한도 50,000줄)",
        )


class KeptDraft(MarkdownBase):
    """A draft kept from the drawn document (a paragraph picked, a note typed), the page reloaded while the parser cannot
    load: the line view, the kept draft and a new pick."""

    def keep_draft(self, page):
        self.pick_line(page, 4)  # the paragraph, lines 3-5, with three rungs
        page.fill("#note", "남긴 메모")
        page.evaluate("syncDraft()")

    def reload_without_parser(self, page, hold_pins=False):
        """Reload with the parse worker's module failing; with hold_pins the boot's first pin list is held (returned)
        until the test answers it, so the line view is up before the boot brings the draft back."""
        held = []

        def route(r):
            path = urlparse(r.request.url).path
            if path == "/md-parse.mjs":
                return r.abort()
            if hold_pins and path == "/api/pins" and r.request.method == "GET" and not held:
                held.append(r)
                return None
            return self.route(r)

        page.route("**/*", route)
        page.reload()
        page.wait_for_selector("#md[data-limit=load]", timeout=20000)
        return held

    def test_a_kept_draft_on_the_line_view_keeps_its_lines_as_lines(self):
        """The kept paragraph comes back on the line view as its lines with the one rung the view has; a click on line 4
        there then picks line 4, and the save stores that line (not the kept paragraph)."""
        page = self.open_md()
        self.keep_draft(page)
        self.reload_without_parser(page)
        page.wait_for_function("DRAFT.ready&&!!COMPOSE.current", timeout=8000)
        settle(page)
        self.assertEqual(
            page.evaluate(
                "[COMPOSE.current.lo,COMPOSE.current.hi,COMPOSE.current.scope,COMPOSE.current.levels.map(l=>l.level)]"
            ),
            [3, 5, "raw", ["raw"]],
        )
        self.assertEqual(page.evaluate("document.getElementById('note').value"), "남긴 메모")
        self.line_el(page, 4).click()
        page.wait_for_function("COMPOSE.current.lo===4&&COMPOSE.current.hi===4", timeout=5000)
        self.save(page, "줄 하나")
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual((rec["lo"], rec["hi"], rec["scope"]), (4, 4, "raw"))

    def test_a_pick_made_before_the_kept_draft_comes_back_wins(self):
        """A click on line 4 while the boot still waits for the pins: when they come, the kept paragraph does not replace
        that pick - only its note comes into it - and the save stores line 4."""
        page = self.open_md()
        self.keep_draft(page)
        held = self.reload_without_parser(page, hold_pins=True)
        self.assertEqual(len(held), 1)
        self.line_el(page, 4).click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===4", timeout=5000)
        held[0].fulfill(**self.answer(held[0].request))
        page.wait_for_function("DRAFT.ready", timeout=8000)
        settle(page)
        self.assertEqual(
            page.evaluate(
                "[COMPOSE.current.lo,COMPOSE.current.hi,COMPOSE.current.scope,document.getElementById('note').value]"
            ),
            [4, 4, "raw", "남긴 메모"],
        )
        page.click("#btn-save")
        page.wait_for_function("PINS.length>0", timeout=8000)
        rec = records(ps.APP.C.state)[-1]
        self.assertEqual((rec["lo"], rec["hi"], rec["scope"], rec["note"]), (4, 4, "raw", "남긴 메모"))


class SaveUndoPlace(MarkdownBase):
    """A save's [되돌리기] stands at the new pin's number badge, on a desktop and on a phone, as it stands at a mark on a
    PDF page - not in the status line, which a phone folds to an icon."""

    SCREENS = {
        "desktop": {"viewport": {"width": 1440, "height": 900}},
        "phone": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
    }
    # The chip's and its badge's boxes, whether the chip's button takes a press at its middle, and the description box.
    PLACE = """() => {
      const chip = document.querySelector('#md .md-badges>.nt-chip');
      if (!chip) return null;
      const box = (e) => { const r = e.getBoundingClientRect(); return {x: r.x, y: r.y, r: r.right, b: r.bottom}; };
      const badges = chip.parentElement.querySelectorAll('.md-badge'), undo = chip.querySelector('[data-act=notice-act]'),
        at = undo.getBoundingClientRect(), tip = document.getElementById('tip'), left = document.getElementById('left');
      return {chip: box(chip), badge: box(badges[badges.length - 1]), pane: box(left), under: chip.classList.contains('nt-under'),
        pressed: undo.contains(document.elementFromPoint(at.x + at.width / 2, at.y + at.height / 2)),
        tip: tip.hidden ? null : box(tip)};
    }"""

    def save_line(self, page, screen, line, by_key=False):
        """Pick line, type a note in the box beside it and save, by its button or by the keyboard."""
        at = self.line_el(page, line)
        at.scroll_into_view_if_needed()
        at.tap() if screen == "phone" else at.click()
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking", timeout=5000)
        field = page.locator("textarea:visible").first
        field.fill("되돌릴 메모")
        if by_key:
            field.press("Control+Enter")
        else:
            page.click("#sel-pop [data-act=pop-save]" if screen == "phone" else "#btn-save", timeout=5000)
        page.wait_for_selector("#md .md-badge", state="attached", timeout=8000)
        settle(page)

    def test_the_undo_stands_at_the_badge_and_takes_the_pin_back(self):
        """After a save the chip is over the badge, whole in the document area and pressable; a redraw of the marks
        keeps it there; its press takes the pin back and reopens the note."""
        for screen, device in self.SCREENS.items():
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                page = self.open_md(**device)
                self.save_line(page, screen, fixture_line("둘째 항목"))
                for _ in range(2):
                    place = page.evaluate(self.PLACE)
                    self.assertIsNotNone(place)
                    self.assertTrue(place["pressed"])
                    self.assertLess(0, place["badge"]["y"] - place["chip"]["b"])
                    self.assertLess(place["badge"]["y"] - place["chip"]["b"], 12)
                    self.assertGreaterEqual(place["chip"]["x"], place["pane"]["x"])
                    self.assertLessEqual(place["chip"]["r"], place["pane"]["r"])
                    page.evaluate("drawPinMarks()")
                page.locator("#md .nt-chip [data-act=notice-act]").click()
                page.wait_for_function("COMPOSE.current&&!PINS.length", timeout=8000)
                self.assertEqual(page.locator("textarea:visible").first.input_value(), "되돌릴 메모")

    def test_on_the_first_line_the_undo_stands_under_the_badge(self):
        """No room over the first line's badge: the chip stands under it, not cut at the document's top edge."""
        for screen, device in self.SCREENS.items():
            with self.subTest(screen=screen):
                self.tearDown()
                self.setUp()
                self.write("첫 문단이다.\n\n둘째 문단이다.\n")
                page = self.open_md(**device)
                self.save_line(page, screen, 1)
                place = page.evaluate(self.PLACE)
                self.assertTrue(place["pressed"])
                self.assertGreaterEqual(place["chip"]["y"], place["pane"]["y"])

    def test_a_save_by_the_keyboard_leaves_the_undo_uncovered(self):
        """The focus goes to the badge and its description shows: under the badge, clear of the chip over it."""
        page = self.open_md(**self.SCREENS["desktop"])
        self.save_line(page, "desktop", fixture_line("둘째 항목"), by_key=True)
        page.wait_for_function("!document.getElementById('tip').hidden", timeout=5000)
        place = page.evaluate(self.PLACE)
        self.assertTrue(place["pressed"])
        self.assertGreaterEqual(place["tip"]["y"], place["badge"]["b"])

    def test_the_focus_stays_on_the_undo_when_the_marks_are_drawn_again(self):
        """Another person's pin or a poll draws the badges anew under the chip: [되돌리기] keeps the keyboard's focus."""
        page = self.open_md(**self.SCREENS["desktop"])
        self.save_line(page, "desktop", fixture_line("둘째 항목"), by_key=True)
        page.locator("#md .nt-chip [data-act=notice-act]").focus()
        page.evaluate("loadPins()")
        settle(page)
        self.assertTrue(page.evaluate("!!document.activeElement.closest('#md .nt-chip [data-act=notice-act]')"))

    def test_the_focus_stays_on_the_undo_when_the_source_changes(self):
        """The file is changed while the undo is up and the document is drawn anew: Enter still takes the pin back."""
        page = self.open_md(**self.SCREENS["desktop"])
        self.save_line(page, "desktop", fixture_line("둘째 항목"), by_key=True)
        page.locator("#md .nt-chip [data-act=notice-act]").focus()
        page.evaluate("document.getElementById('md').dataset.old='1'")
        self.write(self.md.read_text(encoding="utf-8") + "\n덧붙인 문단이다.\n")
        page.evaluate("pollLight()")
        page.wait_for_function("!document.querySelector('#md').dataset.old", timeout=9000)
        settle(page)
        self.assertTrue(page.evaluate("!!document.activeElement.closest('#md .nt-chip [data-act=notice-act]')"))
        page.keyboard.press("Enter")
        page.wait_for_function("!PINS.length", timeout=8000)

    def test_the_undo_waits_in_the_status_line_until_the_document_is_drawn(self):
        """The badges are gone with the document that is left, and the next one's source is still being read: the undo is
        in the status line."""
        page = self.open_md(**self.SCREENS["desktop"])
        self.save_line(page, "desktop", fixture_line("둘째 항목"))
        page.evaluate("document.querySelector('#md').remove();marks()")
        self.assertEqual(page.evaluate("LINE.filter(n=>n.act&&n.act.label==='되돌리기').length"), 1)

    def test_a_chip_on_the_badges_leaves_the_last_ones_touch_area_whole(self):
        """The chip stands after the badges in their layer: the last badge still answers its whole reach below itself."""
        page = self.open_md(**self.SCREENS["phone"])
        self.save_line(page, "phone", fixture_line("둘째 항목"))
        reach = "getComputedStyle([...document.querySelectorAll('#md .md-badges:has(>.nt-chip) .md-badge')].pop(),'::after').bottom"
        self.assertEqual(page.evaluate(reach), "-9px")

    def test_the_undo_stays_pressable_with_the_marks_off(self):
        """H takes the badges off; the chip on one keeps its place and its button."""
        page = self.open_md(**self.SCREENS["desktop"])
        self.save_line(page, "desktop", fixture_line("둘째 항목"))
        page.evaluate("document.activeElement.blur()")
        press_marks_key(page)
        page.wait_for_function("document.body.classList.contains('marks-off')", timeout=5000)
        settle(page)
        self.assertFalse(page.locator("#md .md-badge").is_visible())
        self.assertTrue(page.evaluate(self.PLACE)["pressed"])


class ManyPins(MarkdownBase):
    """A document with a pin on each of its sixty paragraphs."""

    N = 60

    def test_drawing_their_marks_lays_the_document_out_once_not_for_each_pin(self):
        """The marks are drawn again whenever a pin changes, and each layout walks the whole document. Every badge still
        stands at its own line."""
        self.write("".join("Paragraph %d of the note.\n\n" % n for n in range(1, self.N + 1)))
        for n in range(self.N):
            line = 2 * n + 1
            add_pin({"file": str(self.md), "lo": line, "hi": line, "note": "here"}, actor(ALICE), doc=ps.APP.docs[0])
        page = self.open_md(self.N)
        _, events = traced(
            page, "async () => {drawPinMarks(); await new Promise(r => requestAnimationFrame(() => r()));}", None
        )
        laid = laid_out(events)
        self.assertTrue(laid, "no layout in the trace")
        self.assertLess(len(laid), self.N // 6)
        off = page.evaluate(
            "[...document.querySelectorAll('#md .md-badge')].map(b => b.getBoundingClientRect().top"
            " - document.querySelector(`#md [data-line='${findAnyPin(+b.dataset.id).lo}']`).getBoundingClientRect().top)"
        )
        self.assertEqual(len(off), self.N)
        self.assertLess(max(map(abs, off)), 2)  # the column's border and a rounding; the lines are 20px and more apart


class Zoom(MarkdownBase):
    """No pages to scale: two fingers, which land one after the other, and a trackpad gesture are the browser's on a
    Markdown document, the viewer's own zoom on a PDF document."""

    PROBE = (
        "(()=>{const L=document.getElementById('left'),r=L.getBoundingClientRect(),"
        "t=i=>new Touch({identifier:i,target:L,clientX:r.left+60+i*80,clientY:r.top+120}),"
        "one=new TouchEvent('touchstart',{touches:[t(0)],targetTouches:[t(0)],changedTouches:[t(0)],cancelable:true,bubbles:true}),"
        "ts=new TouchEvent('touchstart',{touches:[t(0),t(1)],targetTouches:[t(0),t(1)],changedTouches:[t(1)],cancelable:true,bubbles:true}),"
        "g=new Event('gesturestart',{cancelable:true,bubbles:true}),ch=new Event('gesturechange',{cancelable:true,bubbles:true});"
        "L.dispatchEvent(one); L.dispatchEvent(ts); L.dispatchEvent(new TouchEvent('touchend',{touches:[],targetTouches:[],changedTouches:[t(0),t(1)],cancelable:true,bubbles:true}));"
        "L.dispatchEvent(g); L.dispatchEvent(ch); L.dispatchEvent(new Event('gestureend',{cancelable:true,bubbles:true}));"
        "return [ts.defaultPrevented,g.defaultPrevented,ch.defaultPrevented,getComputedStyle(L).touchAction];})()"
    )

    def test_pinch_is_the_browsers_on_the_markdown_surface_only(self):
        page = self.open_md(viewport={"width": 820, "height": 1000}, has_touch=True)
        touch, gesture, change, action = page.evaluate(self.PROBE)
        self.assertEqual((touch, gesture, change), (False, False, False))
        self.assertTrue("pinch-zoom" in action or action == "manipulation", action)
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&document.querySelectorAll('#doc .pg').length===2", timeout=10000)
        touch, gesture, change, action = page.evaluate(self.PROBE)
        self.assertEqual((touch, gesture, change), (True, True, True))
        self.assertNotIn("pinch-zoom", action)


# Three raw HTML blocks in a row (a README's head), a code block tall enough that the reading line stays above the heading,
# a heading and a paragraph, and one HTML block alone after them.
HTML_RUN = (
    '<p align="center">a</p>\n\n<p align="center">\n  <img src="x.png">\n</p>\n\n<div>c</div>\n\n'
    + "```\n"
    + "코드\n" * 60
    + "```\n\n"
    + "# 제목\n\n본문.\n\n<div>alone</div>\n"
)
HTML_ALONE = HTML_RUN.split("\n").index("<div>alone</div>") + 1


class HtmlRun(MarkdownBase):
    """Raw HTML blocks in a row are one closed placeholder that opens to its blocks; one alone stays its own."""

    MD_TEXT = HTML_RUN

    def test_a_run_is_one_closed_placeholder_that_opens_to_blocks_that_take_pins(self):
        self.save_via_api(3, 5)
        page = self.open_md(1)
        run = page.evaluate(
            "(()=>{const r=document.querySelector('#md .md-html-run'); return r&&[r.dataset.lo,r.dataset.hi,r.dataset.kind,"
            "r.querySelector('.md-html-sum').textContent,r.querySelector('.md-html-sum').getAttribute('aria-expanded'),"
            "r.querySelectorAll('.md-html[data-lo]').length,r.querySelector('.md-html-body').hidden];})()"
        )
        self.assertEqual(run, ["1", "7", "html", "HTML 블록 3개 · 7줄 · 그리지 않습니다", "false", 0, True])
        self.assertEqual(
            page.evaluate("document.querySelectorAll('#md > .md-html[data-lo=\"%d\"]').length" % HTML_ALONE), 1
        )
        self.assertEqual(page.evaluate("document.getElementById('section-current').textContent"), "문서 처음")
        # closed, the pin on lines 3-5 marks the run and its badge stands at it
        self.assertTrue(page.evaluate("document.querySelector('#md .md-html-run').classList.contains('md-pin')"))
        page.click("#md .md-html-sum")
        page.wait_for_function(
            "document.querySelector('#md .md-html-sum').getAttribute('aria-expanded')==='true'", timeout=5000
        )
        self.assertIsNone(page.evaluate("COMPOSE.current"))  # opening it picks nothing
        self.assertEqual(
            page.evaluate(
                "[...document.querySelectorAll('#md .md-html-run .md-html')].map(e=>[+e.dataset.lo,+e.dataset.hi])"
            ),
            [[1, 1], [3, 5], [7, 7]],
        )
        self.assertIsNone(page.evaluate("document.querySelector('#md .md-html-run').dataset.lo||null"))
        top = page.evaluate(
            "Math.round(document.querySelector('#md .md-html[data-lo=\"3\"]').getBoundingClientRect().top"
            "-document.querySelector('#md .md-badge').getBoundingClientRect().top)"
        )
        self.assertLessEqual(abs(top), 2)
        page.click("#md .md-html[data-lo='3']")  # its own lines: a tap picks the block, the chosen lines merged into it
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===3", timeout=5000)
        self.assertEqual(
            page.evaluate(
                "[COMPOSE.current.lo,COMPOSE.current.hi,COMPOSE.current.scope,COMPOSE.current.env,COMPOSE.current.levels[0].merged]"
            ),
            [3, 5, "block", "html", ["raw"]],
        )


class PageWords(MarkdownBase):
    """The viewer's own words and styles on a Markdown document: no PDF, no build time, the document's headings in its own
    style, the outline's empty line."""

    def test_the_head_line_and_the_outline_speak_of_the_document(self):
        page = self.open_md()
        got = page.evaluate(
            "[document.getElementById('meta-main').dataset.tip,document.getElementById('meta-pages').dataset.tip,"
            "document.getElementById('meta-built-w').hidden,document.getElementById('meta-txt').innerText.trim().endsWith('·')]"
        )
        self.assertEqual(got, ["이 탭의 원문 파일", "브라우저가 원문에서 그리는 문서 형식", True, False])
        # a heading of the document takes none of the viewer's own heading look (a bare h3 rule once did)
        style = page.evaluate(
            "(()=>{const h=document.createElement('h3'); h.textContent='Ab'; document.getElementById('md').appendChild(h);"
            "const s=getComputedStyle(h),c=getComputedStyle(document.getElementById('md')); const out=[s.textTransform,s.letterSpacing,s.color===c.color]; h.remove(); return out;})()"
        )
        self.assertEqual(style, ["none", "normal", True])
        self.write("본문만 있다.\n")
        page.evaluate("buildMarkdownDoc()")
        page.wait_for_function(
            "!document.getElementById('md').textContent.includes('시험 문서')&&" + DRAWN, timeout=8000
        )
        self.assertEqual(
            page.evaluate("document.getElementById('outline-items').textContent"),
            "이 문서에는 이동할 수 있는 제목이 없습니다.",
        )
        page.evaluate("switchDoc('ms')")
        page.wait_for_function("DOC==='ms'&&document.querySelectorAll('#doc .pg').length===2", timeout=10000)
        self.assertEqual(
            page.evaluate(
                "[document.getElementById('meta-main').dataset.tip,document.getElementById('meta-built-w').hidden]"
            ),
            ["PDF를 만든 최상위 원고 파일", False],
        )

    def test_a_link_that_does_not_open_says_why_on_focus_with_its_url_apart(self):
        """A link that does not open is a disabled link to assistive technology, reachable by Tab: the keyboard's focus
        shows its description, the URL in a part of its own that may break anywhere."""
        page = self.open_md()
        rel = page.locator("#md .md-rel").first
        attrs = rel.evaluate(
            "e=>[e.tabIndex,e.getAttribute('role'),e.getAttribute('aria-disabled'),e.getAttribute('aria-description'),e.dataset.tip,e.dataset.tipUrl]"
        )
        self.assertEqual(attrs[:3], [0, "link", "true"])
        self.assertEqual(attrs[3], attrs[4])
        self.assertTrue(attrs[4].startswith("이 링크는 열지 않습니다 · ") and attrs[4].endswith(attrs[5]), attrs)
        page.keyboard.press("Shift")
        rel.focus()
        page.wait_for_function("!document.getElementById('tip').hidden", timeout=5000)
        tip = page.evaluate(
            "[document.getElementById('tip').textContent,(document.querySelector('#tip .tip-url')||{}).textContent,"
            "getComputedStyle(document.querySelector('#tip .tip-url')).wordBreak,getComputedStyle(document.getElementById('tip')).wordBreak]"
        )
        self.assertEqual(tip, [attrs[4], attrs[5], "break-all", "keep-all"])
        self.assertIsNone(page.evaluate("COMPOSE.current"))


class ChangesView(MarkdownBase):
    """A Markdown document's changes open on its rendered compare, and [소스 diff] shows its source diff (no comparison PDF).
    The rendered compare itself is test_viewer_md_compare.py's."""

    def test_the_changes_view_opens_the_rendered_compare_and_the_source_diff(self):
        run = lambda *a: subprocess.run(["git", "-C", str(self.src), *a], check=True, capture_output=True)  # noqa: E731
        run("init", "-q")
        run("config", "user.email", "alice@example.com")
        run("config", "user.name", "Alice")
        run("add", "-A")
        run("commit", "-qm", "first")
        self.write(FIXTURE.replace("문단 셋째 줄.", "문단 셋째 줄을 바꿨다."))
        run("commit", "-qam", "second")
        page = self.open_md()
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        until(
            page,
            "REVISION_VIEW.format===DIFF_FORMAT.RENDERED&&!!document.querySelector('#revision-rendered [data-mdc=mod]')",
            15,
        )
        self.assertTrue(page.evaluate("document.getElementById('revision-pdf-tab').hidden"))
        page.click("#revision-source-tab")
        until(
            page,
            "REVISION_VIEW.format===DIFF_FORMAT.SOURCE&&!document.getElementById('revision-source').hidden&&REVISION_VIEW.sourceCommit",
            15,
        )
        self.assertIn("문단 셋째 줄을 바꿨다.", page.evaluate("document.getElementById('revision-source').textContent"))


class Phone(MarkdownBase):
    """A phone (390x844, touch): a tap on a block opens the composer; the position button reads the line."""

    def test_a_tap_picks_a_block_and_the_position_button_reads_lines(self):
        page = self.open_md(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        self.assertRegex(
            page.evaluate("document.getElementById('btn-pos-p').textContent"), r"^L\d+/%d$" % len(server_lines(self.md))
        )
        self.line_el(page, 4).tap()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.scope==='block'", timeout=5000)
        self.assertEqual(page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi]"), [3, 5])

    def test_the_chosen_lines_come_out_from_under_the_sheet(self):
        """A tap opens a quick note. Only Details lifts the sheet and reveals the chosen lines."""
        page = self.open_md(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        quote = fixture_line("인용 첫")
        page.evaluate(
            "(()=>{const L=document.getElementById('left'),e=document.querySelector(\"#md [data-line='%d']\");"
            "L.scrollTop+=e.getBoundingClientRect().bottom-L.getBoundingClientRect().bottom+12;})()" % quote
        )
        self.line_el(page, quote).tap()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo===%d" % quote, timeout=5000)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertTrue(page.is_visible("#sel-pop"))
        page.fill("#sel-pop textarea", "Check this quote")
        page.tap("[data-act=pop-more]")
        settle(page)
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        self.assertEqual(page.input_value("#note"), "Check this quote")
        got = page.evaluate(
            "[document.querySelector('#md .md-sel').getBoundingClientRect().bottom,"
            "document.getElementById('right').getBoundingClientRect().top]"
        )
        self.assertLessEqual(got[0], got[1])

    def test_a_tap_on_a_link_that_does_not_open_says_why_and_picks_nothing(self):
        page = self.open_md(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        rel = page.locator("#md .md-rel").first
        rel.scroll_into_view_if_needed()
        rel.tap(force=True)  # a disabled link to Playwright (aria-disabled), not to a finger
        page.wait_for_function("!document.getElementById('tip').hidden", timeout=5000)
        self.assertTrue(
            page.evaluate("document.getElementById('tip').textContent.startsWith('이 링크는 열지 않습니다')")
        )
        page.wait_for_timeout(400)
        self.assertIsNone(page.evaluate("COMPOSE.current"))

    def test_a_badge_answers_a_press_44px_wide_on_the_screen_and_off_the_text(self):
        """The phone's gutter is one press wide: a badge answers from 22px left to 22px right of its middle, all of it on
        the screen and left of where the text begins."""
        self.save_via_api(3, 5)
        page = self.open_md(1, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        got = page.evaluate(
            "(()=>{const b=document.querySelector('#md .md-badge'),r=b.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,"
            "at=x=>{const e=document.elementFromPoint(x,y); return !!e&&e.closest('.md-badge')===b;},"
            "md=document.getElementById('md'),text=md.getBoundingClientRect().left+parseFloat(getComputedStyle(md).paddingLeft);"
            "return [at(x-21.5),at(x+21.5),x-22>=0,x+22<=text];})()"
        )
        self.assertEqual(got, [True, True, True, True])

    def test_the_column_fits_the_phones_width(self):
        """The code block's and the table's widest lines scroll inside their own boxes: the column is no wider than the
        pane, and the pane does not scroll sideways (#doc is fit-content for pages, never for this column)."""
        self.write(FIXTURE + "\n```\n" + "x" * 300 + "\n```\n\n|" + " 넓은 칸 |" * 30 + "\n|" + " - |" * 30 + "\n")
        page = self.open_md(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        got = page.evaluate(
            "(()=>{const L=document.getElementById('left'),m=document.getElementById('md').getBoundingClientRect();"
            "return {over:L.scrollWidth-L.clientWidth,right:m.right,width:L.clientWidth};})()"
        )
        self.assertLessEqual(got["over"], 0)
        self.assertLessEqual(got["right"], got["width"] + 1)


def ax(page, selector):
    """Chromium's accessibility node for the first element matching selector: (role, name, description) as a screen reader
    gets them (CDP Accessibility.getPartialAXTree)."""
    cdp = page.context.new_cdp_session(page)
    try:
        found = cdp.send("Runtime.evaluate", {"expression": "document.querySelector(%s)" % json.dumps(selector)})
        node = cdp.send(
            "Accessibility.getPartialAXTree", {"objectId": found["result"]["objectId"], "fetchRelatives": False}
        )["nodes"][0]
    finally:
        cdp.detach()
    return tuple((node.get(k) or {}).get("value") for k in ("role", "name", "description"))


def long_text() -> str:
    """A document long enough to scroll at every size, whose paragraphs wrap differently at every column width: 40 sections,
    each a heading and two three-line paragraphs."""
    out = []
    for i in range(1, 41):
        out += ["## 절 %d" % i, ""]
        for j in range(2):
            out += [
                "%d.%d 문단의 첫 줄은 건물 전력 부하를 예측하는 모델이 시간이 지나며 어떻게 바뀌는지 길게 적는다."
                % (i, j),
                "둘째 줄도 일부러 길게 써서 좁은 화면에서는 여러 번 감기고 넓은 화면에서는 덜 감기게 한다.",
                "셋째 줄.",
                "",
            ]
    return "\n".join(out)


# The source line at the top of the document area: the first line span whose bottom is below the area's top edge.
TOP_LINE = (
    "(()=>{const t=document.getElementById('left').getBoundingClientRect().top+1;"
    "for(const e of document.querySelectorAll('#md [data-line]'))if(e.getBoundingClientRect().bottom>t)return +e.dataset.line;"
    "return 0;})()"
)
# Whether the chosen lines are on screen and uncovered: the point inside the first of them is theirs.
SEEN = (
    "(()=>{const e=document.querySelector('#md .md-sel'); if(!e)return false; const r=e.getClientRects()[0],"
    "h=document.elementFromPoint(r.left+Math.min(20,r.width/2),r.top+r.height/2); return !!h&&!!h.closest('.md-sel');})()"
)
TABLET_PORTRAIT = {"viewport": {"width": 673, "height": 841}, "is_mobile": True, "has_touch": True}


class ReadingSpot(MarkdownBase):
    """A change of the column's width - a rotation, the panel collapsing beside the document, a window resized - reflows the
    document: the line at the top of the document area stays the top line, and a chosen line on screen stays on screen, as
    the PDF surface keeps its reading spot (topAnchor)."""

    MD_TEXT = long_text()

    def to_line(self, page, n):
        """Scroll source line n to the document area's top, 5px into it, and let the scroll be read."""
        page.evaluate(
            "(()=>{const L=document.getElementById('left'),e=document.querySelector(\"#md [data-line='%d']\");"
            "L.scrollTop+=e.getBoundingClientRect().top-L.getBoundingClientRect().top+5;})()" % n
        )
        settle(page)
        self.assertEqual(page.evaluate(TOP_LINE), n)

    def test_a_rotation_there_and_back_keeps_the_top_line(self):
        """673x841 -> 841x673 -> 673x841 on a touch screen (the foldable turned): the top line is the same after each turn."""
        page = self.open_md(**TABLET_PORTRAIT)
        self.to_line(page, 247)
        for size in ({"width": 841, "height": 673}, {"width": 673, "height": 841}):
            with self.subTest(size=size):
                page.set_viewport_size(size)
                settle(page)
                self.assertEqual(page.evaluate(TOP_LINE), 247)

    def test_collapsing_the_panel_beside_the_document_keeps_the_top_line(self):
        """A 1024x768 tablet: [핀 N] collapses the panel beside the document, the column widens, the top line stays."""
        page = self.open_md(viewport={"width": 1024, "height": 768}, is_mobile=True, has_touch=True)
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        self.to_line(page, 247)
        page.locator("#nav-side").tap()
        settle(page)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertEqual(page.evaluate(TOP_LINE), 247)

    def test_a_resized_window_keeps_the_top_line(self):
        """A mouse window from 1440 to 1000px wide (the side panel moves beside a narrower column): the top line stays."""
        page = self.open_md(viewport={"width": 1440, "height": 900})
        self.to_line(page, 247)
        page.set_viewport_size({"width": 1000, "height": 900})
        settle(page)
        self.assertEqual(page.evaluate(TOP_LINE), 247)

    def test_a_chosen_line_stays_on_screen_across_a_rotation(self):
        """A line tapped on the foldable stays uncovered on screen after it turns, and after it turns back: the composer
        alone is not left on screen."""
        page = self.open_md(**TABLET_PORTRAIT)
        self.to_line(page, 241)
        line = 249
        self.line_el(page, line).tap()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo>0", timeout=5000)
        settle(page)
        self.assertTrue(page.evaluate(SEEN))
        for size in ({"width": 841, "height": 673}, {"width": 673, "height": 841}):
            with self.subTest(size=size):
                page.set_viewport_size(size)
                band = "mid-overlay" if size["width"] > size["height"] else "tablet-sheet"
                page.wait_for_function("band => BAND === band", arg=band, timeout=5000)
                settle(page)
                self.assertTrue(page.evaluate(SEEN))
                self.assertFalse(page.evaluate("SIDE_OPEN"))
                self.assertTrue(page.is_visible("#sel-pop"))

    def test_a_chosen_line_low_on_screen_is_brought_back_when_the_column_narrows(self):
        """A line clicked near the bottom of a 1440px window, then the window narrowed to 760px (the panel laid over the
        document, the column a third as wide): the top line alone kept would push the chosen line below the screen, so the
        chosen line is brought back into view."""
        page = self.open_md(viewport={"width": 1440, "height": 900})
        self.to_line(page, 241)
        line = page.evaluate(
            "(()=>{const b=document.getElementById('left').getBoundingClientRect().bottom-60;"
            "return +[...document.querySelectorAll('#md [data-line]')].filter(e=>e.getBoundingClientRect().bottom<b).at(-1).dataset.line;})()"
        )
        self.line_el(page, line).click()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo>0", timeout=5000)
        settle(page)
        self.assertTrue(page.evaluate(SEEN))
        page.set_viewport_size({"width": 760, "height": 900})
        settle(page)
        self.assertTrue(page.evaluate(SEEN))

    def test_the_changes_view_and_back_keeps_the_top_line(self):
        """Reading at line 247, the changes view opened and closed (setViewMode): the column is hidden meanwhile, which reads
        as no width and no line at the top; the spot from before stays and the text comes back at line 247, not line 1."""
        page = self.open_md(viewport={"width": 1440, "height": 900})
        self.to_line(page, 247)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        settle(page)
        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
        settle(page)
        self.assertAlmostEqual(page.evaluate(TOP_LINE), 247, delta=1)

    def test_a_redraw_in_the_changes_view_keeps_the_top_line(self):
        """Reading at line 247, the changes view opened, the earlier paragraphs lengthened on disk (the same lines, taller
        blocks) and drawn again by the light poll while the column is hidden: back on the text at the same width, the top
        line is still line 247 - the spot read before the column was hidden is kept as its line through the hidden redraw
        and put back on that line's new element once the column is shown."""
        page = self.open_md(viewport={"width": 1440, "height": 900})
        self.to_line(page, 247)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        settle(page)
        longer = "셋째 줄을 길게 늘였다. " * 12
        self.write(self.MD_TEXT.replace("셋째 줄.", longer.strip()))
        page.evaluate("pollLightOnce()")
        until(page, "document.querySelector('#md').textContent.includes('셋째 줄을 길게 늘였다.')")
        settle(page)
        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
        settle(page)
        self.assertAlmostEqual(page.evaluate(TOP_LINE), 247, delta=1)

    def test_a_redraw_that_drops_the_line_keeps_the_nearest_line(self):
        """Reading at line 247, the changes view opened and the source cut to 220 lines, drawn again while the column is
        hidden: back on the text, the reading line is gone, so the nearest line kept stands for it - the document stays
        near its (new) end, as the same redraw on screen leaves it - not the very top of the document."""
        page = self.open_md(viewport={"width": 1440, "height": 900})
        self.to_line(page, 247)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        settle(page)
        self.write("\n".join(self.MD_TEXT.split("\n")[:220]) + "\n")
        page.evaluate("pollLightOnce()")
        until(page, "MARKDOWN_VIEW.lines.length <= 221")
        settle(page)
        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
        settle(page)
        self.assertGreater(page.evaluate(TOP_LINE), 150)

    def test_a_rotation_in_the_changes_view_keeps_the_top_line(self):
        """The foldable turned while its changes view is open: the column comes back at the other width, reflowed, and the
        line at the top is still line 247 (the spot read before the column was hidden, put back at the new width)."""
        page = self.open_md(**TABLET_PORTRAIT)
        self.to_line(page, 247)
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        settle(page)
        page.set_viewport_size({"width": 841, "height": 673})
        settle(page)
        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
        settle(page)
        self.assertAlmostEqual(page.evaluate(TOP_LINE), 247, delta=1)


class ReadingPlaceOnRedraw(MarkdownBase):
    """The source edited while it is read: the text at the top of the document area is still at the top once it is drawn
    again."""

    FENCE = 81
    MD_TEXT = "".join("문단 %d\n\n" % n for n in range(40)) + "```\ncode\n```\n\n" + "뒤 문단\n\n" * 60
    TOP_TEXT = (  # the text of the first line that shows at the top of the document area
        "(()=>{const t=$('#left').getBoundingClientRect().top+1;"
        "return [...document.querySelectorAll('#md [data-line]')].find(e=>e.getBoundingClientRect().bottom>t).textContent.trim();})()"
    )

    def edit(self, page, text, mark):
        """Write text to the source, and wait until the document that holds mark is drawn from it."""
        self.write(text)
        page.evaluate("pollLightOnce()")
        until(page, DRAWN + "&&document.querySelector('#md').textContent.includes(%s)" % json.dumps(mark))
        settle(page)

    def test_the_top_of_a_code_block_stays_at_the_top(self):
        """A code block's box starts on its fence, a line no text on screen carries. With the pane's top inside the box's
        upper edge, a paragraph above that grows leaves the box where it was."""
        page = self.open_md()
        at = "document.querySelector('#md pre').getBoundingClientRect().top-$('#left').getBoundingClientRect().top"
        page.evaluate("$('#left').scrollTop+=%s+3" % at)
        settle(page)
        self.assertEqual(page.evaluate("readingAnchor().line"), self.FENCE)
        self.edit(page, self.MD_TEXT.replace("문단 1\n", "길어진 문단 " * 200 + "\n", 1), "길어진 문단")
        self.assertAlmostEqual(page.evaluate(at), -3, delta=1)

    def test_text_added_or_removed_above_leaves_the_same_text_at_the_top(self):
        """Lines added above the reading place, then taken out again, change the number of every line below them. The
        paragraph at the top stays the one that was there; the place is not the line number, which now names other text.
        The same while the changes view hides the document."""
        longer = "새 글\n\n" * 10 + self.MD_TEXT
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                self.write(self.MD_TEXT)
                page = self.open_md()
                page.evaluate("$('#left').scrollTop+=$(\"#md [data-line='61']\").getBoundingClientRect().top-100")
                settle(page)
                read = page.evaluate(self.TOP_TEXT)
                self.assertRegex(read, r"^문단 (2|3)\d$")
                for text, count in ((longer, 10), (self.MD_TEXT, 0)):
                    if hidden:
                        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
                        settle(page)
                    self.write(text)
                    page.evaluate("pollLightOnce()")
                    until(
                        page,
                        DRAWN + "&&document.querySelector('#md').textContent.split('새 글').length===%d" % (count + 1),
                    )
                    if hidden:
                        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
                    settle(page)
                    self.assertEqual(page.evaluate(self.TOP_TEXT), read)

    def test_a_document_edited_while_another_is_open_returns_to_the_same_text(self):
        """Lines are added above the reading place while the reader is in another document. On the way back the document
        opens at the paragraph it was left at, whatever line that is now."""
        page = self.open_md()
        page.evaluate("$('#left').scrollTop+=$(\"#md [data-line='61']\").getBoundingClientRect().top-100")
        settle(page)
        read = page.evaluate(self.TOP_TEXT)
        self.assertRegex(read, r"^문단 (2|3)\d$")
        page.evaluate("switchDoc('ms')")
        until(page, "DOC==='ms'")
        self.write("새 글\n\n" * 10 + self.MD_TEXT)
        page.evaluate("switchDoc('nt')")
        until(page, DRAWN + "&&document.querySelector('#md').textContent.includes('새 글')")
        settle(page)
        self.assertEqual(page.evaluate(self.TOP_TEXT), read)

    def test_a_document_left_at_its_top_opens_at_its_top(self):
        """A document left far down opens there again; left at its very top, it opens at the top, after a switch to another
        document and back as after a reload - not at the place it was left at before."""
        page = self.open_md()

        def there_and_back():
            page.evaluate("switchDoc('ms')")
            until(page, "DOC==='ms'")
            page.evaluate("switchDoc('nt')")
            page.wait_for_function(DRAWN, timeout=20000)
            settle(page)

        page.evaluate("$('#left').scrollTop=1000")
        settle(page)
        there_and_back()
        self.assertAlmostEqual(page.evaluate("$('#left').scrollTop"), 1000, delta=2)
        page.evaluate("$('#left').scrollTop=0")
        settle(page)
        there_and_back()
        self.assertEqual(page.evaluate("$('#left').scrollTop"), 0)
        page.reload()
        page.wait_for_function(DRAWN, timeout=20000)
        settle(page)
        self.assertEqual(page.evaluate("$('#left').scrollTop"), 0)

    def test_a_reload_in_the_changes_view_keeps_the_reading_place(self):
        """The page loaded again while the changes view hides the document: back on the text it is read at the line it was
        read at. A hidden document has no line at its top to read the place off."""
        page = self.open_md()
        page.evaluate("$('#left').scrollTop+=$(\"#md [data-line='61']\").getBoundingClientRect().top-100")
        settle(page)
        read = page.evaluate("readingAnchor().line")
        page.evaluate("setViewMode(VIEW_MODE.REVISIONS)")
        settle(page)
        page.reload()
        page.wait_for_function("typeof MARKDOWN_VIEW!=='undefined'&&MARKDOWN_VIEW.shown===DOC", timeout=20000)
        page.evaluate("setViewMode(VIEW_MODE.MANUSCRIPT)")
        page.wait_for_function(DRAWN, timeout=20000)
        settle(page)
        self.assertEqual(page.evaluate("readingAnchor().line"), read)


class Accessibility(MarkdownBase):
    """What a screen reader and a keyboard meet on a Markdown document: the names say document, not PDF; the pin badges come
    in line order; the document's language is not the screen's; the outline's names are the headings; the focus stays at
    the place after the composer closes."""

    def test_the_document_area_and_the_quotes_are_named_for_the_document(self):
        """The document area is the region 'Markdown 문서' (a PDF document's stays 'PDF 쪽'), and the composer's and a card's
        quote say the text was chosen in the document - in both languages."""
        for lang, area, quote, pdf in (
            ("ko", "Markdown 문서", "문서에서 고른 글자: ", "PDF 쪽"),
            ("en", "Markdown document", "Text chosen in the document: ", "PDF pages"),
        ):
            with self.subTest(lang=lang):
                self.setUp_fresh()
                page = self.open_md(lang=lang)
                self.assertEqual(ax(page, "#left")[:2], ("region", area))
                self.pick_line(page, 4)
                self.assertEqual(page.evaluate("document.querySelector('#c-quote .sr-only').textContent"), quote)
                self.save(page)
                self.assertEqual(
                    page.evaluate("document.querySelector('#pins .pin .quote .sr-only').textContent"), quote
                )
                page.evaluate("switchDoc('ms')")
                page.wait_for_function("DOC==='ms'&&document.querySelectorAll('#doc .pg').length===2", timeout=10000)
                self.assertEqual(ax(page, "#left")[:2], ("region", pdf))

    def setUp_fresh(self):
        """A fresh server state for the next language (no pin saved by the last)."""
        self.tearDown()
        self.setUp()

    def test_badges_come_in_line_order_where_their_lines_are(self):
        """Pins saved on lines 59, 3, 10 and 9 (#1-#4; 9 and 10 are items of one list): their badges come in line order,
        each just before its line in the document's order - Tab and a screen reader meet a badge where its line is, not
        after the last link - and each still stands at its line's height in the gutter (within the 2px its rounded offset
        may take)."""
        last, item, item2 = fixture_line("마지막 문단"), fixture_line("첫째 항목"), fixture_line("둘째 항목")
        for lo in (last, 3, item2, item):
            self.save_via_api(lo, lo)
        page = self.open_md(4)
        got = page.evaluate(
            "[...document.querySelectorAll('#md .md-badge')].map(b=>{const p=PINS.find(x=>x.id===+b.dataset.id),"
            "e=lineLeaves(p.lo,p.lo)[0],links=[...document.querySelectorAll('#md a,#md [role=link]')].filter(a=>a.compareDocumentPosition(e)&Node.DOCUMENT_POSITION_FOLLOWING);"
            "return [p.lo,!!(b.compareDocumentPosition(e)&Node.DOCUMENT_POSITION_FOLLOWING),"
            "links.every(a=>a.compareDocumentPosition(b)&Node.DOCUMENT_POSITION_FOLLOWING),"
            "Math.abs(b.getBoundingClientRect().top-e.getBoundingClientRect().top)<2];})"
        )
        self.assertEqual(got, [[n, True, True, True] for n in (3, item, item2, last)])

    def test_the_document_is_not_said_in_the_screens_language(self):
        """The document's language is not known: #md says so (lang=""), so an English screen does not read a Korean
        document with an English voice, nor a Korean screen an English one."""
        for lang in ("en", "ko"):
            with self.subTest(lang=lang):
                page = self.open_md(lang=lang)
                self.assertEqual(page.evaluate("document.documentElement.lang"), lang)
                self.assertEqual(page.evaluate("document.getElementById('md').getAttribute('lang')"), "")

    def test_an_outline_entry_is_named_by_its_heading(self):
        """An outline entry is named by its heading alone - not the dot that stands for no number, nor the line label -
        and the line is its description."""
        page = self.open_md()
        i = page.evaluate("MARKDOWN_VIEW.heads.findIndex(h=>h.title==='목록')")
        role, name, desc = ax(page, "#outline-items button[data-index='%d']" % i)
        self.assertEqual((role, name), ("button", "목록"))
        self.assertIn(str(fixture_line("## 목록")), desc or "")

    def test_esc_and_save_leave_the_focus_at_the_place(self):
        """Esc in the note puts the focus on the line that was clicked (line 4 - the pick is its paragraph, 3-5), so the next
        Tab goes on in the document, not to the sidebar; a save (Ctrl+Enter) puts it on the new pin's badge."""
        page = self.open_md()
        self.pick_line(page, 4)
        self.assertEqual(page.evaluate("document.activeElement.id"), "note")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.closest('#md [data-line]')?.dataset.line"), "4")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate("document.getElementById('md').contains(document.activeElement)"))
        self.pick_line(page, 4)
        page.fill("#note", "키보드로 저장")
        page.keyboard.press("Control+Enter")
        page.wait_for_function("PINS.length===1&&!COMPOSE.current", timeout=8000)
        settle(page)
        self.assertEqual(
            page.evaluate("document.activeElement.matches('#md .md-badge')&&+document.activeElement.dataset.id"),
            page.evaluate("PINS[0].id"),
        )

    def test_a_late_save_leaves_the_focus_in_a_note_begun_since(self):
        """A save's pins reload held back, and meanwhile another line picked and its note typed: when the reload comes the
        focus and the typed text stay in the new note - the earlier save does not send the focus to its pin's badge."""
        page = self.open_md()
        self.pick_line(page, 4)
        page.fill("#note", "먼저 저장")
        held = hold_pin_reads(page)
        page.keyboard.press("Control+Enter")
        until(page, lambda: page.evaluate("!COMPOSE.current&&document.getElementById('composer').hidden") and held)
        self.pick_line(page, fixture_line("첫째 항목"))
        page.focus("#note")
        page.keyboard.type("새 메모")
        held[0].fallback()
        until(page, "PINS.length===1")
        settle(page)
        self.assertEqual(
            page.evaluate("[document.activeElement.id,document.getElementById('note').value]"), ["note", "새 메모"]
        )


class HiddenHeading(MarkdownBase):
    """A heading that holds a bidirectional override: the section rung names it, never shows it raw (ADR-0029 D5)."""

    MD_TEXT = "# head\u202eabc\n\n문단이다.\n"

    def test_the_section_rung_names_the_heading_s_hidden_characters(self):
        """A pick of the paragraph under '# head<U+202E>abc': the section rung's text, its aria-label and its description
        hold no character of the repertoire and show ⟨U+202E⟩ in its place."""
        page = self.open_md()
        got = self.pick_line(page, 3)
        self.assertEqual(
            [lv[0] for lv in got["levels"]], ["block", "section"]
        )  # a one-line paragraph: its line merges in
        rung = page.evaluate(
            "(()=>{const b=document.querySelector('#c-levels button[data-level=section]');"
            "return b&&{text:b.textContent,label:b.getAttribute('aria-label'),desc:b.getAttribute('aria-description')||b.dataset.tip||'',"
            "raw:[b.textContent,b.getAttribute('aria-label'),b.getAttribute('aria-description')||'',b.dataset.tip||''].some(t=>ANY_HIDDEN.test(t))};})()"
        )
        self.assertIsNotNone(rung)
        self.assertIn("head⟨U+202E⟩abc", rung["text"])
        self.assertIn("head⟨U+202E⟩abc", rung["label"])
        self.assertNotIn("\u202e", rung["text"] + rung["label"] + rung["desc"])
        self.assertFalse(rung["raw"])


class CoreFirefox(Picking):
    """The draw, a pick and its save in Firefox."""

    BROWSER_ENGINE = "firefox"


# Keep the CSP helpers imported: a test here that injects a violation would mark it expected (helpers_csp.harness_own).
_ = helpers_csp
