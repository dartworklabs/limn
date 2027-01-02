"""Reading locations follow source edits independently of a pin's stored line range."""

from limn.viewer.tests.test_viewer_markdown import MarkdownBase
from limn.viewer.tests.test_viewer_text import TextBase

from helpers import add_pin, jreq, ps
from helpers_access import ALICE, actor
from helpers_authority import post_authority


class MarkdownTracking(MarkdownBase):
    """Review and archive navigation uses the current rendered column."""

    def reviewed(self, lo, hi, **extra):
        """Create a pin as the reader and close it as the agent before editing the source."""
        author = actor(ALICE)
        ps.APP.people_directory.record(author)
        pin = add_pin({"doc": "nt", "file": str(self.md), "lo": lo, "hi": hi, "note": "Check", **extra}, author).record[
            "id"
        ]
        code, _, body = self.talk(jreq("POST", f"/api/pins/{pin}/close", {"reply": "Done"}))
        self.assertEqual(code, 200, body)
        return pin

    def test_review_tracks_a_quote_through_a_rewrapped_paragraph(self):
        """A distinctive selection survives markup, a soft break and unrelated edits."""
        self.write("Prior **independent** weather station readings today.")
        pin = self.reviewed(1, 1, kind="lines", scope="raw", quote="independent weather station")
        self.write("Unrelated page.\n\nCurrent **independent**\nweather station records.")
        page = self.open_md()
        self.assertEqual(
            page.evaluate("""() => Array.from(CSS.highlights.get('limn-md-review') || [],
                r => [r.startContainer.parentElement.closest('[data-line]').dataset.line,
                      r.endContainer.parentElement.closest('[data-line]').dataset.line])"""),
            [["3", "4"]],
        )
        self.assertEqual(page.locator(f'#md .md-badge[data-id="{pin}"]').count(), 1)
        self.assertEqual(page.evaluate("REVIEW_ALL[0].lo"), 1)

    def test_edited_prose_has_a_unique_context_after_a_move(self):
        self.write("We photographed the coastal weather station during a summer storm.")
        self.reviewed(1, 1, kind="lines", scope="raw", quote="coastal weather station")
        self.write("Other findings.\n\nThey photographed the coastal research station during a spring storm.")
        page = self.open_md()
        self.assertEqual(page.evaluate("nearbySentence(REVIEW_ALL[0])"), {"lo": 3, "hi": 3, "context": True})
        self.assertEqual(page.evaluate("REVIEW_ALL[0].lo"), 1)

    def test_closed_diagram_and_edited_image_keep_their_own_positions(self):
        """Resolve a moved diagram by its body and an image by the unchanged destination."""
        diagram = "```mermaid\nflowchart LR\nA[Station] --> B[Archive]\n```"
        self.write(diagram + "\n\n![Old caption](weather-map.png)")
        chart = self.reviewed(1, 4, scope="block", kind="md:code", quote="flowchart LR A[Station] --> B[Archive]")
        picture = self.reviewed(6, 6, scope="block", kind="md:paragraph")
        self.write(
            "```mermaid\nflowchart LR\nZ --> X\n```\n\nElsewhere.\n\n" + diagram + "\n\n![New caption](weather-map.png)"
        )
        page = self.open_md()
        # The first diagram can be the only match while the second worker is still rendering.
        page.locator("#md pre[data-lo='8'] .md-diagram").wait_for(timeout=8000)
        page.evaluate("id => jumpPin(id)", chart)
        self.assertEqual(page.locator("#md pre.md-flash").get_attribute("data-lo"), "8")
        page.evaluate("id => jumpPin(id)", picture)
        self.assertTrue(page.locator("#md [data-line='13'].md-flash").count())

    def test_duplicate_and_deleted_lines_do_not_jump_to_old_coordinates(self):
        """No surviving location is preferable to flashing an unrelated paragraph."""
        self.write("A distinctive measurement\n\nAnother completely deleted item")
        repeat = self.reviewed(1, 1)
        deleted = self.reviewed(3, 3)
        self.write("Filler\n\nA distinctive measurement\n\nA distinctive measurement")
        page = self.open_md()
        for pin in (repeat, deleted):
            page.evaluate("id => jumpPin(id)", pin)
            self.assertEqual(page.locator("#md .md-flash, #md .md-badge").count(), 0)

    def test_completed_row_and_formula_open_at_their_current_source(self):
        """Confirmed pins have no persistent mark but their current lines can still flash."""
        self.write("| Name | Value |\n|---|---|\n| Weather station | 35 |\n\n$E = mc^2$")
        row, formula = self.reviewed(3, 3), self.reviewed(5, 5)
        store = ps.APP.pin_lifecycle.context().store
        for pin in (row, formula):
            ps.APP.pin_lifecycle.confirm_pin(pin, post_authority(store, actor(ALICE), "confirm", pin))
        self.write("Elsewhere.\n\n| Name | Value |\n|---|---|\n| Weather station | 35 |\n\n$E = mc^2$")
        page = self.open_md()
        page.evaluate("id => jumpPin(id)", row)
        self.assertEqual(page.locator("#md tr.md-flash").get_attribute("data-lo", timeout=2000), "5")
        page.evaluate("id => jumpPin(id)", formula)
        self.assertTrue(page.locator("#md [data-line='7'].md-flash").count())
        self.assertEqual(page.locator("#md .md-badge").count(), 0)


# How often the column is looked through as a whole while it scrolls forty frames, and the lines the reading spot names.
SCROLLED = """async () => {
  const column = document.querySelector('#md'), pane = document.querySelector('#left'), seen = new Set(); let looks = 0;
  for (const [owner, name] of [[Element.prototype, 'querySelectorAll'], [Document.prototype, 'querySelectorAll'],
                               [Document.prototype, 'querySelector']]) {
    const own = owner[name];
    owner[name] = function (selector) {
      if ((this === column || this === document) && /data-l|md-sel/.test(selector)) looks++;
      return own.call(this, selector);
    };
  }
  for (let i = 1; i <= 40; i++) {
    pane.scrollTop = i * 60;
    await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame);
    seen.add(MARKDOWN_VIEW.spot.line);
  }
  return [looks, seen.size];
}"""


class LongDocument(MarkdownBase):
    """A document of tens of thousands of elements is not looked through at each frame of a scroll: 14 ms of every frame
    on a desktop, four times that on a phone."""

    def test_a_scroll_reads_the_lines_of_the_document_once(self):
        """Forty frames follow the reading line down the document and look for its lines once at most."""
        self.write("\n\n".join("Paragraph %d of a long text." % i for i in range(300)))
        looks, lines = self.open_md().evaluate(SCROLLED)
        self.assertGreater(lines, 20)
        self.assertLessEqual(looks, 1)

    def test_a_line_that_is_added_taken_away_or_renumbered_is_seen_at_once(self):
        """The kept lines are those of the document as it stands, also for the code that has just changed it."""
        self.write("One.\n\nTwo.")
        lines = self.open_md().evaluate("""() => {
          const column = document.querySelector('#md'), out = [];
          const now = () => out.push(lineElements().filter(e => e.dataset.line).map(e => e.dataset.line).join(' '));
          now(); const added = document.createElement('p'); added.dataset.line = '7'; column.append(added); now();
          added.dataset.line = '8'; now(); column.removeChild(added); now(); return out; }""")
        self.assertEqual(lines, ["1 3", "1 3 7", "1 3 8", "1 3"])


class TextTracking(TextBase):
    """Source code and prose use the same current-line lookup."""

    def test_open_function_follows_inserted_lines(self):
        """The original end anchor follows an insertion within the range."""
        pin = self.add(1, 5)
        self.write("# Intro\n\n" + self.TEXT.replace("    return True", "    # extra line\n    return True"))
        page = self.open_tx(1)
        page.evaluate("id => jumpPin(id)", pin)
        self.assertEqual(
            page.locator("#md .md-flash").evaluate_all("els=>els.map(el=>+el.dataset.line)"), list(range(3, 9))
        )
