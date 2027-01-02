"""A reference's card in the reader's hands (docs/handbook/viewer.md §PDF 참조 미리보기, 카드의 크기와 자리).

A card by a link shows one figure, table, equation or cited entry. Pulling its corner makes the picture larger or smaller
with the card, its title bar moves it, and two fingers or Ctrl+wheel zoom the picture under them. The manuscript behind
keeps its place and its scale. The rules of the sizes have their examples in tools/tests/card_size.test.mjs.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_reference_cards.py
"""

from limn.viewer.tests.test_viewer_printed_references import CITING, FIGURE, FRAME, PrintedPages, body
from limn.viewer.tests.test_viewer_search import DESKTOP, PHONES

from helpers_browser import settle, touch_drag, touch_line, until

PHONE = PHONES["phone 390x844"]
# A table too wide for a phone at a size that can be read.
WIDE = [
    *body(740, 2),
    (210, 660, [("F1", "Table 1: Errors of the two models")]),
    *[(x, 630 - 18 * i, [("F1", "%d.%d" % (i, x // 100))]) for i in range(4) for x in range(80, 530, 60)],
    *body(520),
]
WIDE_RULES = "72 646 m 540 646 l S 72 566 m 540 566 l S"
# The card's box, its window on the picture, the picture, how dense its canvas is on the screen, and whether a side of the
# picture is cut.
CARD = """panel => {
  const box = element => {const {x, y, width, height} = element.getBoundingClientRect(); return {x, y, width, height};};
  const crop = panel.querySelector('.ref-crop'), paper = crop.querySelector('.ref-page'),
    canvas = paper.querySelector('canvas');
  return {card: box(panel), window: box(crop), picture: box(paper),
    density: canvas.width / box(paper).width / devicePixelRatio,
    across: crop.scrollWidth > crop.clientWidth, down: crop.scrollHeight > crop.clientHeight};}"""
# The manuscript behind: its scale, its place, and whether anything was picked.
BEHIND = "() => [PAGE_SCALE, document.querySelector('#left').scrollTop, !!COMPOSE.current, visualViewport.scale]"


class CardInHand(PrintedPages):
    """Moving, sizing and zooming the card of a figure, a table and an equation."""

    def card(self, name, dev=DESKTOP, *, table=WIDE, press=True):
        """The page and the open card of the reference with this name; the card has come to rest. Without a press the
        mouse only rests on the reference."""
        page = self.open(dev, pages=(CITING, FIGURE, table), drawings={2: FRAME[2], 3: WIDE_RULES})
        link = page.get_by_role("button", name=name).first
        if dev.get("has_touch"):
            link.tap()
        elif press:
            link.click()
        else:
            link.hover()
        panel = page.locator(".ref-preview.ref-card")
        panel.locator("canvas").wait_for()
        settle(page)
        return page, panel

    def pull(self, page, panel, selector, by_x, by_y):
        """Drag a part of the card by so many px, with a finger where the page has touch; the card's sizes after it."""
        box = panel.locator(selector).bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        if page.evaluate("navigator.maxTouchPoints > 0"):
            touch_drag(page.context.new_cdp_session(page), touch_line(x, y, x + by_x, y + by_y))
        else:
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + by_x, y + by_y, steps=6)
            page.mouse.up()
        settle(page)
        return panel.evaluate(CARD)

    def shows_all(self, got):
        """The window shows the picture from edge to edge: nothing cut, no paper of the card beside it."""
        self.assertFalse(got["across"] or got["down"], got)
        for side in ("width", "height"):
            self.assertAlmostEqual(got["window"][side], got["picture"][side], delta=2)

    def inside(self, page, got):
        """The card stands within the manuscript's uncovered area."""
        area, card = page.locator("#left").bounding_box(), got["card"]
        self.assertGreaterEqual(card["x"], area["x"] - 1)
        self.assertGreaterEqual(card["y"], area["y"] - 1)
        self.assertLessEqual(card["x"] + card["width"], area["x"] + area["width"] + 1)
        self.assertLessEqual(card["y"] + card["height"], area["y"] + area["height"] + 1)

    def test_a_pulled_corner_makes_the_figure_larger_and_smaller_with_its_card(self):
        """The figure fills the card at every size, drawn as sharp as the screen; the page behind stays as it was."""
        page, panel = self.card("그림 1 미리보기")
        behind = page.evaluate(BEHIND)
        opened = panel.evaluate(CARD)
        self.shows_all(opened)
        larger = self.pull(page, panel, ".ref-resize", 150, 0)
        self.shows_all(larger)
        self.assertAlmostEqual(larger["picture"]["width"], opened["picture"]["width"] + 150, delta=3)
        self.assertAlmostEqual(
            larger["picture"]["height"] / larger["picture"]["width"],
            opened["picture"]["height"] / opened["picture"]["width"],
            delta=0.01,
        )
        until(
            page,
            "() => {const c = document.querySelector('.ref-card canvas');"
            " return c.width >= 0.8 * devicePixelRatio * c.getBoundingClientRect().width;}",
        )
        smaller = self.pull(page, panel, ".ref-resize", -220, 0)
        self.shows_all(smaller)
        self.assertAlmostEqual(smaller["picture"]["width"], larger["picture"]["width"] - 220, delta=3)
        self.assertEqual(page.evaluate(BEHIND), behind)

    def test_on_a_phone_a_pull_down_enlarges_a_table_that_is_as_wide_as_the_screen(self):
        """There is no more room across, so the letters grow and the table scrolls inside its card."""
        page, panel = self.card("표 1 미리보기", PHONE)
        behind = page.evaluate(BEHIND)
        opened = panel.evaluate(CARD)
        larger = self.pull(page, panel, ".ref-resize", 0, 120)
        self.assertGreater(larger["picture"]["width"], 1.5 * opened["picture"]["width"])
        self.assertAlmostEqual(larger["window"]["height"], larger["picture"]["height"], delta=2)
        self.assertAlmostEqual(larger["card"]["width"], opened["card"]["width"], delta=1)
        self.assertTrue(larger["across"] and not larger["down"], larger)
        self.inside(page, larger)
        page.get_by_role("button", name="전체 보기").tap()
        settle(page)
        self.shows_all(panel.evaluate(CARD))
        self.assertEqual(page.evaluate(BEHIND), behind)

    def test_the_title_bar_moves_the_card_and_it_stays_where_it_was_put(self):
        """A new size leaves its corner where the reader put it, and no pull takes it off the manuscript."""
        for name, dev, by_x, by_y in (("그림 1", DESKTOP, 70, 40), ("표 1", PHONE, 0, -50)):
            with self.subTest(name, width=dev["viewport"]["width"]):
                page, panel = self.card(name + " 미리보기", dev)
                opened = panel.evaluate(CARD)
                moved = self.pull(page, panel, ".ref-head > span", by_x, by_y)
                self.assertAlmostEqual(moved["card"]["x"], opened["card"]["x"] + by_x, delta=1)
                self.assertAlmostEqual(moved["card"]["y"], opened["card"]["y"] + by_y, delta=1)
                self.assertEqual(moved["picture"]["width"], opened["picture"]["width"])
                if name == "표 1":  # its button sizes it too, before any pull
                    page.get_by_role("button", name="전체 보기").tap()
                    settle(page)
                    whole = panel.evaluate(CARD)
                    self.assertAlmostEqual(whole["card"]["y"], moved["card"]["y"], delta=1)
                    page.get_by_role("button", name="확대").tap()
                    settle(page)
                smaller = self.pull(page, panel, ".ref-resize", -40, -30)
                self.assertLess(smaller["picture"]["width"], moved["picture"]["width"])
                for side in ("x", "y"):
                    self.assertAlmostEqual(smaller["card"][side], moved["card"][side], delta=1)
                self.inside(page, self.pull(page, panel, ".ref-head > span", 2000, 2000))

    def test_a_pull_past_the_edge_moves_the_card_back_and_a_return_brings_it_again(self):
        """An equation near the edge still grows: its card makes room to the left and above. Pulled back to where the
        pull began, the card is what it was."""
        page, panel = self.card("식 (1) 미리보기")
        near = self.pull(page, panel, ".ref-head > span", 2000, 2000)
        grip = panel.locator(".ref-resize").bounding_box()
        x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 200, y + 40, steps=6)
        settle(page)
        larger = panel.evaluate(CARD)
        self.shows_all(larger)
        self.assertGreater(larger["picture"]["width"], near["picture"]["width"] + 150)
        self.inside(page, larger)
        page.mouse.move(x, y, steps=6)
        page.mouse.up()
        settle(page)
        back = panel.evaluate(CARD)["card"]
        for side, value in near["card"].items():
            self.assertAlmostEqual(back[side], value, delta=1)

    def test_the_arrow_keys_move_the_card_and_with_shift_size_it(self):
        """On the focused title bar, as in the page preview."""
        page, panel = self.card("그림 1 미리보기")
        opened = panel.evaluate(CARD)
        panel.locator(".ref-head").focus()
        page.keyboard.press("ArrowRight")
        settle(page)
        self.assertAlmostEqual(panel.evaluate(CARD)["card"]["x"], opened["card"]["x"] + 16, delta=1)
        page.keyboard.press("Shift+ArrowRight")
        settle(page)
        larger = panel.evaluate(CARD)
        self.assertAlmostEqual(larger["picture"]["width"], opened["picture"]["width"] + 16, delta=2)
        self.shows_all(larger)

    def test_two_fingers_on_the_card_zoom_its_picture_and_not_the_manuscript(self):
        """The point between the fingers stays between them, and what the fingers do is no pick."""
        page, panel = self.card("표 1 미리보기", PHONE)
        behind = page.evaluate(BEHIND)
        opened = panel.evaluate(CARD)
        window = opened["window"]
        x, y = window["x"] + 100, window["y"] + window["height"] / 2
        cdp = page.context.new_cdp_session(page)
        for kind, apart in (
            ("touchStart", 40),
            *(("touchMove", apart) for apart in (50, 60, 70, 80)),
            ("touchEnd", None),
        ):
            fingers = [] if apart is None else [{"id": 0, "x": x - apart, "y": y}, {"id": 1, "x": x + apart, "y": y}]
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": fingers})
        settle(page)
        larger = panel.evaluate(CARD)
        self.assertAlmostEqual(larger["picture"]["width"] / opened["picture"]["width"], 2, delta=0.05)
        held = [(x - got["picture"]["x"]) / got["picture"]["width"] for got in (opened, larger)]
        self.assertAlmostEqual(*held, delta=0.01)
        self.assertEqual(page.evaluate(BEHIND), behind)

    def test_ctrl_and_the_wheel_zoom_the_picture_and_not_the_manuscript(self):
        """A trackpad's pinch reaches the page as this wheel; the wheel alone changes no size."""
        page, panel = self.card("그림 1 미리보기")
        behind = page.evaluate(BEHIND)
        opened = panel.evaluate(CARD)
        box = opened["window"]
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.wheel(0, -100)
        settle(page)
        self.assertEqual(panel.evaluate(CARD)["picture"], opened["picture"])
        page.keyboard.down("Control")
        page.mouse.wheel(0, -100)
        page.keyboard.up("Control")
        settle(page)
        larger = panel.evaluate(CARD)["picture"]["width"]
        self.assertAlmostEqual(larger / opened["picture"]["width"], 1.2, delta=0.02)  # a notch zooms as a page does
        self.assertEqual(page.evaluate(BEHIND), behind)

    def test_a_card_that_shrinks_stays_under_the_pointer_and_open(self):
        """The card moves after the pointer it would shrink away from. The next turn of the wheel would zoom the
        manuscript otherwise, and a card opened by a resting mouse would close."""
        page, panel = self.card("그림 1 미리보기", press=False)
        behind = page.evaluate(BEHIND)
        opened = panel.evaluate(CARD)
        x = opened["window"]["x"] + opened["window"]["width"] - 4
        y = opened["window"]["y"] + opened["window"]["height"] - 4
        page.mouse.move(x, y)
        page.keyboard.down("Control")
        for _ in range(4):
            page.mouse.wheel(0, 100)
            settle(page)
        page.keyboard.up("Control")
        page.wait_for_timeout(500)  # longer than a card waits for the pointer to come back
        self.assertEqual(panel.count(), 1)
        got = panel.evaluate(CARD)
        self.assertLess(got["picture"]["width"], 0.7 * opened["picture"]["width"])
        card = got["card"]
        self.assertTrue(card["x"] < x < card["x"] + card["width"] and card["y"] < y < card["y"] + card["height"], got)
        self.assertEqual(page.evaluate(BEHIND), behind)

    def test_ctrl_and_the_wheel_over_the_title_bar_zoom_the_picture_too(self):
        """The title bar and the edge belong to the card: the manuscript under them keeps its scale."""
        page, panel = self.card("그림 1 미리보기")
        behind = page.evaluate(BEHIND)
        opened = panel.evaluate(CARD)
        page.mouse.move(opened["card"]["x"] + 30, opened["card"]["y"] + 12)
        page.keyboard.down("Control")
        page.mouse.wheel(0, -100)
        page.keyboard.up("Control")
        settle(page)
        self.assertAlmostEqual(
            panel.evaluate(CARD)["picture"]["width"] / opened["picture"]["width"],
            1.2,
            delta=0.02,
        )
        self.assertEqual(page.evaluate(BEHIND), behind)

    def test_the_focus_stays_on_the_card_when_its_button_goes(self):
        """The whole picture can be read, so [전체 보기] has nothing left to do and leaves; the keyboard stays there."""
        page, panel = self.card("표 1 미리보기")
        head = panel.locator(".ref-head")
        head.focus()
        for _ in range(20):
            page.keyboard.press("Shift+ArrowDown")
        page.get_by_role("button", name="전체 보기").focus()
        page.keyboard.press("Enter")
        page.get_by_role("button", name="전체 보기").wait_for(state="hidden")
        self.assertTrue(head.evaluate("e => e === document.activeElement"))
        page.keyboard.press("Escape")
        panel.wait_for(state="detached")
