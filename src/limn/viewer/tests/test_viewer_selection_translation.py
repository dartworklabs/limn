"""Translate a real PDF selection in Chromium through a controlled native Translator API boundary."""

import json
from urllib.parse import urlparse

from limn.runtime.documents import Doc
from limn.viewer.tests.test_viewer_search import PDF_READY, build_dir, gate_text, put_build, search_pdf

from helpers import add_pin, ps, records
from helpers_access import actor
from helpers_browser import VIEWPORTS, BrowserBase, booted, settle, touch_drag, touch_line
from helpers_live import PDF_WORDS, LiveBase

LINES = (
    "The station records water depth and wind speed every morning.",
    "The team compares measurements from the western and eastern banks.",
    "After reviewing the readings, they publish the complete record.",
    "Z",
)
PASSAGE = " ".join(LINES)
PIN_QUOTE = PASSAGE[:159] + "…"
TRANSLATION = "관측 기록 전체를 공개합니다. <em>마지막 표시</em>"
OPEN_TRANSLATION = "Translate to Korean"
CLOSE_TRANSLATION = "Close translation"
RESULT = ".selection-translation"
BASELINE_VIEWPORT = {"width": 1400, "height": 850}
PASSAGE_ENDPOINTS = ((75, 87), (76, 132))

TRANSLATOR = """settings => {
  const state = window.translationTest = {created: [], input: [], completed: 0};
  Object.defineProperty(window, 'Translator', { configurable: true, value: settings.missing ? undefined : {
    async availability() {
      return settings.availability;
    },
    async create({sourceLanguage, targetLanguage, monitor}) {
      state.created.push([sourceLanguage, targetLanguage]);
      if (settings.availability === 'downloadable') {
        const events = new EventTarget();
        monitor(events);
        events.dispatchEvent(new ProgressEvent('downloadprogress', {loaded: 0.5, total: 1}));
        await new Promise((resolve, reject) => { state.failPreparation = reject; });
      }
      return {
        async translate(input) {
          state.input.push(input);
          try {
            return await new Promise((resolve, reject) => {
              state.finish = resolve;
              state.fail = name => reject(new DOMException('Native translation error', name));
            });
          } finally {
            state.completed++;
          }
        },
        destroy() {},
      };
    },
  }});
}"""


def selection_pdf(pages=2):
    """Put a paragraph longer than the saved pin quote on the first page, followed by blank pages."""
    first = [(72, 700 - 15 * i, [("F1", line)]) for i, line in enumerate(LINES)]
    return search_pdf([first] + [[] for _ in range(pages - 1)])


def translator_script(*, availability="available", missing=False):
    """Start the browser-side test double with the selected language-pack availability."""
    settings = json.dumps({"availability": availability, "missing": missing})
    return f"({TRANSLATOR})({settings})"


class SelectionTranslation(BrowserBase):
    """Read translation from the selection UI while the note, quote and pin keep their existing contract."""

    def setUp(self):
        """Publish a real PDF whose first paragraph is longer than a saved pin quote."""
        super().setUp()
        self.pdf = selection_pdf()
        doc = ps.APP.docs[0]
        put_build(doc, build_dir(doc).name, self.pdf, 2)

    def view(self, *, availability="available", missing=False, lang="en"):
        """Install a controllable browser API before opening the PDF and wait until its text can be selected."""
        page = self.open(
            0, lang=lang, init=translator_script(availability=availability, missing=missing), viewport=BASELINE_VIEWPORT
        )
        page.set_default_timeout(4000)
        page.wait_for_function(PDF_READY)
        settle(page)
        return page

    def route(self, route):
        """Return the drag's real rectangle in the shared SyncTeX answer fixture."""
        request = route.request
        if urlparse(request.url).path == "/api/pick":
            body = request.post_data_json
            left, right = sorted((body["x0"], body["x1"]))
            top, bottom = sorted((body["y0"], body["y1"]))
            self.PICK = {"frac": [left / 612, top / 792, (right - left) / 612, (bottom - top) / 792]}
        return super().route(route)

    def drag(self, page, *, mode="text", reverse=False, wait_for_idle=True, wait_for_text=True, panel=False):
        """Drag across the paragraph or blank area and wait for the popover or the requested panel."""
        box = page.locator("#p1").bounding_box()
        endpoints = {"text": PASSAGE_ENDPOINTS, "area": ((60, 75), (525, 143)), "blank": ((60, 166), (425, 200))}
        start, finish = endpoints[mode]

        def point(x, y):
            """Convert PDF top-left coordinates to where the browser receives the pointer."""
            return (box["x"] + box["width"] * x / 612, box["y"] + box["height"] * y / 792)

        if reverse:
            start, finish = finish, start
        page.mouse.move(*point(*start))
        if mode == "text" and wait_for_text:
            page.wait_for_function(
                "([x,y]) => getComputedStyle(document.elementFromPoint(x,y)).cursor === 'text'", arg=point(*start)
            )
        page.mouse.down()
        page.mouse.move(*point(*finish), steps=12)
        page.mouse.up()
        editor = page.locator("#composer" if panel else "#sel-pop")
        editor.wait_for()
        if wait_for_idle:
            settle(page)
        return editor

    def unmapped_drag(self, page, *, mode="text", wait_for_text=True):
        """Send this drag to the real pick handler with no SyncTeX map and wait for its source refusal."""
        from playwright.sync_api import expect

        page.route("**/api/pick*", self.forward, times=1)
        with page.expect_response("**/api/pick*") as pick:
            panel = self.drag(page, mode=mode, wait_for_text=wait_for_text, wait_for_idle=False, panel=True)
        self.assertEqual((pick.value.status, pick.value.json()["reason"]), (200, "no_source_here"))
        expect(panel.locator("#c-err")).to_be_visible()
        expect(panel.locator("#c-err")).to_contain_text("Couldn't trace the source at that spot.")
        return panel

    def test_unmapped_drag_translates_without_making_the_note_saveable(self):
        """An online refusal still permits reading the full PDF passage without creating a pin or changing the note."""
        from playwright.sync_api import expect

        page = self.view()
        panel = self.unmapped_drag(page)
        note = "Check the measurement."
        page.locator("#note").fill(note)
        requests = []
        page.on("request", lambda request: requests.append(urlparse(request.url).path))
        translate = panel.get_by_role("button", name=OPEN_TRANSLATION, exact=True)
        expect(translate).to_be_visible()
        self.assertEqual(page.evaluate("translationTest.input"), [])
        translate.click()
        expect(panel.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        result = panel.locator(RESULT)
        expect(result).to_have_text(TRANSLATION)
        expect(result).to_be_visible()
        box = result.bounding_box()
        self.assertLessEqual(box["y"] + box["height"], page.locator("#note").bounding_box()["y"])
        page.locator("#btn-save").click()
        settle(page)
        expect(panel.locator("#c-err")).to_be_visible()
        expect(panel.locator("#c-err")).to_contain_text("Couldn't trace the source at that spot.")
        expect(page.locator("#note")).to_have_value(note)
        self.assertNotIn("/api/pin", requests)
        self.assertEqual(records(ps.APP.snapshot_pins()), [])
        self.assertEqual(page.evaluate("offAll()"), [])

    def test_unmapped_drag_waits_for_text_and_drops_a_stale_translation(self):
        """A late PDF or glyph read unlocks translation, but cancellation or a new drag discards its result."""
        from playwright.sync_api import expect

        for delay_pdf in (False, True):
            with self.subTest(delay_pdf=delay_pdf):
                if delay_pdf:
                    page, held = self.png_view()
                else:
                    page = self.view()
                    gate_text(page)
                panel = self.unmapped_drag(page, wait_for_text=False)
                translate = panel.get_by_role("button", name=OPEN_TRANSLATION, exact=True)
                expect(translate).to_be_hidden()
                if delay_pdf:
                    self.forward(held)
                else:
                    page.evaluate("__text.all()")
                expect(translate).to_be_visible()
                translate.click()
                expect(panel.locator(RESULT)).to_have_text("Translating…")
                self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
                if delay_pdf:
                    page.keyboard.press("Escape")
                    expect(panel).to_be_hidden()
                self.unmapped_drag(page, mode="blank")
                page.evaluate("text => translationTest.finish(text)", TRANSLATION)
                page.wait_for_function("translationTest.completed === 1")
                settle(page)
                expect(translate).to_be_hidden()
                expect(panel.locator(RESULT)).to_be_hidden()

    def test_first_drag_translates_after_text_timeout_without_changing_the_server_quote(self):
        """Changing the pin to a question while glyphs load keeps the passage and the server's quote."""
        from playwright.sync_api import expect

        page = self.view()
        gate_text(page)
        popover = self.drag(page, wait_for_text=False, wait_for_idle=False)
        quote = page.locator("#c-quote .q-t")
        expect(quote).to_have_text("Line 5")
        note = "Check the instrument before publication."
        popover.get_by_role("textbox").fill(note)
        question = popover.get_by_role("button", name="Question", exact=True)
        question.click()
        translate = popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True)
        expect(translate).to_be_hidden()
        page.evaluate("__text.all()")
        translate.click()
        expect(popover.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        expect(popover.locator(RESULT)).to_have_text(TRANSLATION)
        expect(popover.get_by_role("textbox")).to_have_value(note)
        expect(question).to_have_attribute("aria-pressed", "true")
        expect(quote).to_have_text("Line 5")
        popover.get_by_role("button", name="Details", exact=True).click()
        with page.expect_response(lambda response: urlparse(response.url).path == "/api/pin"):
            page.locator("#btn-save").click()
        [saved] = records(ps.APP.snapshot_pins())
        self.assertEqual((saved["note"], saved["quote"], saved["kind_req"]), (note, "Line 5", "question"))

    def test_short_touch_popover_keeps_actions_reachable_with_long_translation(self):
        """A late passage in a short touch viewport scrolls within the note popover and leaves its actions reachable."""
        from playwright.sync_api import expect

        page = self.open(
            0,
            lang="en",
            init=translator_script(),
            viewport={"width": 568, "height": 320},
            is_mobile=True,
            has_touch=True,
        )
        page.set_default_timeout(4000)
        page.wait_for_function(PDF_READY)
        gate_text(page)
        select = page.locator("#btn-select")
        select.tap()
        expect(select).to_have_attribute("aria-pressed", "true")
        paper = page.locator("#p1").bounding_box()
        points = [
            (paper["x"] + paper["width"] * x / 612, paper["y"] + paper["height"] * y / 792)
            for x, y in PASSAGE_ENDPOINTS
        ]
        touch = page.context.new_cdp_session(page)
        touch_drag(touch, touch_line(*points[0], *points[1]))

        popover = page.locator("#sel-pop")
        translate = popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True)
        # The server quote appears after the bounded PDF text read gives up. Keep the glyphs held until then.
        expect(page.locator("#c-quote .q-t")).to_have_text("Line 5")
        page.wait_for_function("__text.held.has(1)")
        expect(translate).to_be_hidden()
        expect(page.locator("#pick-tools")).to_be_hidden()
        note = "Verify the published record."
        textbox = popover.get_by_role("textbox")
        textbox.fill(note)
        page.evaluate("__text.all()")

        def touch_point(control):
            """Find the control's center and verify a direct touch can reach it without scrolling the page."""
            hit = control.evaluate("""element => {
              const {x, y, width, height} = element.getBoundingClientRect();
              const center = [x + width / 2, y + height / 2];
              const label = element.getAttribute('data-act') || element.className;
              return {center, label, hit: element.contains(document.elementFromPoint(...center))};
            }""")
            self.assertTrue(hit["hit"], f"{hit['label']} is not tappable at {hit['center']}")
            return hit["center"]

        save = popover.get_by_role("button", name="Save pin", exact=True)
        details = popover.get_by_role("button", name="Details", exact=True)
        long_text = "\n".join(["관측 기록 전체를 공개합니다."] * 20)
        result = popover.locator(RESULT)

        def show_translation():
            """Tap the visible action and supply enough output to require scrolling."""
            page.touchscreen.tap(*touch_point(translate))
            expect(result).to_have_text("Translating…")
            page.evaluate("text => translationTest.finish(text)", long_text)
            expect(result).to_have_text(long_text)
            settle(page)

        expect(translate).to_be_visible()
        touch_point(save)
        show_translation()
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
        expect(page.locator("#pick-tools")).to_be_hidden()
        touch_point(save)
        touch_point(details)
        x, y = touch_point(result)
        touch_drag(touch, touch_line(x, y, x, y - 50))
        page.wait_for_function("element => element.scrollTop > 0", arg=result.element_handle())
        page.touchscreen.tap(*touch_point(popover.get_by_role("button", name=CLOSE_TRANSLATION, exact=True)))
        expect(result).to_be_hidden()
        expect(textbox).to_have_value(note)

        show_translation()
        page.touchscreen.tap(*touch_point(details))
        expect(popover).to_be_hidden()
        expect(page.locator("#note")).to_have_value(note)
        expect(page.locator("#composer").locator(RESULT)).to_have_text(long_text)

    def delayed_note(self, note, *, with_badge=False):
        """Open a resolved selection with a note while the PDF text layer is still loading."""
        from playwright.sync_api import expect

        page = self.view()
        gate_text(page)
        if with_badge:
            # Badge placement can read page text as soon as the mark appears. Gate that read too.
            pin = {"file": str(self.main), "page": 1, "lo": 12, "hi": 13, "frac": [0.6, 0.3, 0.2, 0.05]}
            add_pin({**pin, "note": "Earlier reading."}, actor(self.WHO))
            page.evaluate("loadPins()")
            page.locator(".mark button.mark-jump").wait_for()
        popover = self.drag(page, wait_for_text=False, wait_for_idle=False)
        expect(page.locator("#c-quote .q-t")).to_have_text("Line 5")
        popover.get_by_role("textbox").fill(note)
        popover.get_by_role("button", name="Details", exact=True).click()
        expect(page.locator("#composer").get_by_role("button", name=OPEN_TRANSLATION)).to_be_hidden()
        return page

    def check_delayed_translation(self, page, note):
        """Translate the original paragraph without changing the restored note or the server quote."""
        from playwright.sync_api import expect

        panel = page.locator("#composer")
        expect(page.locator("#note")).to_have_value(note)
        expect(page.locator("#c-quote .q-t")).to_have_text("Line 5")
        translate = panel.get_by_role("button", name=OPEN_TRANSLATION, exact=True)
        expect(translate).to_be_visible()
        translate.click()
        expect(panel.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        expect(panel.locator(RESULT)).to_have_text(TRANSLATION)

    def png_view(self, resource="**/pdf?*"):
        """Hold one real resource on reload until the first PNG has loaded and the viewer accepts input."""
        page = self.view()
        held = []
        page.route(resource, lambda route: held.append(route), times=1)
        with page.expect_request(resource):
            page.reload(wait_until="domcontentloaded")
        page.wait_for_function(booted(0))
        page.wait_for_function("document.querySelector('#p1:not(.drawn) img')?.naturalWidth > 0")
        return page, held.pop()

    def test_drag_on_png_translates_when_the_pdf_opens_while_scrolled_away(self):
        """An early drag still translates on return without a second drag or a change to the note or quote."""
        from playwright.sync_api import expect

        doc = ps.APP.docs[0]
        put_build(doc, build_dir(doc).name, selection_pdf(5), 5)
        page, held = self.png_view()
        popover = self.drag(page, wait_for_text=False, wait_for_idle=False)
        expect(page.locator("#c-quote .q-t")).to_have_text("Line 5")
        note = "Compare the banks."
        popover.get_by_role("textbox").fill(note)
        expect(popover.get_by_role("button", name=OPEN_TRANSLATION)).to_be_hidden()
        popover.get_by_role("button", name="Details", exact=True).click()
        page.locator("#p5").scroll_into_view_if_needed()
        self.forward(held)
        page.locator("#p5.drawn").wait_for()
        expect(page.locator("#p1 canvas")).to_have_count(0)
        page.locator("#p1").scroll_into_view_if_needed()
        page.locator("#p1.drawn").wait_for()
        self.check_delayed_translation(page, note)

    def test_cancelled_png_drag_only_translates_after_undo_when_pdf_library_loads(self):
        """A cancelled drag made before the library loads stays closed until Undo restores that same draft."""
        from playwright.sync_api import expect

        page, held = self.png_view("**/vendor/pdfjs/pdf.min.mjs?*")
        popover = self.drag(page, wait_for_text=False, wait_for_idle=False)
        expect(page.locator("#c-quote .q-t")).to_have_text("Line 5")
        note = "Confirm the station."
        popover.get_by_role("textbox").fill(note)
        page.keyboard.press("Escape")
        expect(page.locator("#composer")).to_be_hidden()
        self.forward(held)
        page.locator("#p1.drawn").wait_for()
        expect(page.locator('[data-act="translate-selection"]:not([hidden])')).to_have_count(0)
        expect(page.locator("#composer")).to_be_hidden()
        page.locator("#status").get_by_role("button", name="Undo", exact=True).click()
        self.check_delayed_translation(page, note)

    def test_offline_png_drag_translates_when_the_pdf_arrives_without_replacing_the_empty_quote(self):
        """An offline note can use the delayed PDF for translation without filling in its saved quote."""
        from playwright.sync_api import expect

        page, held = self.png_view()
        page.context.set_offline(True)
        page.wait_for_function("!navigator.onLine")
        box = self.drag(page, wait_for_text=False, wait_for_idle=False)
        expect(page.locator("#c-page")).to_have_text("Offline")
        note = "Check the wind speed."
        box.get_by_role("textbox").fill(note)
        self.forward(held)
        page.locator("#p1.drawn").wait_for()
        translate = box.get_by_role("button", name=OPEN_TRANSLATION, exact=True)
        expect(translate).to_be_visible()
        translate.click()
        expect(box.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        expect(box.locator(RESULT)).to_have_text(TRANSLATION)
        expect(box.get_by_role("textbox")).to_have_value(note)
        self.assertEqual(page.evaluate("COMPOSE.current.quote"), "")
        self.assertEqual(page.evaluate("offAll()"), [])

    def test_cancelling_a_badge_move_keeps_the_pending_passage(self):
        """Relocating another pin leaves the draft's original drag available for translation."""
        note = "Check the station name."
        page = self.delayed_note(note, with_badge=True)
        badge = page.locator(".mark button.mark-jump")
        badge.drag_to(page.locator("#p1"), target_position={"x": 240, "y": 410})
        page.locator("#banner [data-act=rp-apply]").wait_for()
        page.locator("#banner").get_by_role("button", name="Cancel", exact=True).click()
        page.evaluate("__text.all()")
        self.check_delayed_translation(page, note)

    def test_undo_restores_the_passage_whether_pdf_text_arrives_before_or_after_undo(self):
        """A discarded note must stay closed until Undo, then translate its original drag in either order."""
        from playwright.sync_api import expect

        note = "Confirm this reading."
        for before_undo in (True, False):
            with self.subTest(before_undo=before_undo):
                page = self.delayed_note(note)
                page.keyboard.press("Escape")
                panel = page.locator("#composer")
                expect(panel).to_be_hidden()
                if before_undo:
                    page.evaluate("__text.all()")
                    # A text cursor over the paragraph confirms that the original read has completed.
                    paper = page.locator("#p1").bounding_box()
                    x, y = PASSAGE_ENDPOINTS[0]
                    page.mouse.move(paper["x"] + paper["width"] * x / 612, paper["y"] + paper["height"] * y / 792)
                    page.locator("#p1.text-hit").wait_for()
                    expect(panel).to_be_hidden()
                    expect(page.locator('[data-act="translate-selection"]:not([hidden])')).to_have_count(0)
                page.locator("#status").get_by_role("button", name="Undo", exact=True).click()
                expect(panel).to_be_visible()
                if not before_undo:
                    page.evaluate("__text.all()")
                self.check_delayed_translation(page, note)

    def test_long_pdf_selection_translates_locally_without_altering_the_draft_or_pin(self):
        """An explicit click translates the entire en→ko passage, and the result remains plain, unsaved text."""
        from playwright.sync_api import expect

        page = self.view()
        popover = self.drag(page)
        expect(page.locator("#c-quote .q-t")).to_have_text(PIN_QUOTE)
        note = "Check the station coordinates."
        popover.get_by_role("textbox").fill(note)
        settle(page)
        calls = "[translationTest.created, translationTest.input]"
        self.assertEqual(page.evaluate(calls), [[], []])
        requests = []
        page.on("request", lambda request: requests.append((request.url, request.post_data or "")))

        popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        expect(popover.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate(calls), [[["en", "ko"]], [PASSAGE]])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        result = popover.locator(RESULT)
        expect(result).to_have_text(TRANSLATION)
        expect(result.locator("em")).to_have_count(0)
        expect(popover.get_by_role("textbox")).to_have_value(note)
        self.assertEqual(records(ps.APP.snapshot_pins()), [])
        self.assertFalse([url for url, body in requests if urlparse(url).netloc != "viewer.test" or LINES[2] in body])
        stored = page.evaluate("JSON.stringify({...localStorage, ...sessionStorage})")
        self.assertNotIn(LINES[2], stored)
        self.assertNotIn(TRANSLATION, stored)

        popover.get_by_role("button", name="Details", exact=True).click()
        expect(popover).to_be_hidden()
        panel_result = page.locator("#composer").locator(RESULT)
        expect(panel_result).to_have_text(TRANSLATION)
        expect(panel_result).to_have_attribute("lang", "ko")
        actual, minimum = panel_result.evaluate("""element => {
          const {lineHeight, paddingTop, paddingBottom} = getComputedStyle(element);
          return [element.clientHeight, parseFloat(lineHeight) + parseFloat(paddingTop) + parseFloat(paddingBottom)];
        }""")
        self.assertGreaterEqual(actual + 0.5, minimum, "The panel must show a whole line of translated text.")
        expect(page.locator("#note")).to_have_value(note)
        expect(page.locator("#c-quote .q-t")).to_have_text(PIN_QUOTE)
        with page.expect_response(lambda response: urlparse(response.url).path == "/api/pin") as saving:
            page.locator("#btn-save").click()
        self.assertEqual(saving.value.status, 200)
        [saved] = records(ps.APP.snapshot_pins())
        self.assertEqual((saved["note"], saved["quote"]), (note, PIN_QUOTE))
        self.assertNotIn(TRANSLATION, json.dumps(saved, ensure_ascii=False))

    def test_unavailable_translation_preserves_the_selection_and_note(self):
        """Missing API or unsupported language pair leaves the pin composer usable and does not create a model."""
        for missing in (True, False):
            with self.subTest(missing=missing):
                page = self.view(availability="unavailable", missing=missing)
                popover = self.drag(page)
                self.assertTrue(popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).is_hidden())
                popover.get_by_role("textbox").fill("Draft on an unsupported browser.")
                popover.get_by_role("button", name="Details", exact=True).click()
                self.assertEqual(page.locator("#note").input_value(), "Draft on an unsupported browser.")
                self.assertEqual(page.locator("#c-quote .q-t").text_content(), PIN_QUOTE)
                self.assertEqual(page.evaluate("translationTest.created"), [])

    def test_area_selection_without_pdf_text_does_not_offer_translation(self):
        """A blank paper area is still selectable for a pin and has no translation action."""
        page = self.view()
        popover = self.drag(page, mode="blank")
        self.assertTrue(popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).is_hidden())
        self.assertEqual(page.evaluate("[translationTest.created, translationTest.input]"), [[], []])

    def test_model_download_failure_keeps_the_selection_open_in_korean(self):
        """A model download starts on click and reports progress and failure in the viewer's language."""
        from playwright.sync_api import expect

        page = self.view(availability="downloadable", lang="ko")
        popover = self.drag(page)
        note = "측정 위치를 적어 주세요."
        popover.get_by_role("textbox").fill(note)
        self.assertEqual(page.evaluate("translationTest.created"), [])
        popover.get_by_role("button", name="한국어로 번역", exact=True).click()
        expect(popover.locator(RESULT)).to_have_text("언어 팩 다운로드 중…")
        page.evaluate("translationTest.failPreparation(new DOMException('Download failed', 'NetworkError'))")
        expect(popover.locator(RESULT)).to_have_text("번역기를 준비하지 못했습니다.")
        expect(popover.get_by_role("textbox")).to_have_value(note)
        self.assertEqual(page.evaluate("translationTest.input"), [])

    def test_panel_reports_translation_failure_without_truncating_an_area(self):
        """The panel sends a whole containing area, and gives a shorter-selection hint only for quota errors."""
        from playwright.sync_api import expect

        for error, message in (
            ("QuotaExceededError", "Select a shorter passage."),
            ("OperationError", "Could not translate the selection."),
        ):
            with self.subTest(error=error):
                page = self.view()
                popover = self.drag(page, mode="area")
                popover.get_by_role("button", name="Details", exact=True).click()
                panel = page.locator("#composer")
                panel.locator('[data-pick-mode="inside"]').click()
                panel.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
                expect(panel.locator(RESULT)).to_have_text("Translating…")
                self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
                page.evaluate("name => translationTest.fail(name)", error)
                expect(panel.locator(RESULT)).to_have_text(message)
                panel.get_by_role("button", name=CLOSE_TRANSLATION, exact=True).click()
                expect(panel.locator(RESULT)).to_be_hidden()

    def add_other_document(self, pdf, build):
        """Register a second manuscript with its own PDF and a possibly overlapping build name."""
        first, config = ps.APP.docs[0], ps.APP.C
        other_file = self.main.with_name("other.tex")
        other_file.write_text(self.main.read_text(encoding="utf-8"), encoding="utf-8")
        other = Doc("other", "Other manuscript", "tex", config.src, other_file, paths=config.paths)
        ps.APP.set_docs([first, other])
        self.addCleanup(ps.APP.set_docs, None)
        put_build(other, build, pdf, 2)

    def test_switch_discards_a_translation_made_while_waiting_for_metadata(self):
        """A drag on the departing PDF must not leave a translation or offer that passage on arrival."""
        from playwright.sync_api import expect

        other_pdf = search_pdf([[(72, 700, [("F1", "This manuscript has different words.")])], []])
        metadata = "**/api/meta?doc=other"
        held = []
        for build in (build_dir(ps.APP.docs[0]).name, "pages-20260925110000"):
            with self.subTest(build=build):
                self.add_other_document(other_pdf, build)
                page = self.view()
                page.route(metadata, lambda route: held.append(route), times=1)
                with page.expect_request(metadata):
                    page.locator("#doc-links").get_by_role("button", name="Other manuscript").click()
                popover = self.drag(page, wait_for_idle=False)
                popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
                expect(popover.locator(RESULT)).to_have_text("Translating…")
                page.evaluate("text => translationTest.finish(text)", TRANSLATION)
                expect(popover.locator(RESULT)).to_have_text(TRANSLATION)

                self.forward(held.pop())
                expect(page.locator("#doc-links [aria-current=page]")).to_contain_text("Other manuscript")
                page.wait_for_function(PDF_READY)
                settle(page)
                expect(page.locator(RESULT)).to_have_text(["", ""])
                expect(page.locator('[data-act="translate-selection"]:not([hidden])')).to_have_count(0)
                expect(page.locator("#composer")).to_be_hidden()

    def test_switching_document_discards_a_late_translation(self):
        """An earlier document's response cannot populate the new document's active selection."""
        from playwright.sync_api import expect

        self.add_other_document(self.pdf, build_dir(ps.APP.docs[0]).name)
        page = self.view()
        popover = self.drag(page)
        popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        expect(popover.locator(RESULT)).to_have_text("Translating…")
        page.locator("#doc-links").get_by_role("button", name="Other manuscript").click()
        expect(page.locator("#doc-links [aria-current=page]")).to_contain_text("Other manuscript")
        expect(popover).to_be_hidden()
        page.wait_for_function(PDF_READY)
        popover = self.drag(page, reverse=True)
        expect(popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True)).to_be_visible()
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        page.wait_for_function("translationTest.completed === 1")
        settle(page)
        expect(popover.locator(RESULT)).to_be_hidden()
        popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        expect(popover.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE, PASSAGE])
        page.evaluate("translationTest.finish('다른 문서의 번역입니다.')")
        expect(popover.locator(RESULT)).to_have_text("다른 문서의 번역입니다.")

    def test_replacing_pdf_build_discards_a_late_translation(self):
        """A new PDF build clears the old translation even while the draft note remains in the composer."""
        from playwright.sync_api import expect

        page = self.view()
        popover = self.drag(page)
        note = "Check this reading in the next build."
        popover.get_by_role("textbox").fill(note)
        popover.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        expect(popover.locator(RESULT)).to_have_text("Translating…")
        build = put_build(ps.APP.docs[0], "pages-20260925110000", self.pdf, 2)
        page.evaluate("refreshDoc()")
        page.wait_for_function(f"META.pages_build === '{build.name}' && ({PDF_READY})")
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        page.wait_for_function("translationTest.completed === 1")
        settle(page)
        expect(popover.locator(RESULT)).to_be_hidden()
        expect(page.locator("#composer").locator(RESULT)).to_be_hidden()
        expect(page.locator("#note")).to_have_value(note)


class OfflineSelectionTranslation(LiveBase):
    """An already opened PDF and a ready browser language pack remain usable when the connection drops."""

    def test_first_offline_drag_translates_when_pdf_text_arrives_after_the_quote(self):
        """An offline note changed to a question before the first glyph read still translates the whole drag."""
        from playwright.sync_api import expect

        put_build(self.doc, build_dir(self.doc).name, selection_pdf(), 2)
        tab = self.open_live("/?lang=en", init=translator_script(), viewport=BASELINE_VIEWPORT)
        page = tab.page
        page.set_default_timeout(4000)
        tab.wait_for(PDF_READY)
        tab.cut_off()
        tab.wait_for("!navigator.onLine")
        gate_text(page)
        (left, top), (right, bottom) = PASSAGE_ENDPOINTS
        paper = page.locator("#p1").bounding_box()
        page.mouse.move(paper["x"] + paper["width"] * left / 612, paper["y"] + paper["height"] * top / 792)
        page.wait_for_function("__text.held.has(1)")
        # Allow the rectangular pin quote through while the drag's glyphs are still pending.
        page.evaluate("__text.free = true")
        tab.drag((left / 612, top / 792, right / 612, bottom / 792))
        selection = tab.composer()
        self.assertTrue(selection["offline"])
        self.assertTrue(selection["quote"])
        note = "Keep the original measurement."
        page.locator("#sel-pop").get_by_role("textbox").fill(note)
        page.click("#sel-pop [data-act=pop-more]")  # the kind is chosen in the panel, where the note goes on
        panel = page.locator("#composer")
        question = panel.get_by_role("radio", name="Question", exact=True)
        question.click()
        page.evaluate("__text.open(1)")
        panel.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        expect(panel.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("translationTest.input"), [PASSAGE])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        expect(panel.locator(RESULT)).to_have_text(TRANSLATION)
        expect(page.locator("#note")).to_have_value(note)
        expect(question).to_be_checked()
        self.assertEqual(tab.composer(), selection)
        self.assertEqual(tab.queued(), 0)
        page.locator("#btn-save").click()
        expect(panel).to_be_hidden()
        [saved] = tab.queue()
        self.assertEqual((saved["note"], saved["quote"], saved["kind_req"]), (note, selection["quote"], "question"))

    def test_new_pdf_drag_translates_offline_and_only_save_queues_a_pin(self):
        """Translate a fresh offline drag and queue only its usual source and note when the reader presses Save."""
        from playwright.sync_api import expect

        build = put_build(self.doc, build_dir(self.doc).name, selection_pdf(), 2)
        tab = self.open_live("/?lang=en", init=translator_script(), viewport=BASELINE_VIEWPORT)
        page = tab.page
        page.set_default_timeout(4000)
        tab.wait_for(PDF_READY)
        (left, top), (right, bottom) = PASSAGE_ENDPOINTS
        paper = page.locator("#p1").bounding_box()
        page.mouse.move(paper["x"] + paper["width"] * left / 612, paper["y"] + paper["height"] * top / 792)
        page.locator("#p1.text-hit").wait_for()
        tab.cut_off()
        tab.wait_for("!navigator.onLine")

        tab.drag((left / 612, top / 792, right / 612, bottom / 792))
        selection = tab.composer()
        self.assertTrue(selection["offline"])
        self.assertTrue(selection["quote"])
        box = page.locator("#sel-pop")
        note = "Review the measurements when back online."
        box.get_by_role("textbox").fill(note)
        box.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        expect(box.locator(RESULT)).to_have_text("Translating…")
        self.assertEqual(page.evaluate("[translationTest.created, translationTest.input]"), [[["en", "ko"]], [PASSAGE]])
        page.evaluate("text => translationTest.finish(text)", TRANSLATION)
        expect(box.locator(RESULT)).to_have_text(TRANSLATION)
        expect(box.get_by_role("textbox")).to_have_value(note)
        self.assertEqual(tab.queued(), 0)

        box.locator("[data-act=pop-save]").click()
        expect(box).to_be_hidden()
        [saved] = tab.queue()
        self.assertEqual(
            (saved["note"], saved["quote"], saved["page"], saved["build"]), (note, selection["quote"], 1, build.name)
        )
        self.assertNotIn(TRANSLATION, json.dumps(saved, ensure_ascii=False))
        self.assertEqual(self.pins(), [])

        tab.drag((60 / 612, 166 / 792, 425 / 612, 200 / 792))
        self.assertEqual(tab.composer()["quote"], "")
        expect(box).to_be_visible()
        expect(box.get_by_role("button", name=OPEN_TRANSLATION, exact=True)).to_be_hidden()

    def test_pdf_tap_over_words_offers_the_paragraph_it_picked_for_offline_translation(self):
        """A selection-mode tap on a printed paragraph picks all of it, as a drag over it does: the quote is its words,
        and they can be translated with the connection gone."""
        from playwright.sync_api import expect

        tab = self.open_live("/?lang=en", init=translator_script(), **VIEWPORTS["phone 390x844"])
        page = tab.page
        page.set_default_timeout(4000)
        tab.cut_off()
        tab.wait_for("!navigator.onLine")
        page.tap("#btn-select")
        expect(page.locator("#btn-select")).to_have_attribute("aria-pressed", "true")
        paper = page.locator("#p1").bounding_box()
        page.touchscreen.tap(paper["x"] + paper["width"] * 110 / 612, paper["y"] + paper["height"] * 80 / 792)
        self.assertEqual(tab.composer()["quote"], PDF_WORDS)
        page.get_by_role("button", name=OPEN_TRANSLATION, exact=True).click()
        page.wait_for_function("translationTest.input.length>0")
        self.assertEqual(page.evaluate("translationTest.input"), [PDF_WORDS])
