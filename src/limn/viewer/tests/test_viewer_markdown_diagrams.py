"""Mermaid stays attached to the Markdown source in the real viewer."""

import json

from limn.viewer.tests.test_viewer_markdown import DRAWN, MarkdownBase
from limn.viewer.tests.test_viewer_md_compare import OneNote

from helpers_browser import settle, until

FLOW = """# 배포 순서

```mermaid
flowchart LR
    A[검토] --> B[배포]
```
"""
SEQUENCE = """```mermaid
sequenceDiagram
    사용자->>서버: 검토 요청
    서버-->>사용자: 응답
```
"""


class Diagrams(MarkdownBase):
    """Rendered programs keep their source selection and pin navigation."""

    MD_TEXT = FLOW + "\n" + SEQUENCE

    def test_pin_panel_keeps_its_name_and_count_in_both_states(self):
        page = self.open_md()
        page.set_viewport_size({"width": 809, "height": 901})
        page.wait_for_selector("body.lay-mid")
        page.evaluate("setSide(false, true, false)")
        self.assertFalse(page.is_visible("#btn-side"))
        toggles = [page.locator("#nav-side")]
        widths = []
        for button in toggles:
            self.assertIn("핀 목록", button.get_attribute("aria-label"))
            self.assertTrue(button.locator(".ic-pin").is_visible())
            self.assertEqual(button.locator(".side-n").inner_text(), "0")
            self.assertIn("패널 펴기", button.get_attribute("aria-label"))
            self.assertEqual(button.evaluate("e=>getComputedStyle(e).boxShadow"), "none")
            self.assertEqual(button.evaluate("e=>getComputedStyle(e).borderLeftWidth"), "0px")
            widths.append(button.bounding_box()["width"])
        self.assertFalse(toggles[0].locator(".side-n").is_visible())
        # Without the PDF search field the spare room still belongs before the entire tool group.
        self.assertFalse(page.is_visible("#doc-search"))
        self.assertEqual(
            page.evaluate("""() => {
              const [split, pins, settings] = ['#split-open','#nav-side','#btn-settings']
                .map(s => document.querySelector(s).getBoundingClientRect());
              return [pins.left - split.right, settings.left - pins.right];
            }"""),
            [4, 4],
        )
        toggles[0].click()
        for button, width in zip(toggles, widths, strict=True):
            self.assertIn("핀 목록", button.get_attribute("aria-label"))
            self.assertNotIn("닫기", button.inner_text())
            self.assertIn("패널 접기", button.get_attribute("aria-label"))
            self.assertEqual(button.bounding_box()["width"], width)
        toggles[0].click()
        self.assertEqual(toggles[0].get_attribute("aria-expanded"), "false")

    def test_sequence_fits_without_scrolling_the_code_block(self):
        page = self.open_md()
        page.set_viewport_size({"width": 809, "height": 901})
        block = page.locator("#md pre").last
        block.locator(".md-diagram > svg").wait_for()
        self.assertTrue(block.evaluate("e=>e.scrollHeight<=e.clientHeight+1 && e.scrollWidth<=e.clientWidth+1"))
        self.assertTrue(block.locator(".md-enlarge").is_visible())

    def test_diagram_switch_keeps_its_position_and_zoom_is_a_separate_action(self):
        page = self.open_md(viewport={"width": 673, "height": 841}, is_mobile=True, has_touch=True)
        tools = page.locator("#md .md-diagram-tools").first
        modes = tools.locator(".seg")
        zoom = tools.locator(":scope > .md-enlarge")
        self.assertEqual(modes.bounding_box()["height"], 36)
        self.assertEqual(zoom.bounding_box()["height"], 28)
        self.assertEqual(modes.locator("button").count(), 2)
        x = modes.bounding_box()["x"]
        modes.locator(".md-source").tap()
        self.assertTrue(zoom.is_hidden())
        self.assertEqual(modes.bounding_box()["x"], x)
        self.assertEqual(modes.locator("[aria-pressed=true]").count(), 1)
        modes.locator("button").first.tap()
        self.assertTrue(zoom.is_visible())

    def test_diagram_block_and_source_pin(self):
        page = self.open_md()
        page.set_default_timeout(8000)
        block = page.locator("#md pre").first
        chart = block.locator(".md-diagram > svg")
        chart.wait_for()
        self.assertIn("배포", chart.text_content())
        self.assertIn("응답", page.locator("#md pre").last.locator(".md-diagram > svg").text_content())
        block.locator(".md-diagram").click()
        page.wait_for_function("COMPOSE.current?.scope === 'block'")
        self.assertEqual(page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi,COMPOSE.current.env]"), [3, 6, "code"])
        self.assertEqual(page.evaluate("COMPOSE.current.quote"), "flowchart LR A[검토] --> B[배포]")
        page.keyboard.press("Escape")
        block.locator(".md-source").click()
        line = block.locator('[data-line="5"]')
        line.wait_for()
        page.evaluate("""() => {
          const line = document.querySelector('#md [data-line="5"]');
          const text = line.firstChild;
          const start = text.data.indexOf("검토");
          getSelection().setBaseAndExtent(text,start,text,start+2);
          line.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
        }""")
        page.wait_for_function("COMPOSE.current?.quote === '검토'")
        self.save(page)
        page.reload()
        chart.wait_for()
        page.evaluate("jumpToPinLines(PINS[0].id)")
        line.wait_for()
        self.assertEqual(page.evaluate("[...CSS.highlights.get('limn-md-open')][0].toString()"), "검토")

    def test_unsupported_and_invalid_diagrams_keep_the_source(self):
        self.write("```mermaid\nunknownChart\n```\n\n```mermaid\nflowchart LR\nA --> [\n```\n\n" + FLOW)
        page = self.open_md()
        page.wait_for_selector("#md .md-diagram > svg", timeout=12000)
        self.assertEqual(page.locator("#md .md-diagram-error").count(), 2)
        self.assertTrue(page.locator("#md pre").first.locator("code").is_visible())

    def test_a_flowchart_with_its_own_colours_is_drawn_in_the_viewers(self):
        """A program that sets its colours is drawn with the paint a plain one gets, in the light theme and the dark one:
        none of its colours reaches the page. [원문] still shows the program as written, colours and all."""
        plain = "flowchart LR\nA[검토] --> B[배포]"
        styled = plain.replace("[검토]", "[검토]:::hot") + (
            "\nclassDef hot fill:#fdd,stroke:#900,color:#000\nclass B hot\nstyle B fill:#ff0\nlinkStyle 0 stroke:#00f"
        )
        self.write("```mermaid\n%s\n```\n\n```mermaid\n%s\n```\n" % (plain, styled))
        page = self.open_md()
        charts = page.locator("#md .md-diagram > svg")
        charts.nth(1).wait_for(timeout=12000)
        painted = """svg => [...svg.querySelectorAll('*')].map(e => [e.localName, getComputedStyle(e).fill,
          getComputedStyle(e).stroke, getComputedStyle(e).strokeWidth])"""
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("theme => { document.documentElement.dataset.theme = theme; }", theme)
                self.assertEqual(charts.nth(1).evaluate(painted), charts.nth(0).evaluate(painted))
        block = page.locator("#md pre").nth(1)
        block.locator(".md-source").click()
        self.assertIn("classDef hot fill:#fdd,stroke:#900,color:#000", block.locator("code").inner_text())

    def test_a_label_of_two_lines_is_drawn_and_named_as_two_words(self):
        """A `<br/>` in a label breaks its line in the drawing, and the drawing's name keeps the two lines apart."""
        self.write('```mermaid\nflowchart LR\nA["초안<br/>검토"] --> B[배포]\n```\n')
        page = self.open_md()
        chart = page.locator("#md .md-diagram > svg")
        chart.wait_for(timeout=12000)
        self.assertEqual(chart.locator("text").first.locator("tspan").all_text_contents(), ["초안", "검토"])
        self.assertEqual(chart.get_attribute("aria-label"), "초안 검토 · 배포")

    def test_the_drawings_name_reads_as_its_labels_do(self):
        """A bold or slanted part of a word is no word of its own, in one line or in two; a title that breaks its line
        with `<br/>` is read without the tag."""
        for code, name in (
            ('flowchart LR\nA["`검**토**중`"]', "검토중"),
            ('flowchart LR\nA["`초안<br/>검**토**중`"] --> B[배포]', "초안 검토중 · 배포"),
            ("flowchart LR\naccTitle: 초안<br/>검토\nA --> B", "초안 검토"),
        ):
            with self.subTest(code=code):
                self.write("```mermaid\n%s\n```\n" % code)
                page = self.open_md()
                chart = page.locator("#md .md-diagram > svg")
                chart.wait_for(timeout=12000)
                self.assertEqual(chart.get_attribute("aria-label"), name)
                page.context.close()

    def test_split_draws_its_own_copy_and_enlarging_does_not_create_a_pin(self):
        page = self.open_md()
        page.set_default_timeout(8000)
        page.locator("#split-open").click()
        page.select_option("#split-doc", "nt")
        block = page.locator("#split-body pre").first
        block.locator(".md-diagram > svg").wait_for()
        block.locator(".md-enlarge").click()
        dialog = page.locator("dialog.md-inspect")
        self.assertIn("검토", dialog.locator(".md-inspect-stage svg").text_content())
        dialog.locator('[aria-label="닫기"]').click()
        block.locator(".md-source").click()
        self.assertTrue(block.locator("code").is_visible())
        self.assertTrue(page.locator("#md .md-diagram").first.is_visible())
        self.assertFalse(page.evaluate("!!COMPOSE.current"))

    def test_reconstruction_keeps_plain_labels_and_rejects_unrecognized_drawing_content(self):
        page = self.open_md()
        root = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40">'

        def read(body):
            return page.evaluate("raw => diagramSvg(raw)?.outerHTML ?? null", root + body + "</svg>")

        label = read('<text x="12" y="24" id="sample" style="opacity:0">두 판 &amp; 원문</text>')
        self.assertIn("두 판 &amp; 원문", label)
        self.assertNotIn("sample", label)
        self.assertNotIn("opacity", label)
        for body in ("<image/>", '<rect fill="url(#paint)"/>', '<rect width="50000"/>', "<g>" * 33 + "</g>" * 33):
            self.assertIsNone(read(body))

    def test_reader_keeps_code_if_the_worker_is_unavailable(self):
        page = self.open_md()
        page.route("**/vendor/mermaid/worker.mjs", lambda route: route.abort())
        page.reload()
        page.locator("#md .md-diagram-error").first.wait_for(timeout=8000)
        self.assertIn("flowchart LR", page.locator("#md pre code").first.text_content())

    def test_a_renderer_that_is_slow_to_arrive_still_draws(self):
        """The renderer comes later than the two seconds a drawing may take, over a slow connection: the diagram is drawn
        once it is there."""
        self.write(FLOW)
        page = self.open_md()
        page.locator("#md .md-diagram > svg").wait_for(timeout=15000)  # this page has asked for all it will ask for
        held = []
        page.route("**/vendor/mermaid/worker.mjs", lambda route: held.append(route))
        page.reload()
        page.wait_for_function(DRAWN, timeout=15000)
        self.wait_held(page, held)
        page.wait_for_timeout(2300)
        self.assertEqual(len(held), 1)
        page.unroute("**/vendor/mermaid/worker.mjs")
        held[0].fallback()
        page.locator("#md .md-diagram > svg").first.wait_for(timeout=15000)
        self.assertEqual(page.locator("#md .md-diagram-error").count(), 0)

    def test_large_program_keeps_the_source_without_blocking_the_next_diagram(self):
        self.write("```mermaid\nflowchart LR\nA[" + "긴" * 6000 + "]\n```\n\n" + FLOW)
        page = self.open_md()
        page.wait_for_selector("#md .md-diagram > svg", timeout=8000)
        self.assertIn("크기 한도", page.locator("#md .md-diagram-error").text_content())
        self.assertIn("긴", page.locator("#md pre code").first.text_content())

    def test_plain_code_does_not_load_a_renderer(self):
        self.write("```python\nprint('mermaid')\n```")
        page = self.open_md()
        self.assertEqual(page.locator("#md pre code").count(), 1)
        self.assertFalse(
            page.evaluate("performance.getEntriesByType('resource').some(e=>e.name.includes('/vendor/mermaid/'))")
        )


class DiagramPlace(MarkdownBase):
    """A diagram among text that scrolls: drawn before it is reached, and the place read at stays."""

    MD_TEXT = "".join("앞 문단 %d\n\n" % n for n in range(60)) + FLOW + "\n" + "뒤 문단\n\n" * 60
    BELOW = "(e=>e.getBoundingClientRect().top-$('#left').getBoundingClientRect().bottom)(document.querySelector('#md pre'))"
    ABOVE = (
        "(e=>$('#left').getBoundingClientRect().top-e.getBoundingClientRect().top)(document.querySelector('#md pre'))"
    )

    def test_a_diagram_is_drawn_before_it_is_scrolled_into_view(self):
        """A program 100px under the bottom of the document area is drawn there, so it stands in its size when it is
        reached and the text under it does not move while it is read."""
        page = self.open_md()
        page.evaluate("$('#left').scrollTop+=%s-100" % self.BELOW)
        settle(page)
        page.locator("#md .md-diagram > svg").wait_for(state="attached", timeout=15000)
        self.assertGreater(page.evaluate(self.BELOW), 50)

    def edit(self, page, text):
        """Write text to the source and wait until it is drawn."""
        self.write(text)
        page.evaluate("pollLightOnce()")
        until(page, DRAWN + "&&MARKDOWN_VIEW.lines.join('\\n')===%s" % json.dumps(text.removesuffix("\n")))
        settle(page)

    def test_an_edit_elsewhere_leaves_the_reader_inside_the_diagram(self):
        """Edits of another paragraph while the top of the area is inside a diagram: the unchanged diagram stands there at
        once, without a renderer started for it again, and the reader stays as far into it as before - it does not shrink
        to its code and grow back, moving on at every edit."""
        page = self.open_md()
        started = []
        page.on("request", lambda request: started.append(request.url) if "/vendor/mermaid/" in request.url else None)
        page.evaluate("document.querySelector('#md pre').scrollIntoView()")
        page.locator("#md .md-diagram > svg").wait_for(timeout=15000)
        page.evaluate("$('#left').scrollTop+=60-%s" % self.ABOVE)
        settle(page)
        self.assertAlmostEqual(page.evaluate(self.ABOVE), 60, delta=1)
        drawn = len(started)
        for n in (1, 2, 3):
            self.edit(page, self.MD_TEXT.replace("앞 문단 1\n", "앞 문단 1 고침 %d\n" % n))
            self.assertEqual(page.locator("#md .md-diagram > svg").count(), 1)
            self.assertAlmostEqual(page.evaluate(self.ABOVE), 60, delta=1)
        self.assertEqual(len(started), drawn)

    def test_a_reload_leaves_the_reader_inside_the_diagram(self):
        """A reload draws the diagram's few lines of code first and the diagram later. The place kept inside the diagram is
        further down than that code reaches: the reader stands there once it is drawn, not past it by its height."""
        page = self.open_md()
        drawn = page.locator("#md .md-diagram > svg")
        page.evaluate("document.querySelector('#md pre').scrollIntoView()")
        drawn.wait_for(timeout=15000)
        into = page.evaluate("Math.round(document.querySelector('#md pre').getBoundingClientRect().height)") - 30
        page.evaluate("y=>{$('#left').scrollTop+=y-%s}" % self.ABOVE, into)
        settle(page)
        self.assertAlmostEqual(page.evaluate(self.ABOVE), into, delta=1)
        page.reload()
        drawn.wait_for(timeout=15000)
        settle(page)
        self.assertAlmostEqual(page.evaluate(self.ABOVE), into, delta=1)

    def test_a_reload_leaves_the_reader_inside_a_diagram_near_the_end(self):
        """Before the diagram is drawn the document is too short to scroll to the place kept: the reader stands there once
        it is drawn all the same, not where the short document ended."""
        steps = "\n".join("    S%d[단계 %d] --> S%d[단계 %d]" % (n, n, n + 1, n + 1) for n in range(12))
        self.write("앞 문단\n\n" * 30 + "```mermaid\nflowchart TD\n" + steps + "\n```\n")
        page = self.open_md()
        drawn = page.locator("#md .md-diagram > svg")
        page.evaluate("document.querySelector('#md pre').scrollIntoView()")
        drawn.wait_for(timeout=15000)
        page.evaluate("$('#left').scrollTop=$('#left').scrollHeight")
        settle(page)
        into = page.evaluate(self.ABOVE)
        self.assertGreater(into, 200)
        page.reload()
        drawn.wait_for(timeout=15000)
        settle(page)
        self.assertAlmostEqual(page.evaluate(self.ABOVE), into, delta=1)

    def top_block(self, page):
        """The index of the last code block whose top is at or above the document area's."""
        return page.evaluate(
            "[...document.querySelectorAll('#md pre')]"
            ".filter(e=>e.getBoundingClientRect().top<=$('#left').getBoundingClientRect().top).length-1"
        )

    def test_the_line_said_inside_a_scrolling_block_is_the_one_seen_there(self):
        """The line number at the top is that of the line on the reading line, also in a long code block that scrolls inside
        itself: it goes on with the block's own scrolling, and with the document's to the text after it. A line the block
        does not show is never said, though it measures as if the block ran on over the text around it."""
        code = "".join("줄 %d\n" % n for n in range(300))
        self.write("앞 문단\n\n" * 30 + "```text\n" + code + "```\n\n" + "뒤 문단\n\n" * 60)
        page = self.open_md()
        first = 30 * 2 + 2  # the source line of "줄 0"
        seen = """()=>{const pre=document.querySelector('#md pre'), y=$('#left').getBoundingClientRect().top+readingDepth($('#left'));
          return [...pre.querySelectorAll('[data-line]')].filter(e=>e.getBoundingClientRect().top<=y).length-1}"""
        page.evaluate("document.querySelector('#md pre').scrollIntoView()")
        self.assertTrue(page.evaluate("(e=>e.scrollHeight>e.clientHeight+500)(document.querySelector('#md pre'))"))
        for inner in (0, 400, 900):
            page.evaluate("y=>{document.querySelector('#md pre').scrollTop=y; $('#left').scrollTop+=1}", inner)
            settle(page)
            line = page.evaluate(seen)
            self.assertGreater(line, inner // 30)
            self.assertEqual(page.evaluate("readingLine()"), first + line)
        page.evaluate("$('#left').scrollTop+=document.querySelector('#md pre').getBoundingClientRect().height+40")
        settle(page)
        self.assertGreater(page.evaluate("readingLine()"), first + 300)

    def test_of_many_known_diagrams_only_the_nearest_are_put_back_at_once(self):
        """A document of forty large diagrams, all drawn before, is edited twice while its middle is read: those around the
        reader are there at once, and the others come when they are neared, so that no edit stops the page for all of
        them. The reader stays in the same diagram, though the programs of the others, longer than their blocks show,
        stand as code around it."""
        flow = "```mermaid\nflowchart TD\n%s```\n\n" % "".join(
            "A%d[단계] --> A%d[단계]\n" % (n, n + 1) for n in range(60)
        )
        text = "첫 문단\n\n" + flow * 40
        self.write(text)
        page = self.open_md()
        page.evaluate("document.querySelectorAll('#md pre')[20].scrollIntoView()")
        page.locator("#md pre").nth(20).locator(".md-diagram > svg").wait_for(timeout=15000)
        page.evaluate("$('#left').scrollTop+=60")
        settle(page)
        for changed in ("고친 문단", "다시 고친 문단"):
            self.edit(page, text.replace("첫 문단", changed))
            self.assertEqual(self.top_block(page), 20)
        drawn = page.evaluate("[...document.querySelectorAll('#md pre')].map(e=>!!e.querySelector('.md-diagram'))")
        self.assertEqual(drawn[18:23], [True] * 5)
        self.assertLess(sum(drawn), 20)
        page.evaluate("document.querySelectorAll('#md pre')[39].scrollIntoView()")
        page.locator("#md pre").nth(39).locator(".md-diagram > svg").wait_for(timeout=15000)

    def test_a_source_the_reader_opened_stays_open_after_an_edit(self):
        """[원문] is pressed, then text is added above and the program itself is edited: the block still shows its source
        after each, and [그림] draws the program as it is now."""
        page = self.open_md()
        page.evaluate("document.querySelector('#md pre').scrollIntoView()")
        page.locator("#md .md-diagram > svg").wait_for(timeout=15000)
        page.locator("#md .md-source").click()
        above = self.MD_TEXT.replace("앞 문단 1\n", "앞 문단 1\n\n새 문단\n")
        for text in (above, above.replace("[배포]", "[출시]")):
            self.edit(page, text)
            page.locator("#md .md-source").wait_for(timeout=15000)
            settle(page)
            self.assertEqual(page.locator("#md .md-source").get_attribute("aria-pressed"), "true")
            self.assertTrue(page.locator("#md pre code").is_visible())
        page.locator("#md .md-diagram-tools button").first.click()
        self.assertIn("출시", page.locator("#md .md-diagram > svg").text_content())

    def test_a_line_chosen_in_the_program_stays_in_view_after_an_edit(self):
        """A line of the program is chosen for a pin, and another paragraph is edited: the block still shows its source,
        with the chosen line marked, and not the drawing over it."""
        page = self.open_md()
        page.evaluate("document.querySelector('#md pre').scrollIntoView()")
        page.locator("#md .md-diagram > svg").wait_for(timeout=15000)
        page.locator("#md .md-source").click()
        line = self.MD_TEXT.split("\n").index("flowchart LR") + 2
        page.evaluate(
            """n => {
              const line = document.querySelector(`#md [data-line="${n}"]`), text = line.firstChild;
              getSelection().setBaseAndExtent(text, text.data.indexOf("검토"), text, text.data.indexOf("검토") + 2);
              line.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));
            }""",
            line,
        )
        page.wait_for_function("COMPOSE.current?.quote === '검토'")
        self.assertEqual(page.evaluate("[COMPOSE.current.lo,COMPOSE.current.hi]"), [line, line])
        self.edit(page, self.MD_TEXT.replace("앞 문단 1\n", "앞 문단 1 고침\n"))
        self.assertTrue(page.locator("#md pre code").is_visible())
        self.assertEqual(page.evaluate("[...document.querySelectorAll('#md .md-sel')].map(e=>+e.dataset.line)"), [line])


class DiagramChanges(OneNote):
    """A comparison pairs the programs before drawing either version."""

    def texts(self):
        return [FLOW, FLOW.replace("배포]", "승인]")]

    def test_changed_diagram_shows_both_versions(self):
        page = self.open_compare()
        pair = page.locator("#revision-rendered .md-pair")
        page.wait_for_selector("#revision-rendered .md-pair .md-diagram > svg", state="attached", timeout=10000)
        labels = pair.locator(".md-diagram > svg").all_text_contents()
        self.assertEqual(len(labels), 2)
        self.assertIn("배포", labels[0])
        self.assertIn("승인", labels[1])
        page.locator("#revision-rendered .md-source").click()
        self.assertTrue(page.locator("#revision-rendered pre code").is_visible())
