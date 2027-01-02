"""What the viewer gives a person who works by keyboard alone or listens to a screen reader (docs/handbook/viewer.md §설명과
접근성): the focus that stays where it was, and the words that are said once and are true.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_screen_reader.py
"""

import json
import unittest

from limn.viewer.tests.test_viewer_search import FiveDocsBase, SearchBase, build_dir, put_build, search_pdf

from helpers import add_pin
from helpers_access import ALICE_ACTOR
from helpers_browser import BrowserBase, settle, until

WIDE = {"viewport": {"width": 1440, "height": 900}}


class ScreenReaderBase(BrowserBase):
    """The browser base with a build that a test runs by hand, and an ear on the live regions."""

    def build(self, page, **state):
        """Answer the page's /api/build with `state` from now on."""
        self.state = {"seq": 0, "elapsed_s": 0, **state}
        if not getattr(self, "held", False):
            self.held = True
            page.route(
                "**/api/build?*",
                lambda route: route.fulfill(
                    status=200, headers={"content-type": "application/json"}, body=json.dumps(self.state)
                ),
            )
            page.route(
                "**/api/rebuild?*",
                lambda route: route.fulfill(
                    status=202, headers={"content-type": "application/json"}, body=json.dumps({"state": "running"})
                ),
            )

    def listen(self, page):
        """Keep every text a live region takes from now on in window.HEARD."""
        page.evaluate(
            """() => {
              window.HEARD = [];
              for (const region of document.querySelectorAll('[aria-live],[role=status],[role=alert]'))
                new MutationObserver(() => region.textContent.trim() && HEARD.push(region.textContent.trim()))
                  .observe(region, {childList: true, characterData: true, subtree: true});
            }"""
        )

    def heard(self, page):
        """What the live regions said since listen()."""
        return page.evaluate("HEARD")


class RebuildByKeyboard(ScreenReaderBase):
    """[PDF 재빌드] pressed with Enter on the desktop."""

    def test_the_rebuild_button_keeps_the_focus_while_the_build_runs(self):
        """The pressed button holds the focus from the press to the end of the build, says that it cannot be pressed
        meanwhile (aria-disabled), sends no second rebuild, and is free again when the build ends."""
        page = self.open(0, **WIDE)
        self.build(page, state="running", phase="latex")
        asked = []
        page.on("request", lambda request: "/api/rebuild" in request.url and asked.append(request.url))
        page.focus("#btn-rebuild")
        page.keyboard.press("Enter")
        page.wait_for_function("!document.querySelector('#build-chip').hidden")
        button = "document.querySelector('#btn-rebuild')"
        self.assertTrue(page.evaluate("document.activeElement===" + button))
        self.assertEqual(page.evaluate(button + ".getAttribute('aria-disabled')"), "true")
        page.keyboard.press("Enter")
        self.build(page, state="ok", unchanged=True)
        page.wait_for_function("document.querySelector('#build-chip').hidden")
        self.assertEqual(len(asked), 1)
        self.assertTrue(page.evaluate("document.activeElement===" + button))
        self.assertNotEqual(page.evaluate(button + ".getAttribute('aria-disabled')"), "true")

    def test_a_rebuild_is_said_when_it_starts(self):
        """The desktop's build chip is no live region, so the start of a build this tab asked for is said once, however
        often the build is looked at, in the screen's language; a build someone else started says nothing."""
        for lang, words in (("ko", "재빌드 중"), ("en", "Rebuilding…")):
            with self.subTest(lang=lang):
                self.held = False
                page = self.open(0, lang=lang, **WIDE)
                self.build(page, state="running", phase="latex")
                self.listen(page)
                page.evaluate("pollBuild()")
                self.assertNotIn(words, self.heard(page))
                self.build(page, state="ok")
                page.evaluate("pollBuild()")
                self.build(page, state="running", phase="latex")
                page.focus("#btn-rebuild")
                page.keyboard.press("Enter")
                page.wait_for_function("HEARD.length>0")
                page.evaluate("pollBuild().then(()=>pollBuild())")
                self.assertEqual(self.heard(page).count(words), 1)


# A page with a heading, a paragraph of two lines with a word broken at the line's end, a table row, a contents line, and four links.
WORDS = [
    (72, 740, [("F1", "2 Methods")]),
    (72, 700, [("F1", "The load follows from the steps of Figure 1 and from the work of Kim [4] on occu-")]),
    (72, 686, [("F1", "pancy.")]),
    (72, 640, [("F1", "Room")]),
    (300, 640, [("F1", "3.5")]),
    (72, 600, [("F1", "Sensors . . . . . . . . 4")]),
]
LINKS = {
    1: [
        ("254 696 301 712", 2, 72, 700),
        ("437 696 446 712", 2, 72, 500),
        ("442 696 443 712", 2, 72, 450),
        ("72 500 120 520", 2, 72, 400),
    ]
}


class PageForAListener(SearchBase):
    """A page of the PDF as a screen reader finds it. A drawn page is a canvas, which holds no words."""

    def pages(self, lang="ko"):
        """The viewer on pages of text, once the words of the first are there."""
        pdf = search_pdf([WORDS, WORDS[1:], WORDS[1:]], outline=[("Methods", 1)], links=LINKS)
        self.pages_dir = put_build(self.doc, build_dir(self.doc).name, pdf, 3)
        page = self.view(lang=lang)
        until(page, "() => !!document.querySelector('#p1 .pg-text [role=heading]')")
        settle(page)
        return page

    def read(self, page):
        """The first page's paragraphs in the browser's accessibility tree: role, heading level and words."""
        session = page.context.new_cdp_session(page)
        nodes = {node["nodeId"]: node for node in session.send("Accessibility.getFullAXTree")["nodes"]}
        first = next(node for node in nodes.values() if node.get("name", {}).get("value") == "1쪽")

        def under(node):
            """`node` and all that is under it, in reading order."""
            yield node
            for child in node.get("childIds", ()):
                yield from under(nodes[child])

        return [
            (
                node["role"]["value"],
                next((kept["value"]["value"] for kept in node.get("properties", ()) if kept["name"] == "level"), None),
                "".join(
                    part["name"]["value"] for part in under(node) if part.get("role", {}).get("value") == "StaticText"
                ),
            )
            for node in under(first)
            if node.get("role", {}).get("value") in ("heading", "paragraph")
        ]

    def test_a_drawn_page_is_read_as_paragraphs_with_its_headings(self):
        """The words come in reading order: the outline's section as a heading of its level, a broken paragraph and a
        broken word whole, a table's row together, no dots before a contents page's number. They take no room, are none of the browser's find's,
        and stay once the canvas goes."""
        page = self.pages()
        words = [
            ("heading", 2, "2 Methods"),
            (
                "paragraph",
                None,
                "The load follows from the steps of Figure 1 and from the work of Kim [4] on occupancy.",
            ),
            ("paragraph", None, "Room 3.5"),
            ("paragraph", None, "Sensors 4"),
        ]
        self.assertEqual(self.read(page), words)
        box = page.locator("#p1 .pg-text").bounding_box()
        self.assertLessEqual(box["width"] * box["height"], 1)
        self.assertFalse(page.evaluate("window.find('occupancy')"), "the browser's find took words nobody sees")
        page.evaluate("releaseAllVectorPages()")
        self.assertEqual(self.read(page), words)

    def test_a_drawn_page_keeps_its_name(self):
        """The page is a group named by its number, for the image that had the name is hidden under the canvas."""
        for lang, name in (("ko", "1쪽"), ("en", "p. 1")):
            with self.subTest(lang=lang):
                page = self.pages(lang)
                self.assertTrue(page.evaluate("document.querySelector('#p1').classList.contains('drawn')"))
                self.assertEqual(page.get_by_role("group", name=name, exact=True).get_attribute("id"), "p1")

    def test_a_link_of_the_pdf_is_named_by_the_words_under_it(self):
        """Each of a page's links says what it stands on, in the screen's language; one narrower than
        a letter says the word there, and one on no words keeps the general name."""
        for lang, names in (
            ("ko", ["Figure 1 참조 미리보기", "4 참조 미리보기", "4 참조 미리보기", "참조 미리보기"]),
            (
                "en",
                ["Reference preview: Figure 1", "Reference preview: 4", "Reference preview: 4", "Reference preview"],
            ),
        ):
            with self.subTest(lang=lang):
                page = self.pages(lang)
                links = page.locator("#p1 .pdf-ref")
                self.assertEqual(links.evaluate_all("all=>all.map(link=>link.getAttribute('aria-label'))"), names)


class PageOutline(SearchBase):
    """What a listener jumps by: the page's regions and headings, and the pins on the page."""

    def test_the_page_has_one_main_part_a_named_panel_and_the_documents_name_as_its_heading(self):
        """Document and pin panel are landmarks, and the first heading is the manuscript; the help's headings step down
        one level at a time."""
        page = self.view(lang="en")
        self.assertEqual(page.get_by_role("main").get_attribute("id"), "main")
        self.assertEqual(page.get_by_role("complementary", name="Pin panel").get_attribute("id"), "right")
        self.assertEqual(page.get_by_role("heading", level=1).all_text_contents(), ["main.tex"])
        page.keyboard.press("?")
        page.wait_for_selector("#help[open]")
        self.assertEqual(page.locator("#help").get_by_role("heading", level=4).count(), 0)
        self.assertGreater(page.locator("#help").get_by_role("heading", level=3).count(), 3)

    def test_a_pins_badge_says_the_pins_state_and_lines(self):
        """The colour of a badge tells an open pin from one that waits for review; its name says it, with the lines, and
        that the pin is a question."""
        where = {"file": str(self.main), "page": 1, "frac": [0.1, 0.2, 0.4, 0.03], "note": "Shorten"}
        first = add_pin({**where, "lo": 5, "hi": 7}, ALICE_ACTOR).record["id"]
        second = add_pin({**where, "lo": 9, "hi": 9, "kind_req": "question"}, ALICE_ACTOR).record["id"]
        page = self.view()
        until(page, "() => document.querySelectorAll('.mark-jump').length === 2")
        names = page.locator(".mark-jump").evaluate_all("all=>all.map(badge=>badge.getAttribute('aria-label'))")
        self.assertEqual(
            sorted(names),
            ["핀 #%d 카드로 이동 · 열림 · L5-L7" % first, "핀 #%d 카드로 이동 · 열림 · 질문 · L9" % second],
        )


class SaidWhenAKeyDoesIt(FiveDocsBase):
    """Shortcuts whose effect is only seen: the focus stays where it was, so the change is said, once."""

    def heard(self, page, *keys):
        """What the polite region says after `keys`."""
        page.evaluate("document.querySelector('#sr-news').textContent=''")
        for key in keys:
            page.keyboard.press(key)
        until(page, "() => !!document.querySelector('#sr-news').textContent")
        return page.text_content("#sr-news")

    def test_a_document_opened_by_a_key_is_named(self):
        """Alt+2 opens the second document and leaves the focus on the page: its name is said."""
        page = self.view()
        self.assertEqual(self.heard(page, "Alt+2"), "%s 문서를 열었습니다" % self.docs[1].name)

    def test_the_panel_and_the_zoom_say_what_became_of_them(self):
        """Ctrl+backslash closes and opens the pin panel, and Ctrl with minus, plus and 0 change the PDF's zoom."""
        page = self.view(lang="en")
        self.assertEqual(self.heard(page, "Control+Backslash"), "Pin panel collapsed")
        self.assertEqual(self.heard(page, "Control+Backslash"), "Pin panel opened")
        self.assertRegex(self.heard(page, "Control+Minus"), r"^PDF zoom \d+%$")


class PeopleToCall(SearchBase):
    """The list of people an '@' opens: the focus stays in the note, so the note has to say which row is chosen."""

    def test_the_note_points_at_the_person_the_arrow_keys_chose(self):
        """The note names the open list and its chosen row, follows ArrowDown, and forgets both when the list closes."""
        where = {"file": str(self.main), "page": 1, "lo": 5, "hi": 7, "note": "Shorten"}
        for name in ("Bob Park", "Bora Lee"):
            login = name.split()[0].lower() + "@example.com"
            add_pin(where, {"login": login, "name": name})
        page = self.view()
        until(page, "() => PEOPLE.length > 1")
        page.evaluate("document.querySelector('#list .b-edit').click()")
        note = page.locator("#list .edit textarea").first
        note.focus()
        note.press_sequentially(" @bo")
        page.wait_for_selector("#mention-pop:not([hidden])")
        pointed = (
            "() => {const field=document.activeElement, row=document.getElementById(field.getAttribute('aria-activedescendant'));"
            " return [field.getAttribute('aria-controls'), row && row.getAttribute('aria-selected'), row && row.innerText];}"
        )
        first = page.evaluate(pointed)
        self.assertEqual(first[:2], ["mention-pop", "true"])
        page.keyboard.press("ArrowDown")
        second = page.evaluate(pointed)
        self.assertEqual(second[:2], ["mention-pop", "true"])
        self.assertEqual(
            {name for name in ("Bob", "Bora") for row in (first, second) if name in row[2]}, {"Bob", "Bora"}
        )
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate(pointed), [None, None, None])


if __name__ == "__main__":
    unittest.main()
