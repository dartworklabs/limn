"""The note popover by the selection box (issue #192, variant A).

When a mouse drag ends, a popover anchors under the dashed box with the selection modes, the location, a note field,
[자세히], [질문] and [핀 저장] (docs/handbook/viewer.md §패널 정리 '선택 상자 곁 메모'). While it is open it holds the only note
field on the screen (ADR-0078): the panel keeps showing the pin list. The text is the composer's note - one value both
ways - and [핀 저장] and Cmd/Ctrl+Enter take the existing save path, so the chip with its 6 s undo follows unchanged.
[자세히] hands over to the full composer in the panel. Esc and a short click off the box cancel the selection as before; a
press on the popover is a press inside the box. The popover flips above the box when there is no room below, shifts left
at the right edge, stays in the part of the PDF area nothing covers (never over the select mode's bar or the panel), and
stays at the edge when the selection scrolls away.

Typing '@' in its field offers the @-list of the composer's note (docs/handbook/viewer.md §@태그), beside the field and
clear of its action row (in a short window cut to the room it has, and scrolling); a pick writes '@name ' there and
keeps the hint on the composer's note, the one model of that text, so the panel's preview line and assignee row and a
save from the popover carry it, and a pick in the panel's note shows in the popover's field. The list follows the
caret: off the '@word' it was drawn for, it closes and Enter picks nothing.

- ``PopoverLogic`` runs the pure placement (popPlace, and mentionRoom for the @-list by the field) under node.
- ``SelectionPopover`` drives the real viewer in Chromium.
- ``PopoverMentions`` drives the @-list in the popover's field and in the panel's note in Chromium.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_selection_popover.py
"""

import json
import shutil
import unittest
from urllib.parse import urlparse

from limn.viewer.tests.test_viewer_search import PDF_READY, build_dir, put_build
from limn.viewer.tests.test_viewer_selection_translation import PASSAGE_ENDPOINTS, selection_pdf, translator_script

from helpers import add_pin, extract_js_fn, ps, records, run_node
from helpers_access import ALICE, BOB, CAROL, actor
from helpers_browser import BrowserBase, caret_to_start, fonts_ready, line_to_end, nothing_follows, settle

DESK = {"viewport": {"width": 1400, "height": 850}}
MOUSE_MID = {"viewport": {"width": 1000, "height": 800}}
PHONE = {"viewport": {"width": 384, "height": 832}, "is_mobile": True, "has_touch": True}
NO_SELECTION = "COMPOSE.current===null&&COMPOSE.box===null&&document.querySelector('#composer').hidden"
# The popover, the box, the free PDF area and the things it must not cover, as drawn.
GEOMETRY = """() => {const r = e => {if (!e || !e.getClientRects().length) return null; const b = e.getBoundingClientRect();
    return {left: b.left, top: b.top, right: b.right, bottom: b.bottom, width: b.width, height: b.height};};
  const q = s => document.querySelector(s), pop = q('#sel-pop');
  const shown = !!pop && !pop.hidden && getComputedStyle(pop).visibility !== 'hidden';
  return {pop: shown ? r(pop) : null, box: r(COMPOSE.box), left: r(q('#left')), area: r(q('#sel-mode')), bar: r(q('#sel-bar')),
    right: r(q('#right')), save: r(q('#c-actions')), side: pop ? pop.dataset.side || null : null,
    loc: pop ? (pop.querySelector('.sp-loc') || {}).textContent || '' : '', focus: document.activeElement && document.activeElement.id,
    field: pop ? pop.querySelector('textarea').value : null, note: q('#note').value};}"""
# The popover's inner edges and the vertical centres of its text, for the 0.5px alignment check.
ALIGN = """() => {const p = document.querySelector('#sel-pop'), b = e => e.getBoundingClientRect();
  const ink = e => {const g = document.createRange(); g.selectNodeContents(e); return g.getBoundingClientRect();};
  const loc = p.querySelector('.sp-loc'), close = p.querySelector('[data-act=cancel]'), f = p.querySelector('textarea');
  const more = p.querySelector('[data-act=pop-more]'), save = p.querySelector('[data-act=pop-save]');
  const label = e => ink(e.querySelector('.lbl') || e);
  return {pop: b(p), modes: b(p.querySelector('#pick-tools')), loc: ink(loc), close: b(close), icon: b(close.querySelector('svg')), field: b(f), more: b(more), moreText: label(more),
    save: b(save), saveText: label(save), pad: parseFloat(getComputedStyle(p).paddingLeft)};}"""


def overlaps(a, b):
    """Whether rectangles a and b ({left, top, right, bottom}) share any area."""
    return a["left"] < b["right"] and b["left"] < a["right"] and a["top"] < b["bottom"] and b["top"] < a["bottom"]


class PopoverLogic(unittest.TestCase):
    """popPlace puts the popover below the box, above it when below has no room, and keeps it in the free area;
    mentionRoom puts the @-list by its field clear of the field and its action row, cut when no spot holds it whole."""

    def setUp(self):
        """The placement runs the served function under node."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def place(self, box, area, w=320, h=140):
        """popPlace for a box and an area given as [left, top, right, bottom]."""
        js = "\n".join(
            [
                extract_js_fn("popPlace"),
                "const R=a=>({left:a[0],top:a[1],right:a[2],bottom:a[3]});",
                "console.log(JSON.stringify(popPlace(R(%s),R(%s),%d,%d,8)));"
                % (json.dumps(box), json.dumps(area), w, h),
            ]
        )
        return json.loads(run_node(js))

    def test_below_the_box_with_its_left_edge(self):
        """Room below: 8px under the box, left edges aligned."""
        self.assertEqual(
            self.place([100, 100, 300, 140], [0, 0, 1000, 800]),
            {"left": 100, "top": 148, "side": "below", "shown": True},
        )

    def test_flips_above_when_below_has_no_room(self):
        """The box is 100px off the area's bottom: the popover goes 8px above it."""
        self.assertEqual(
            self.place([100, 600, 300, 700], [0, 0, 1000, 800]),
            {"left": 100, "top": 452, "side": "above", "shown": True},
        )

    def test_shifts_left_at_the_right_edge_and_never_past_the_left(self):
        """A box near the right edge pulls the popover left to stay 8px inside; a narrow area pins it to the left."""
        self.assertEqual(self.place([900, 100, 980, 140], [0, 0, 1000, 800])["left"], 672)
        self.assertEqual(self.place([900, 100, 980, 140], [200, 0, 400, 800])["left"], 208)

    def test_no_room_either_side_stays_inside_the_area_below(self):
        """A box taller than the area leaves no room above or below: the popover keeps inside the area, at its foot."""
        got = self.place([100, 20, 300, 790], [0, 0, 1000, 800])
        self.assertEqual((got["top"], got["side"]), (652, "below"))

    def test_a_box_off_the_area_leaves_the_popover_at_the_edge_it_went_over(self):
        """Scrolled off the free area, above it, below it or far to a side: the popover is whole inside it, by that edge,
        and says that its box is not in view."""
        for box, left, top in (
            ([100, -200, 300, -10], 100, 58),
            ([100, 810, 300, 900], 100, 652),
            ([100, 2000, 300, 2100], 100, 652),
            ([1400, 100, 1500, 140], 672, 148),
            ([-900, 100, -800, 140], 8, 148),
        ):
            with self.subTest(box=box):
                got = self.place(box, [0, 50, 1000, 800])
                self.assertEqual((got["left"], got["top"]), (left, top))
                self.assertEqual(got["shown"], box[3] > 50 and box[1] < 800)

    def span(self, pieces, area):
        """shownSpan for pieces and an area given as [left, top, right, bottom]; None when no piece is in the area."""
        js = "\n".join(
            [
                extract_js_fn("shownSpan"),
                "const R=a=>({left:a[0],top:a[1],right:a[2],bottom:a[3]});",
                "console.log(JSON.stringify(shownSpan(%s.map(R),R(%s))));" % (json.dumps(pieces), json.dumps(area)),
            ]
        )
        return json.loads(run_node(js))

    def test_it_stands_by_every_piece_in_view_and_none_out_of_it(self):
        """Issue #541: the range's first piece is above the area (the page before), two more are in it, one partly. The
        popover's anchor is the rectangle round the two in view, so it goes under them rather than hiding with the
        first piece; a piece of no size and one beside the area count for nothing."""
        area = [0, 80, 1000, 900]
        pieces = [[100, -300, 700, -200], [100, 150, 700, 400], [120, 420, 690, 950], [500, 500, 500, 600]]
        self.assertEqual(self.span(pieces, area), {"left": 100, "top": 150, "right": 700, "bottom": 950})
        self.assertEqual(self.span([[1100, 200, 1300, 300]], area), None)
        self.assertEqual(self.span(pieces[:1], area), None)
        got = self.place(pieces[1], area, h=138)
        self.assertEqual((got["top"], got["side"], got["shown"]), (408, "below", True))

    def test_the_span_holds_exactly_the_pieces_in_view_over_generated_selections(self):
        """For seeded random selections of one to five pieces round an area: the anchor is null exactly when no piece of
        some size shares the area; otherwise it holds every such piece, and each of its edges is an edge of one of
        them, so it is the smallest rectangle round them and reaches no piece outside the area."""
        js = "\n".join(
            [
                extract_js_fn("shownSpan"),
                r"""
            let seed = 541; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
            const n = v => Math.round(v), bad = [];
            for (let i = 0; i < 4000; i++) {
              const area = {left: n(rnd()*200), top: n(rnd()*200), right: n(600+rnd()*600), bottom: n(500+rnd()*500)};
              const pieces = Array.from({length: 1 + Math.floor(rnd()*5)}, () => {
                const left = n(-300+rnd()*1600), top = n(-600+rnd()*2000);
                return {left, top, right: left + n(rnd()*500), bottom: top + n(rnd()*300)};});
              const inView = pieces.filter(p => p.right > p.left && p.bottom > p.top && p.right > area.left
                && p.left < area.right && p.bottom > area.top && p.top < area.bottom);
              const got = shownSpan(pieces, area);
              if (!inView.length) { if (got !== null) bad.push(['not null', seed, got]); continue; }
              if (!got) { bad.push(['null', seed]); continue; }
              for (const p of inView) if (p.left < got.left || p.top < got.top || p.right > got.right || p.bottom > got.bottom)
                bad.push(['outside', seed, p, got]);
              for (const edge of ['left', 'top', 'right', 'bottom'])
                if (!inView.some(p => p[edge] === got[edge])) bad.push(['edge ' + edge, seed, got]);
            }
            console.log(JSON.stringify(bad.slice(0, 3)));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [])

    def test_a_list_too_tall_for_every_spot_is_cut_to_the_roomiest(self):
        """A 400px window, the field at 180-240 and [자세히][핀 저장] at 248-272, a 226px list: no spot holds it, and
        mentionTop's last resort (170) would cover the field and the whole row. The list goes above the field instead,
        cut to the 172px there. With the field near the top of a 380px window it goes below the row, cut to the 224px
        left; a list that fits takes mentionTop's spot, uncut."""
        js = "\n".join(
            [
                extract_js_fn("mentionRoom"),
                "const R=(t,b)=>({top:t,bottom:b});",
                "console.log(JSON.stringify([mentionRoom(R(180,240),R(248,272),226,0,400),"
                "mentionRoom(R(60,120),R(128,152),226,0,380),mentionRoom(R(300,360),R(368,396),48,0,800)]));",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [{"top": 4, "max": 172}, {"top": 156, "max": 224}, {"top": 248, "max": None}],
        )

    def test_the_list_is_mentiontops_when_it_fits_and_never_covers_the_field_or_the_row(self):
        """Over a grid of field places, list heights and window heights: when a spot holds the whole list, mentionRoom
        gives mentionTop's top, uncut; when none does, the cut list lies in the window, off the field and off its action
        row, and takes the most room any spot has."""
        js = "\n".join(
            [
                extract_js_fn("mentionTop"),
                extract_js_fn("mentionRoom"),
                r"""
            const bad=[];
            for(const bot of [300,400,520,850])for(let ft=8;ft<bot-100;ft+=13)for(const h of [40,120,226,240]){
              const r={top:ft,bottom:ft+56},g={top:ft+64,bottom:ft+88}; if(g.bottom>bot)continue;
              const got=mentionRoom(r,g,h,0,bot);
              const rooms=[g.top-r.bottom-4,r.top-8,bot-g.bottom-4],most=Math.floor(Math.max(...rooms));
              if(got.max===null){if(got.top!==mentionTop(r,g,h,0,bot))bad.push(['top',bot,ft,h,got]);continue;}
              const end=got.top+got.max;
              if(Math.max(...rooms)>=h||got.max!==Math.max(0,most))bad.push(['room',bot,ft,h,got]);
              if(got.top<0||end>bot||(got.top<r.bottom&&r.top<end)||(got.top<g.bottom&&g.top<end))bad.push(['covers',bot,ft,h,got]);}
            console.log(JSON.stringify(bad));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [])


# Holds the pick's answer back until window.releasePick() runs: the place of the selection is still being found.
HOLD_PICK = """() => {const whole = window.fetch; window.fetch = (...call) => String(call[0]).includes('/api/pick')
  ? new Promise(resolve => {window.releasePick = () => resolve(whole(...call));}) : whole(...call);}"""


class PopoverDrag:
    """Mouse drags on page 1 that open the popover, for the browser classes below (holds no test)."""

    @staticmethod
    def on_page(page, fx, fy, n=1):
        """The viewport point at fractions (fx, fy) of page n's box."""
        b = page.locator("#p%d" % n).bounding_box()
        return b["x"] + b["width"] * fx, b["y"] + b["height"] * fy

    def drag_on(self, page, fx0, fy0, fx1, fy1):
        """A mouse drag on page 1 between page fractions through the real pick path; waits for the resolved pick."""
        x0, y0 = self.on_page(page, fx0, fy0)
        x1, y1 = self.on_page(page, fx1, fy1)
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y1, steps=5)
        page.mouse.up()
        page.wait_for_function("COMPOSE.current&&COMPOSE.current.lo&&!COMPOSE.picking", timeout=8000)
        settle(page)
        return page.evaluate(GEOMETRY)


class SelectionPopover(PopoverDrag, BrowserBase):
    """The popover in the real viewer: shown for a mouse drag on desktop and mid, one note with the composer, the existing
    save path, the panel for the rest, and its place at the edges."""

    WHO = ALICE

    def test_the_location_says_what_was_picked_in_a_readers_words(self):
        """A figure, a table and an equation by those words, dragged lines as lines, a bibliography entry by its key, and
        an area by whether it holds any text; the lines the agent opens follow, an entry's file, and for a region nothing."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        said = """(change) => {Object.assign(COMPOSE.current, {levels: []}, change); drawSelectionPopover();
          return document.querySelector('#sel-pop .sp-loc').textContent.replace(/ main\\.tex L[\\d-L]+$/, ' +lines');}"""
        for change, words in (
            ({"scope": "env", "env": "figure*"}, "1쪽 · 그림 +lines"),
            ({"scope": "env2", "env": "tabular"}, "1쪽 · 표 +lines"),
            ({"scope": "env", "env": "align"}, "1쪽 · 식 +lines"),
            ({"scope": "raw", "env": None}, "1쪽 · 줄 +lines"),
            ({"via": "bib", "snippet": "    8  @article{Kim2024b,\n    9  }"}, "문헌 Kim2024b main.tex"),
            ({"kind": "region", "quote": "some words"}, "1쪽 · 영역 · 글자 포함"),
            ({"kind": "region", "quote": "", "n_chars": 0}, "1쪽 · 영역 · 글자 없음"),
        ):
            with self.subTest(words=words):
                self.assertEqual(page.evaluate(said, change), words)

    def test_a_citation_key_longer_than_the_line_ends_in_an_ellipsis(self):
        """In the 96 pixels a phone leaves beside the mode buttons, a key wider than the location is cut
        with an ellipsis inside the line, not in the middle of a letter, and the file wraps out of sight."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        cut = page.evaluate("""() => {
          const snippet = '    8  @article{lee2021heatingInKoreanApartments,\\n    9  }';
          Object.assign(COMPOSE.current, {levels: [], via: 'bib', snippet}); drawSelectionPopover();
          const loc = document.querySelector('#sel-pop .sp-loc'), key = loc.querySelector('.sp-key');
          Object.assign(loc.style, {flex: 'none', width: '96px'});
          const line = loc.getBoundingClientRect(), box = key.getBoundingClientRect(), file = loc.querySelector('.sp-src');
          return {
            inside: box.right <= line.right + 0.5,
            cut: key.scrollWidth > key.clientWidth,
            ends: getComputedStyle(key).textOverflow,
            file: file.getBoundingClientRect().top < line.bottom - 4,
          };
        }""")
        self.assertEqual(cut, {"inside": True, "cut": True, "ends": "ellipsis", "file": False})

    def test_only_the_file_and_lines_give_way_where_the_location_has_little_room(self):
        """Beside the three mode buttons on a phone the location's words just fit. They stay whole there; the file and its
        lines are cut, and leave altogether where only a piece of a letter would show."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        measure = """(room) => {
          const loc = document.querySelector('#sel-pop .sp-loc'), src = loc.querySelector('.sp-src');
          const words = document.createRange();
          words.setStart(loc, 0);
          words.setEndBefore(src);
          loc.style.flex = 'none';
          loc.style.width = Math.ceil(words.getBoundingClientRect().width) + room + 'px';
          const line = loc.getBoundingClientRect(), file = src.getBoundingClientRect();
          return {
            words: words.getBoundingClientRect().right <= line.right && loc.scrollWidth <= loc.clientWidth,
            cut: src.scrollWidth > src.clientWidth,
            shown: file.top < line.bottom - 4,
          };
        }"""
        self.assertEqual(page.evaluate(measure, 60), {"words": True, "cut": True, "shown": True})
        self.assertEqual({**page.evaluate(measure, 8), "cut": None}, {"words": True, "cut": None, "shown": False})

    def test_a_mouse_drag_opens_the_popover_under_the_box_with_the_location_and_the_focus(self):
        """Desktop: the popover sits 8px under the box with its left edge, reads the location, and takes the focus."""
        page = self.open(0, **DESK)
        g = self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        self.assertIsNotNone(g["pop"], "no popover")
        self.assertEqual(g["side"], "below")
        self.assertAlmostEqual(g["pop"]["top"], g["box"]["bottom"] + 8, delta=1)
        self.assertAlmostEqual(g["pop"]["left"], g["box"]["left"], delta=1)
        lines = "main.tex " + page.evaluate("lineRange(COMPOSE.current.lo,COMPOSE.current.hi)")
        self.assertEqual(g["loc"], "1쪽 · 문단 " + lines)
        self.assertEqual(page.locator("#sel-pop .sp-src").inner_text(), lines)
        self.assertEqual(page.evaluate("document.activeElement.closest('#sel-pop')!==null"), True)

    def test_the_floating_note_stands_off_the_page_without_a_frame(self):
        """The floating note stands off the paper with a shadow and has an uninterrupted rounded edge."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("theme=>setTheme(theme)", theme)
                style = page.locator("#sel-pop").evaluate(
                    """el=>{
                        const box=getComputedStyle(el), accent=getComputedStyle(el,'::before');
                        return {edge:box.borderWidth,shadow:box.boxShadow,
                            accent:accent.content};
                    }"""
                )
                self.assertEqual(style["edge"], "0px")
                self.assertNotEqual(style["shadow"], "none")
                self.assertEqual(style["accent"], "none")

    def test_the_note_is_one_value_with_the_composer_both_ways(self):
        """Typing in the popover writes the composer's note (and its draft); a change of the composer's note shows in the
        popover."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("문장을 나눠 주세요")
        self.assertEqual(page.evaluate(GEOMETRY)["note"], "문장을 나눠 주세요")
        page.evaluate(
            "() => {const n = document.querySelector('#note'); n.value = '다르게 고친 메모'; n.dispatchEvent(new Event('input'));}"
        )
        g = page.evaluate(GEOMETRY)
        self.assertEqual((g["field"], g["note"]), ("다르게 고친 메모", "다르게 고친 메모"))

    def test_the_popover_is_the_only_note_field_and_the_panel_keeps_the_pin_list(self):
        """While a note is written by the selection the panel shows the pins, with neither a second field nor a second save
        button; [자세히] turns the panel into the composer, and the end of the selection gives the list back."""
        add_pin({"file": str(self.main), "page": 1, "lo": 12, "hi": 12, "note": "읽을 핀"}, actor(ALICE))
        shown = """() => [...document.querySelectorAll('textarea,#btn-save,[data-act=pop-save]')].filter(e => e.checkVisibility()
          && getComputedStyle(e).visibility !== 'hidden').map(e => e.id || e.dataset.act || e.className)"""
        page = self.open(1, **DESK)
        card = page.locator("#pins .pin").first
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        self.assertEqual(sorted(page.evaluate(shown)), ["pop-save", "sp-note"])
        self.assertTrue(card.is_visible())
        page.click("#sel-pop [data-act=pop-more]")
        settle(page)
        self.assertEqual(sorted(page.evaluate(shown)), ["btn-save", "note"])
        page.keyboard.press("Escape")
        page.wait_for_function(NO_SELECTION, timeout=5000)
        self.assertEqual(page.evaluate(shown), [])
        self.assertTrue(card.is_visible())

    def test_it_stays_at_the_edge_when_the_selection_scrolls_away_and_comes_back_to_it(self):
        """Reading another page while writing: the field stays whole in the PDF area, keeps its focus and text, takes what
        is typed on, and stands by the selection again once that is back."""
        page = self.open(0, **DESK)
        before = self.drag_on(page, 0.3, 0.1, 0.6, 0.14)["pop"]
        page.keyboard.type("앞 ")
        for scroll, edge in ((1e6, "top"), (0, None)):
            page.evaluate("y => {document.querySelector('#left').scrollTop = y;}", scroll)
            settle(page)
            g = page.evaluate(GEOMETRY)
            self.assertIsNotNone(g["pop"], scroll)
            self.assertTrue(inside(g["pop"], g["area"]), g)
            page.keyboard.type("뒤")
            if edge:
                self.assertFalse(overlaps(g["box"], g["area"]))
                self.assertAlmostEqual(g["pop"]["top"], g["area"]["top"] + 8, delta=1)
        self.assertEqual(g["pop"], before)
        self.assertEqual(page.input_value("#sel-pop textarea"), "앞 뒤뒤")

    def test_question_turns_the_pin_into_a_question_and_keeps_the_caret_in_the_note(self):
        """[질문] is a toggle: pressed, the pin is saved as a question; pressed again, as a request. The mouse goes back to
        the note, the keyboard stays on the button."""
        for presses, kind in ((1, "question"), (2, "fix")):
            with self.subTest(presses=presses):
                page = self.open(0, **DESK)
                self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
                button = page.locator("#sel-pop").get_by_role("button", name="질문", exact=True)
                for n in range(presses):
                    button.click()
                    self.assertEqual(button.get_attribute("aria-pressed"), str(n % 2 == 0).lower())
                page.keyboard.type("표본이 몇인가요 %d" % presses)
                self.assertEqual(page.input_value("#sel-pop textarea"), "표본이 몇인가요 %d" % presses)
                page.keyboard.press("Control+Enter")
                page.wait_for_function(NO_SELECTION, timeout=5000)
                saved = [r for r in records(ps.APP.snapshot_pins()) if r.get("note") == "표본이 몇인가요 %d" % presses]
                self.assertEqual([r.get("kind_req") or "fix" for r in saved], [kind])
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        button = page.locator("#sel-pop").get_by_role("button", name="질문", exact=True)
        button.focus()
        page.keyboard.press("Space")
        self.assertEqual(button.get_attribute("aria-pressed"), "true")
        self.assertTrue(button.evaluate("b => b === document.activeElement"))

    def test_a_description_in_the_action_row_opens_under_it_clear_of_the_note(self):
        """The box that explains a button of the row stands under the button, not over the text being written."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        for act in ("pop-more", "pop-question", "pop-save"):
            with self.subTest(act=act):
                button = page.locator("#sel-pop [data-act=%s]" % act)
                button.hover()
                page.wait_for_selector("#tip:popover-open", timeout=5000)
                tip, row = page.locator("#tip").bounding_box(), button.bounding_box()
                self.assertGreaterEqual(tip["y"], row["y"] + row["height"])
                page.mouse.move(5, 5)
                page.wait_for_selector("#tip:popover-open", state="hidden", timeout=5000)

    def test_save_in_the_popover_saves_the_pin_with_the_chip_and_its_undo(self):
        """The pin is stored with the note, the popover goes with the selection, the mark's chip offers
        [되돌리기], and the undo drops the pin and brings the selection and note back."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("팝오버에서 저장")
        page.click("#sel-pop [data-act=pop-save]")
        page.wait_for_selector(".mark .nt-chip", timeout=8000)
        settle(page)
        saved = [r for r in records(ps.APP.snapshot_pins()) if r.get("note") == "팝오버에서 저장"]
        self.assertEqual(len(saved), 1)
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])
        self.assertTrue(page.evaluate(NO_SELECTION))
        page.locator(".mark .nt-chip [data-act=notice-act]").click()
        page.wait_for_function("!!COMPOSE.current", timeout=8000)
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#note').value"), "팝오버에서 저장")
        self.assertEqual([r for r in records(ps.APP.snapshot_pins()) if r.get("note") == "팝오버에서 저장"], [])

    def test_a_failed_save_from_the_popover_is_said_and_keeps_the_note(self):
        """The server refuses the save: the popover stays with the note, and the status line says so, since the panel shows
        the pin list. The next press saves the pin."""
        for name, device in (("desktop", DESK), ("mid", MOUSE_MID)):
            with self.subTest(device=name):
                page = self.open(0, **device)
                self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
                page.keyboard.type("단위를 적어 주세요")
                page.route("**/api/pin", lambda route: route.fulfill(status=429, json={"error": "잠시 뒤에"}), times=1)
                page.click("#sel-pop [data-act=pop-save]")
                page.wait_for_function("!COMPOSE.saving", timeout=5000)
                settle(page)
                self.assertIn("저장", page.locator("#status .st-tx").inner_text())
                self.assertEqual(page.input_value("#sel-pop textarea"), "단위를 적어 주세요")
                before = len(ps.APP.snapshot_pins())
                page.click("#sel-pop [data-act=pop-save]")
                page.wait_for_function(NO_SELECTION, timeout=5000)
                self.assertEqual(len(ps.APP.snapshot_pins()), before + 1)
                page.context.close()

    def test_the_servers_reason_for_a_failed_save_stays_until_the_save_or_the_note_ends(self):
        """A 500 that says why keeps its words on the status line: the answer that no pin came of it does not replace them
        with an unreachable server. The save that goes through ends the message, and so does giving the note up; the dot
        it put on the closed panel's button goes with it."""
        dotted = "document.body.classList.contains('dot-side')"
        for end in ("save", "discard"):
            with self.subTest(end=end):
                page = self.open(0, **DESK)
                page.evaluate("setSide(false)")
                settle(page)
                self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
                page.keyboard.type("이유를 남길 메모")
                page.route(
                    "**/api/pin",
                    lambda route: route.fulfill(status=500, json={"error": "디스크가 찼습니다"}),
                    times=1,
                )
                page.click("#sel-pop [data-act=pop-save]")
                page.wait_for_function("!COMPOSE.saving", timeout=8000)
                settle(page)
                self.assertIn("디스크가 찼습니다", page.locator("#status .st-tx").inner_text())
                self.assertTrue(page.evaluate(dotted))
                if end == "save":
                    page.click("#sel-pop [data-act=pop-save]")
                else:
                    page.locator("#sel-pop").get_by_role("button", name="선택 취소").click()
                page.wait_for_function(NO_SELECTION, timeout=8000)
                settle(page)
                self.assertFalse(page.evaluate("[...NOTICES.values()].some(notice => notice.save)"))
                self.assertFalse(page.evaluate(dotted))
                page.context.close()

    def refused_by(self, page, status, body):
        """The next save from the popover refused with status and body, and its answer shown. Returns what was read out as
        an alert meanwhile."""
        page.evaluate("""() => {window.READ = []; const live = document.querySelector('#sr-alert');
          new MutationObserver(() => {if (live.textContent.trim()) window.READ.push(live.textContent.trim());})
            .observe(live, {childList: true, characterData: true, subtree: true});}""")
        page.route("**/api/pin", lambda route: route.fulfill(status=status, json=body), times=1)
        page.locator("#sel-pop [data-act=pop-save]").click()
        page.wait_for_function("!COMPOSE.saving", timeout=8000)
        settle(page)
        return page.evaluate("window.READ")

    def test_a_save_whose_text_is_gone_says_under_the_note_to_pick_again(self):
        """The manuscript changed and the picked text is gone: what to do and why stand between the note and its buttons, on
        a phone too, where the status line is a dot. It is read out once. The next pick has done it, so the words go and
        the note goes on."""
        gone = {
            "error": "원고가 바뀌어 고른 글을 찾지 못했습니다 — 자리를 다시 골라 주세요",
            "reason": "source_changed",
        }
        for name, device in (("desktop", DESK), ("mid", MOUSE_MID), ("phone", PHONE)):
            with self.subTest(device=name):
                page = self.open(0, **device)
                self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
                page.fill("#sel-pop textarea", "이어 쓸 메모")
                self.assertFalse(page.is_visible("#sel-pop .sp-err"))
                read = self.refused_by(page, 409, gone)
                self.assertEqual(
                    page.evaluate("[...document.querySelectorAll('#sel-pop .sp-err>*')].map(e=>e.innerText)"),
                    ["자리를 다시 골라 주세요", "원고가 바뀌어 고른 글을 찾지 못했습니다"],
                )
                self.assertEqual(len(read), 1, read)
                self.assertIn("자리를 다시 골라 주세요", read[0])
                pop, field, said, save = (
                    page.locator(s).bounding_box()
                    for s in ("#sel-pop", "#sel-pop textarea", "#sel-pop .sp-err", "#sel-pop [data-act=pop-save]")
                )
                self.assertGreaterEqual(said["y"], field["y"] + field["height"])
                self.assertGreaterEqual(save["y"], said["y"] + said["height"])
                self.assertLessEqual(pop["y"] + pop["height"], device["viewport"]["height"])
                before = page.evaluate("COMPOSE.box.style.top")
                self.drag_on(page, 0.3, 0.02, 0.6, 0.05)  # above the first box: the popover stands under it
                self.assertNotEqual(page.evaluate("COMPOSE.box.style.top"), before)
                self.assertFalse(page.is_visible("#sel-pop .sp-err"))
                self.assertEqual(page.input_value("#sel-pop textarea"), "이어 쓸 메모")
                page.context.close()

    def test_another_refusal_stays_under_the_note_until_a_save_goes_through(self):
        """A reason another pick does not answer is still true after one, so it stands under the note there too. The save
        that goes through ends it, and the next selection's popover starts without it."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("메모")
        self.refused_by(page, 403, {"error": "저장할 수 없습니다", "reason": "forbidden"})
        self.assertEqual(page.inner_text("#sel-pop .sp-err b"), "핀 저장 실패")
        self.assertEqual(page.inner_text("#sel-pop .sp-err span"), "저장할 수 없습니다")
        before = page.evaluate("COMPOSE.box.style.top")
        self.drag_on(page, 0.3, 0.02, 0.6, 0.05)  # above the first box: the popover stands under it
        self.assertNotEqual(page.evaluate("COMPOSE.box.style.top"), before)
        self.assertEqual(page.inner_text("#sel-pop .sp-err span"), "저장할 수 없습니다")
        page.click("#sel-pop [data-act=pop-save]")
        page.wait_for_function(NO_SELECTION, timeout=8000)
        settle(page)
        self.drag_on(page, 0.3, 0.3, 0.6, 0.34)
        self.assertFalse(page.is_visible("#sel-pop .sp-err"))

    def test_in_a_low_window_the_popover_scrolls_to_why_the_save_failed(self):
        """The popover is cut to a window too low for it and scrolls inside itself: the reason is what it shows."""
        page = self.open(0, viewport={"width": 1000, "height": 260})
        self.drag_on(page, 0.3, 0.02, 0.6, 0.03)
        page.keyboard.type("메모")
        self.refused_by(page, 403, {"error": "저장할 수 없습니다", "reason": "forbidden"})
        pop, said = (page.locator(s).bounding_box() for s in ("#sel-pop", "#sel-pop .sp-err"))
        self.assertGreater(page.evaluate("(p=>p.scrollHeight-p.clientHeight)(document.querySelector('#sel-pop'))"), 0)
        self.assertGreaterEqual(said["y"], pop["y"])
        self.assertLessEqual(said["y"] + said["height"], pop["y"] + pop["height"])

    def test_another_pins_save_does_not_take_a_failed_saves_reason_away(self):
        """A pin queued while cut off goes through by the same request the note was refused by, once while the server is
        asked whether the refused pin came of it and once after: the note is still there, and so is its reason."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("아직 저장되지 않은 메모")
        page.evaluate("""() => {const whole = window.fetch; window.fetch = async (url, init) => {
          if (!String(url).endsWith('/api/pin')) return whole(url, init);
          const answer = (status, body) => new Response(JSON.stringify(body), {status}), body = JSON.parse(init.body);
          if (body.note === '쌓인 핀') return answer(200, {id: 990001});
          if (!body.replay_only) return answer(500, {error: '디스크가 찼습니다'});
          await window.sendQueued();
          return answer(409, {error: '그 키의 핀이 없습니다', reason: 'idem_unknown'});
        }; window.sendQueued = () => api('POST /api/pin', {body: {note: '쌓인 핀'}, what: '핀 저장', silent: true});}""")
        page.click("#sel-pop [data-act=pop-save]")
        page.wait_for_function("!COMPOSE.saving", timeout=8000)
        for order in ("while asked", "after"):
            with self.subTest(order=order):
                settle(page)
                self.assertIn("디스크가 찼습니다", page.locator("#status .st-tx").inner_text(timeout=3000))
                self.assertEqual(page.input_value("#sel-pop textarea"), "아직 저장되지 않은 메모")
                page.evaluate("window.sendQueued()")

    def test_each_failed_save_says_its_own_reason(self):
        """The server refuses a press with a reason, a full queue refuses the next one that timed out, the server refuses
        again in the same words, and the connection drops: the message on show is each time the last press's, in the
        popover and in the panel's composer. The same reason twice in a row is one message, not said again."""
        newest = "Math.max(...[...NOTICES.values()].filter(notice => notice.save).map(notice => notice.n))"
        refused, full, lost = "디스크가 찼습니다", "쌓아 둘 수 있는 핀은", "서버에 닿지 않습니다"
        answers = {
            refused: lambda route: route.fulfill(status=500, json={"error": refused}),
            full: lambda route: None,  # no answer: the request runs out its wait
            lost: lambda route: route.abort(),
        }
        for surface, press, said in (
            ("popover", "#sel-pop [data-act=pop-save]", "#status .st-tx"),
            ("panel", "#btn-save", "#c-actions .nt-banner"),
        ):
            with self.subTest(surface=surface):
                page = self.open(0, **DESK)
                self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
                page.keyboard.type("다시 누를 메모")
                if surface == "panel":
                    page.click("#sel-pop [data-act=pop-more]")
                page.evaluate("() => {API_WAIT.SAVE=400;OFF.n=OFF_MAX;}")
                before = None
                for step, reason in enumerate((refused, refused, full, full, refused, full, lost)):
                    page.unroute("**/api/pin")
                    page.route("**/api/pin", answers[reason])
                    page.click(press)
                    page.wait_for_function("!COMPOSE.saving", timeout=8000)
                    settle(page)
                    self.assertIn(reason, page.locator(said).inner_text(), step)
                    if surface == "popover":
                        self.assertIn(reason, page.locator("#sel-pop .sp-err").inner_text(), step)
                    said_as = page.evaluate(newest)
                    if before and before[0] == reason:
                        self.assertEqual(said_as, before[1], step)
                    before = (reason, said_as)
                self.assertEqual(page.input_value("#note"), "다시 누를 메모")
                page.context.close()

    def test_a_save_pressed_before_the_place_is_found_shows_that_it_waits(self):
        """[핀 저장] pressed while the pick runs reads as waiting on the popover's own button and saves once the place comes;
        a second press takes the wait back."""
        for name, device in (("desktop", DESK), ("phone", PHONE)):
            with self.subTest(device=name):
                page = self.open(0, **device)
                page.evaluate(HOLD_PICK)
                page.evaluate("() => {const pg=$('#p1');finishRect(pg,newBox(pg),.3,.1,.6,.14);}")
                page.wait_for_function("typeof window.releasePick==='function'&&COMPOSE.picking", timeout=5000)
                page.locator("#sel-pop textarea").fill("기다리는 메모")
                save = page.locator("#sel-pop [data-act=pop-save]")
                label = save.inner_text()
                save.click()
                self.assertEqual(save.inner_text().strip(), "저장 대기")
                self.assertTrue(page.evaluate("() => {const p=$('#sel-pop'); return p.scrollWidth<=p.clientWidth;}"))
                save.click()
                self.assertEqual((save.inner_text(), page.evaluate("COMPOSE.pendingSave")), (label, False))
                save.click()
                before = len(ps.APP.snapshot_pins())
                page.evaluate("window.releasePick()")
                page.wait_for_function(NO_SELECTION, timeout=8000)
                self.assertEqual(len(ps.APP.snapshot_pins()), before + 1)
                self.assertEqual(save.text_content().strip(), label.strip())
                page.context.close()

    def test_the_note_waits_with_its_selection_while_the_changes_are_read(self):
        """[변경사항] covers the manuscript: the popover is not drawn over it, resized or not, and is back by its selection
        with the note when the manuscript is."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("이어 쓸 메모")
        before = page.evaluate(GEOMETRY)["pop"]
        page.evaluate("setViewMode('revisions')")
        page.wait_for_selector("body.revision-open", timeout=5000)
        settle(page)
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])
        page.set_viewport_size({"width": 1390, "height": 850})
        settle(page)
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])
        page.set_viewport_size(DESK["viewport"])
        page.evaluate("setViewMode('manuscript')")
        page.wait_for_function("!document.body.classList.contains('revision-open')", timeout=5000)
        settle(page)
        g = page.evaluate(GEOMETRY)
        self.assertEqual((g["pop"], g["field"]), (before, "이어 쓸 메모"))

    def test_esc_in_the_changes_returns_to_the_note_instead_of_discarding_it(self):
        """The popover is out of sight while the changes are read, so Esc closes the changes, the thing on top: the note is
        back by its selection, whether or not its place was found, and a touch screen's select mode is as it was. The
        next Esc is the note's own."""
        for found, device in ((True, DESK), (False, DESK), (True, PHONE)):
            with self.subTest(found=found, width=device["viewport"]["width"]):
                page = self.open(0, **device)
                if not found:
                    page.evaluate(HOLD_PICK)
                if device is PHONE:
                    page.evaluate("setSelectMode(true)")
                selecting = page.evaluate("SELMODE")
                page.evaluate("() => {const pg=$('#p1');finishRect(pg,newBox(pg),.3,.1,.6,.14);}")
                page.wait_for_function(
                    "!!COMPOSE.current" if found else "typeof window.releasePick==='function'&&COMPOSE.picking",
                    timeout=8000,
                )
                page.locator("#sel-pop textarea").fill("읽고 이어 쓸 메모")
                page.evaluate("setViewMode('revisions')")
                page.wait_for_selector("body.revision-open", timeout=5000)
                settle(page)
                page.keyboard.press("Escape")
                page.wait_for_function("!document.body.classList.contains('revision-open')", timeout=5000)
                settle(page)
                self.assertTrue(page.is_visible("#sel-pop"))
                self.assertEqual(page.input_value("#sel-pop textarea"), "읽고 이어 쓸 메모")
                self.assertEqual(page.evaluate("SELMODE"), selecting)
                page.keyboard.press("Escape")
                page.wait_for_function(NO_SELECTION, timeout=5000)
                page.context.close()

    def test_ctrl_enter_in_the_popover_saves_like_the_composer(self):
        """Ctrl+Enter in the popover's field is the composer's ⌘/Ctrl+Enter: one pin with the typed note."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("단축키로 저장")
        page.keyboard.press("Control+Enter")
        page.wait_for_selector(".mark .nt-chip", timeout=8000)
        self.assertEqual(len([r for r in records(ps.APP.snapshot_pins()) if r.get("note") == "단축키로 저장"]), 1)

    def test_more_hands_over_to_the_composer_in_the_panel(self):
        """[자세히] closes the popover and puts the focus in the panel's note, the typed text kept, the selection open."""
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.keyboard.type("자세히 볼 메모")
        page.click("#sel-pop [data-act=pop-more]")
        settle(page)
        g = page.evaluate(GEOMETRY)
        self.assertIsNone(g["pop"])
        self.assertEqual((g["focus"], g["note"]), ("note", "자세히 볼 메모"))
        self.assertFalse(page.evaluate(NO_SELECTION))

    def test_close_button_cancels_the_selection_and_can_restore_the_note(self):
        page = self.open(0, **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        page.fill("#sel-pop textarea", "Keep this draft")
        page.locator("#sel-pop").get_by_role("button", name="선택 취소").click()
        page.wait_for_function(NO_SELECTION, timeout=5000)
        self.assertFalse(page.is_visible("#sel-pop"))
        page.locator("#status").get_by_role("button", name="되돌리기").click(timeout=3500)
        page.wait_for_function("COMPOSE.current && document.querySelector('#note').value==='Keep this draft'")

    def test_esc_cancels_and_a_press_on_the_popover_is_inside_the_box(self):
        """A press on the popover's padding is no click-off (the selection stays); Esc in its field cancels the selection
        as everywhere, with the note's undo."""
        page = self.open(0, **DESK)
        g = self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        p = g["pop"]
        page.mouse.click(p["left"] + 3, p["bottom"] - 3)
        nothing_follows(page, 500)
        self.assertFalse(page.evaluate(NO_SELECTION))
        self.assertIsNotNone(page.evaluate(GEOMETRY)["pop"])
        page.focus("#sel-pop textarea")
        page.keyboard.type("버릴 메모")
        page.keyboard.press("Escape")
        page.wait_for_function(NO_SELECTION, timeout=5000)
        settle(page)
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])
        page.locator("#status", has_text="선택 취소됨").wait_for()

    def test_at_the_bottom_it_flips_above_and_at_the_right_it_shifts_left(self):
        """A box near the PDF area's foot gets the popover above it; one at the right edge, a popover moved left to stay
        8px inside the area. Neither covers the box."""
        page = self.open(0, **DESK)
        page.evaluate("document.querySelector('#left').scrollTop=0")
        settle(page)
        area = page.evaluate(GEOMETRY)["area"]
        b = page.locator("#p1").bounding_box()
        fy = (area["bottom"] - 60 - b["y"]) / b["height"]
        g = self.drag_on(page, 0.3, fy, 0.6, fy + 0.02)
        self.assertEqual(g["side"], "above")
        self.assertAlmostEqual(g["pop"]["bottom"], g["box"]["top"] - 8, delta=1)
        self.assertFalse(overlaps(g["pop"], g["box"]))
        page.keyboard.press("Escape")
        settle(page)
        g = self.drag_on(page, 0.9, 0.1, 0.99, 0.13)
        self.assertLessEqual(g["pop"]["right"], min(g["area"]["right"], g["left"]["right"]) - 8 + 0.5)
        self.assertLess(g["pop"]["left"], g["box"]["left"])
        self.assertFalse(overlaps(g["pop"], g["box"]))

    def test_it_never_covers_the_select_bar_or_the_panel_and_its_save_row(self):
        """Mid with a mouse (the panel over the PDF) and desktop with the select mode's bar: the popover stays off the bar,
        the panel and [취소][핀 저장]."""
        page = self.open(0, **MOUSE_MID)
        g = self.drag_on(page, 0.55, 0.1, 0.95, 0.14)
        self.assertIsNotNone(g["pop"])
        for what in ("right", "save"):
            if g[what]:
                self.assertFalse(overlaps(g["pop"], g[what]), what)
        page = self.open(0, **DESK)
        page.evaluate("setSelectMode(true)")
        settle(page)
        bar = page.evaluate(GEOMETRY)["bar"]
        self.assertIsNotNone(bar)
        b = page.locator("#p1").bounding_box()
        fy0 = max(0.01, (bar["bottom"] + 4 - b["y"]) / b["height"])  # page 1 starts under the bar's reserve
        fy1 = (page.evaluate(GEOMETRY)["area"]["bottom"] - 20 - b["y"]) / b["height"]
        g = self.drag_on(page, 0.3, fy0, 0.6, fy1)  # no room above or below: it keeps inside the area under the bar
        self.assertIsNotNone(g["pop"])
        self.assertFalse(overlaps(g["pop"], g["bar"]))
        self.assertGreaterEqual(g["pop"]["top"], g["bar"]["bottom"] + 8 - 0.5)

    def test_the_dragged_text_stays_in_the_panel_and_out_of_the_popover(self):
        """A drag with text: the popover, right under the box that holds that text, shows only the location. The composer
        that [자세히] opens shows the text on its quote line (#185)."""
        self.PICK = {"quote": "Each meter reports hourly load, outdoor temperature and a calendar index."}
        page = self.open(0, **DESK)
        g = self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        self.assertIsNotNone(g["pop"])
        got = page.evaluate(
            "[document.querySelector('#c-quote').hidden, document.querySelector('#c-quote .q-t').textContent,"
            " document.querySelectorAll('#sel-pop .quote, #sel-pop .q-t').length,"
            " document.querySelector('#sel-pop').textContent.includes('Each meter')]"
        )
        self.assertEqual(got, [False, self.PICK["quote"], 0, False])
        page.click("#sel-pop [data-act=pop-more]")
        self.assertTrue(page.locator("#c-quote").is_visible())

    def test_long_translation_keeps_the_note_and_pick_modes_clickable_in_landscape(self):
        """In a short window the translation gives way: the note and the modes in the popover's head stay pressable, and
        the popover stays in the PDF area."""
        from playwright.sync_api import expect

        doc = ps.APP.docs[0]
        put_build(doc, build_dir(doc).name, selection_pdf(), 2)
        (x0, y0), (x1, y1) = PASSAGE_ENDPOINTS
        self.PICK = {"frac": [x0 / 612, y0 / 792, (x1 - x0) / 612, (y1 - y0) / 792]}
        for width in (844, 400):
            with self.subTest(width=width):
                page = self.open(0, lang="en", init=translator_script(), **DESK)
                page.wait_for_function(PDF_READY)
                page.set_viewport_size({"width": width, "height": 390})
                settle(page)
                self.drag_on(page, x0 / 612, y0 / 792, x1 / 612, y1 / 792)
                popover = page.locator("#sel-pop")
                popover.get_by_role("button", name="Translate to Korean").click()
                page.wait_for_function("translationTest.input.length === 1")
                text = "관측소에서는 매일 아침 수심과 풍속을 기록합니다. " * 12
                page.evaluate("text => translationTest.finish(text)", text)
                result = popover.locator(".selection-translation")
                expect(result).to_have_text(text)
                settle(page)
                note = popover.get_by_role("textbox")
                field = note.bounding_box()
                page.mouse.click(field["x"] + 18, field["y"] + field["height"] / 2)
                expect(note).to_be_focused()
                page.keyboard.type("Check the readings.")
                expect(result).to_have_text(text)
                tools = page.locator("#pick-tools")
                bounds = tools.evaluate("el => el.getBoundingClientRect()")
                geometry = page.evaluate(GEOMETRY)
                self.assertTrue(inside(bounds, geometry["area"]))
                self.assertTrue(inside(geometry["pop"], geometry["area"]))
                result.hover()
                page.mouse.wheel(0, 60)
                page.wait_for_function("document.querySelector('#sp-translation').scrollTop > 0")
                tools.get_by_role("button", name="Text inside").click()
                expect(result).to_be_hidden()
                expect(note).to_have_value("Check the readings.")

    def test_a_pick_without_an_anchor_keeps_the_composer_alone(self):
        """A programmatic pick has no box to place a quick note by."""
        page = self.open(0, **PHONE)
        page.evaluate("()=>{LAST_POINTER='touch'; pick({page:1,x0:10,y0:10,x1:200,y1:60});}")
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking", timeout=8000)
        settle(page)
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])

    def test_its_edges_and_text_centres_line_up_within_half_a_pixel(self):
        """Light and dark, Korean: the location's ink, the field's box and [자세히]'s ink share the left edge at the padding;
        [핀 저장], the field and cancel share the right edge; each row's text centres agree; the hits are 24px or more."""
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page = self.open(0, **DESK)
                page.evaluate("t=>setTheme(t)", theme)
                self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
                fonts_ready(page)
                a = page.evaluate(ALIGN)
                left = a["pop"]["left"] + a["pad"]
                right = a["pop"]["right"] - a["pad"]
                for what, x in (
                    ("location", a["loc"]["left"]),
                    ("field", a["field"]["left"]),
                    ("more", a["moreText"]["left"]),
                ):
                    self.assertAlmostEqual(x, left, delta=0.5, msg=what)
                for what, x in (
                    ("close", a["close"]["right"]),
                    ("field", a["field"]["right"]),
                    ("save", a["save"]["right"]),
                ):
                    self.assertAlmostEqual(x, right, delta=0.5, msg=what)
                c = lambda r: r["top"] + r["height"] / 2  # noqa: E731
                self.assertAlmostEqual(c(a["loc"]), c(a["icon"]), delta=0.5)
                self.assertAlmostEqual(c(a["moreText"]), c(a["saveText"]), delta=0.5)
                self.assertAlmostEqual(c(a["more"]), c(a["save"]), delta=0.5)
                for what in ("more", "save", "close"):
                    self.assertGreaterEqual(a[what]["height"], 24, what)

    def test_in_english_its_words_are_english(self):
        """The popover's visible controls follow the screen language and the location stays as written."""
        page = self.open(0, lang="en", **DESK)
        self.drag_on(page, 0.3, 0.1, 0.6, 0.14)
        texts = page.evaluate(
            "[...document.querySelectorAll('#sel-pop .sp-acts [data-act]:not([hidden])')].map(b=>b.textContent.trim())"
            ".concat([document.querySelector('#sel-pop textarea').placeholder])"
        )
        self.assertEqual(texts[:3], ["Details", "Question", "Save pin"])
        self.assertEqual(page.get_attribute("#sel-pop [data-act=cancel]", "aria-label"), "Cancel selection")
        self.assertNotRegex(" ".join(texts), "[가-힣]")


A, B, C = (person["Tailscale-User-Login"] for person in (ALICE, BOB, CAROL))
# Two people with one name: only the hint a pick keeps tells the server which of them '@Sam Jung' tags.
SAM1 = {"Tailscale-User-Login": "sam1@example.com", "Tailscale-User-Name": "Sam Jung"}
SAM2 = {"Tailscale-User-Login": "sam2@example.com", "Tailscale-User-Name": "Sam Jung"}
# Six more colleagues, so the @-list is as tall as it gets (six rows).
CREW = [
    {"Tailscale-User-Login": "%s@example.com" % n.split()[0].lower(), "Tailscale-User-Name": n}
    for n in ("Dana Choi", "Evan Seo", "Fay Han", "Gus Oh", "Hana Yoo", "Ian Bae")
]
# The @-list as drawn, the field it stands by (the popover's or the panel's) and that field's action row, and the
# composer's note: its text, the hints a save sends (mentionHints) and its tags, the preview line and the assignee row.
# The panel's own note and line stay hidden while the popover holds the note, so the line is read word by word from its
# text nodes and not from the layout.
MENTIONS = """() => {const words = function*(e) {const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) {const t = w.currentNode.data.trim().replace(/\\s+/g, ' '); if (t) yield t;}};
  const r = e => {if (!e || !e.getClientRects().length || getComputedStyle(e).visibility === 'hidden')
    return null; const b = e.getBoundingClientRect(); return {left: b.left, top: b.top, right: b.right, bottom: b.bottom};};
  const q = s => document.querySelector(s), list = q('#mention-pop'), f = q('#sel-pop textarea'), n = q('#note');
  const box = q('#note-mentions'), row = q('#c-assign [aria-checked=true]');
  return {list: list.hidden ? null : r(list), logins: list.hidden ? [] : [...list.querySelectorAll('[role=option] .ml')].map(e => e.textContent),
    field: f.value, fieldBox: r(f), acts: r(q('#sel-pop .sp-acts')), caret: f.selectionStart, inField: document.activeElement === f,
    note: n.value, noteBox: r(n), saveRow: r(q('#c-actions')), inNote: document.activeElement === n,
    hints: mentionHints(n), tags: (n._tags || []).map(t => [t.login, t.at]),
    line: box.hidden ? '' : [...words(box)].join(' '), assignee: row ? row.dataset.v : null,
    view: {left: 0, top: 0, right: innerWidth, bottom: innerHeight}};}"""


def inside(a, b):
    """Whether rectangle a ({left, top, right, bottom}) lies within rectangle b."""
    return a["left"] >= b["left"] and a["top"] >= b["top"] and a["right"] <= b["right"] and a["bottom"] <= b["bottom"]


class PopoverMentions(PopoverDrag, BrowserBase):
    """The @-list in the popover's field as Alice, with Bob and Carol known: '@' there offers the people the composer's
    note offers, with the same keys and clicks, beside the field and never over [자세히]/[핀 저장] or off the window; a
    pick writes '@name ' in the field and keeps its hint on the composer's note, so the panel's line, row and draft
    follow and a save from the popover sends it, and a pick in the panel's note shows in the field at once. The list
    follows the caret in either field. The composer in the panel keeps its own list. Every POST /api/pin body is
    recorded as it left the viewer."""

    WHO = ALICE

    def setUp(self):
        """Register Alice, Bob and Carol and start with no saved request."""
        super().setUp()
        for person in (ALICE, BOB, CAROL):
            ps.APP.people_directory.record(actor(person))
        self.sent = []

    def route(self, route):
        """The fixture's routes, keeping the JSON body of each new-pin request."""
        request = route.request
        if request.method == "POST" and urlparse(request.url).path == "/api/pin":
            self.sent.append(request.post_data_json)
        return super().route(route)

    def popover(self, fy=0.3):
        """A desktop viewer with a mouse drag at fy of page 1's height: the popover is open with the focus in its field."""
        page = self.open(0, **DESK)
        page.evaluate("document.querySelector('#left').scrollTop=0")
        settle(page)
        g = self.drag_on(page, 0.3, fy, 0.6, fy + 0.03)
        self.assertIsNotNone(g["pop"], "no popover")
        self.assertTrue(page.evaluate(MENTIONS)["inField"])
        return page

    def typed(self, page, text):
        """Type text key by key in the focused field and return the state once the @-list is open."""
        page.keyboard.type(text)
        page.wait_for_selector("#mention-pop:not([hidden])", timeout=5000)
        settle(page)
        return page.evaluate(MENTIONS)

    def pick(self, page, login):
        """Click login's row of the open @-list, as a mouse does, and return the state after it."""
        index = page.evaluate("login => MENTION.items.findIndex(p => p.login === login)", login)
        page.click('#mention-pop button[data-i="%d"]' % index)
        settle(page)
        return page.evaluate(MENTIONS)

    def test_at_in_the_field_offers_the_known_people_beside_it(self):
        """'@' opens the list by the field with Bob and Carol (not Alice, who is typing); letters narrow it as in the
        composer; Esc closes the list and keeps the selection and the popover. It used to stay closed."""
        page = self.popover()
        m = self.typed(page, "확인 @")
        self.assertEqual(m["logins"], [B, C])
        self.assertAlmostEqual(m["list"]["left"], m["fieldBox"]["left"], delta=1)
        self.assertTrue(m["inField"])
        page.keyboard.type("Ca")
        settle(page)
        self.assertEqual(page.evaluate(MENTIONS)["logins"], [C])
        page.keyboard.press("Escape")
        settle(page)
        m = page.evaluate(MENTIONS)
        self.assertIsNone(m["list"])
        self.assertFalse(page.evaluate(NO_SELECTION))
        self.assertIsNotNone(page.evaluate(GEOMETRY)["pop"])
        self.assertEqual((m["field"], m["inField"]), ("확인 @Ca", True))

    def test_arrow_and_enter_pick_writes_the_name_and_keeps_its_hint_on_the_note(self):
        """ArrowDown then Enter picks Carol: '@Carol Lee ' replaces '@' at the caret in the field and in the composer's
        note (no new line), the note holds her hint and tag, and the panel's line, row and draft name her - as a pick in
        the panel does."""
        page = self.popover()
        self.typed(page, "봐 주세요 @")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        settle(page)
        m = page.evaluate(MENTIONS)
        text = "봐 주세요 @Carol Lee "
        self.assertIsNone(m["list"])
        self.assertEqual((m["field"], m["note"], m["caret"], m["inField"]), (text, text, len(text), True))
        self.assertEqual((m["hints"], m["tags"]), ([C], [[C, 6]]))
        self.assertEqual((m["line"], m["assignee"]), ("담당 Carol Lee", C))
        draft = page.evaluate("JSON.parse(sessionStorage.getItem(DRAFT.key))")
        self.assertEqual((draft["note"], draft["mentions"]), (text, [C]))

    def test_tab_and_a_click_pick_too_and_the_line_waits_for_the_pick(self):
        """While the caret ends '@Bo' the panel's line flags nothing; it flags the word once the caret leaves it and
        drops the flag when the caret is back - as when typing in the panel. Tab picks Bob, and a click on Carol's row
        picks her without taking the focus from the field. The line then names both."""
        page = self.popover()
        m = self.typed(page, "@Bo")
        self.assertEqual((m["logins"], m["line"]), ([B], ""))
        for key, line in (("ArrowLeft", "담당 에이전트 @Bo 등록된 사람이 아님"), ("ArrowRight", "")):
            page.keyboard.press(key)
            settle(page)
            self.assertEqual(page.evaluate(MENTIONS)["line"], line, key)
        page.keyboard.press("Tab")
        settle(page)
        self.assertEqual(page.evaluate(MENTIONS)["field"], "@Bob Park ")
        self.typed(page, "그리고 @")
        m = self.pick(page, C)
        text = "@Bob Park 그리고 @Carol Lee "
        self.assertIsNone(m["list"])
        self.assertEqual((m["field"], m["note"], m["caret"], m["inField"]), (text, text, len(text), True))
        self.assertEqual((m["hints"], m["tags"]), ([B, C], [[B, 0], [C, 14]]))
        self.assertEqual((m["line"], m["assignee"]), ("담당 Bob Park 알림 Carol Lee", B))

    def test_a_save_from_the_popover_sends_the_picked_hint(self):
        """Two Sam Jungs, sam2 picked in the popover: [핀 저장] and Ctrl+Enter both send her hint, and the server, which
        cannot tell the two apart from the text, stores the pin as sam2's."""
        for person in (SAM1, SAM2):
            ps.APP.people_directory.record(actor(person))
        for how in ("button", "keys"):
            with self.subTest(how=how):
                page = self.popover()
                self.typed(page, "@Sam")
                self.pick(page, SAM2["Tailscale-User-Login"])
                page.keyboard.type("확인 부탁")
                before = len(self.sent)
                if how == "button":
                    page.click("#sel-pop [data-act=pop-save]")
                else:
                    page.keyboard.press("Control+Enter")
                page.wait_for_selector(".mark .nt-chip", timeout=8000)
                settle(page)
                self.assertEqual(len(self.sent), before + 1)
                body = self.sent[-1]
                self.assertEqual(
                    (body["note"], body.get("mentions"), body["assignee"]),
                    ("@Sam Jung 확인 부탁", ["sam2@example.com"], "sam2@example.com"),
                )
                saved = [r for r in records(ps.APP.snapshot_pins()) if r.get("note") == "@Sam Jung 확인 부탁"][-1]
                self.assertEqual(
                    (saved.get("mentions"), saved.get("assignee")), (["sam2@example.com"], "sam2@example.com")
                )

    def test_the_list_stays_clear_of_the_action_row_and_inside_the_window(self):
        """Six rows, the popover near the area's top (no room above its field), in the middle, near the foot (above the
        box) and at the right edge: the list never covers [자세히]/[핀 저장] and stays in the window, by the field. When
        the PDF scrolls the popover moves and the list goes with it; when the box leaves the area the list goes too."""
        for person in CREW:
            ps.APP.people_directory.record(actor(person))
        for where, fx, fy in (("top", 0.3, 0.02), ("middle", 0.3, 0.3), ("foot", 0.3, None), ("right", 0.9, 0.3)):
            with self.subTest(where=where):
                page = self.open(0, **DESK)
                page.evaluate("document.querySelector('#left').scrollTop=0")
                settle(page)
                if fy is None:
                    area, b = page.evaluate(GEOMETRY)["area"], page.locator("#p1").bounding_box()
                    fy = (area["bottom"] - 60 - b["y"]) / b["height"]
                self.drag_on(page, fx, fy, min(fx + 0.09, 0.99), fy + 0.02)
                m = self.typed(page, "@")
                self.assertEqual(len(m["logins"]), 6)
                self.assertFalse(overlaps(m["list"], m["acts"]), m)
                self.assertTrue(inside(m["list"], m["view"]), m)
                self.assertAlmostEqual(m["list"]["left"], m["fieldBox"]["left"], delta=1)
        page = self.popover()
        m = self.typed(page, "@")
        offset = m["list"]["top"] - m["fieldBox"]["top"]
        page.evaluate("document.querySelector('#left').scrollTop+=40")
        settle(page)
        s = page.evaluate(MENTIONS)
        self.assertAlmostEqual(s["fieldBox"]["top"], m["fieldBox"]["top"] - 40, delta=1)
        self.assertAlmostEqual(s["list"]["top"] - s["fieldBox"]["top"], offset, delta=1)
        self.assertFalse(overlaps(s["list"], s["acts"]))
        page.evaluate("document.querySelector('#left').scrollTop+=2000")
        settle(page)
        s = page.evaluate(MENTIONS)
        self.assertIsNotNone(page.evaluate(GEOMETRY)["pop"])
        self.assertFalse(overlaps(s["list"], s["acts"]), s)
        self.assertFalse(overlaps(s["list"], s["fieldBox"]), s)
        self.assertTrue(inside(s["list"], s["view"]), s)

    def test_in_a_short_window_the_list_is_cut_beside_the_action_row_and_scrolls(self):
        """A window 420px tall, the popover near the area's top: no spot by the field holds six rows, so the list takes
        the roomiest one, cut to it - off the field and [자세히]/[핀 저장], inside the window - and scrolls. It used to
        drop over the field and the whole action row. ArrowUp to the last row scrolls that row into view, the wheel
        scrolls the list, and Enter picks the row."""
        for person in CREW:
            ps.APP.people_directory.record(actor(person))
        page = self.open(0, viewport={"width": 1400, "height": 420})
        page.evaluate("document.querySelector('#left').scrollTop=0")
        settle(page)
        self.drag_on(page, 0.3, 0.02, 0.39, 0.04)
        m = self.typed(page, "@")
        six = m["logins"]
        self.assertEqual(len(six), 6)
        for what in ("acts", "fieldBox"):
            self.assertFalse(overlaps(m["list"], m[what]), (what, m))
        self.assertTrue(inside(m["list"], m["view"]), m)
        rows = """() => {const p = document.querySelector('#mention-pop'), s = p.querySelector('[aria-selected=true]');
          const r = e => {const b = e.getBoundingClientRect(); return {left: b.left, top: b.top, right: b.right, bottom: b.bottom};};
          return {cut: p.scrollHeight > p.clientHeight, list: r(p), row: r(s), name: MENTION.items[MENTION.sel].name};}"""
        s = page.evaluate(rows)
        self.assertTrue(s["cut"], s)
        page.keyboard.press("ArrowUp")
        settle(page)
        s = page.evaluate(rows)
        self.assertGreaterEqual(s["row"]["top"], s["list"]["top"] - 0.5, s)  # the scroll is whole pixels
        self.assertLessEqual(s["row"]["bottom"], s["list"]["bottom"] + 0.5, s)
        page.mouse.move((s["list"]["left"] + s["list"]["right"]) / 2, (s["list"]["top"] + s["list"]["bottom"]) / 2)
        before = page.evaluate("document.querySelector('#mention-pop').scrollTop")  # read before the wheel can move it
        page.mouse.wheel(0, -40)
        page.wait_for_function("t => document.querySelector('#mention-pop').scrollTop < t", arg=before, timeout=5000)
        page.keyboard.press("Enter")
        settle(page)
        m = page.evaluate(MENTIONS)
        self.assertEqual((m["field"], m["hints"]), ("@%s " % s["name"], [six[-1]]))

    def test_the_list_closes_with_the_popover(self):
        """The window narrowed to the phone's width with the list open: the popover closes (the sheet's composer has the
        note) and the list goes with it, although the focus stays in the closed popover's field."""
        page = self.popover()
        self.typed(page, "@")
        page.set_viewport_size(PHONE["viewport"])
        settle(page)
        self.assertEqual(page.evaluate("LAYOUT"), "narrow")
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])
        self.assertIsNone(page.evaluate(MENTIONS)["list"])

    def test_tags_follow_edits_from_either_field(self):
        """Bob picked in the popover, then words typed before his tag there: the note's tag moves with them and keeps
        his hint. [자세히] hands the note to the panel, where two letters of his name deleted drop it."""
        page = self.popover()
        self.typed(page, "@Bo")
        page.keyboard.press("Enter")
        settle(page)
        caret_to_start(page)
        page.keyboard.type("먼저 ")
        settle(page)
        m = page.evaluate(MENTIONS)
        self.assertEqual((m["note"], m["hints"], m["tags"]), ("먼저 @Bob Park ", [B], [[B, 3]]))
        page.click("#sel-pop [data-act=pop-more]")
        settle(page)
        self.assertEqual(page.evaluate(MENTIONS)["hints"], [B])
        page.keyboard.press("End")
        page.keyboard.press("Backspace")
        page.keyboard.press("Backspace")
        settle(page)
        m = page.evaluate(MENTIONS)
        self.assertEqual((m["note"], m["hints"]), ("먼저 @Bob Par", []))

    def test_a_tag_picked_in_the_popover_goes_on_in_the_panel(self):
        """'x ' typed and Bob picked with Enter in the popover, then [자세히]: the panel's note has the same text, hint
        and tag, words typed on there keep them, and [핀 저장] sends them."""
        page = self.popover()
        page.keyboard.type("x ")
        self.assertTrue(self.typed(page, "@Bo")["inField"])
        page.keyboard.press("Enter")
        settle(page)
        page.click("#sel-pop [data-act=pop-more]")
        settle(page)
        m = page.evaluate(MENTIONS)
        self.assertIsNone(page.evaluate(GEOMETRY)["pop"])
        self.assertTrue(m["inNote"])
        self.assertEqual((m["note"], m["hints"], m["tags"]), ("x @Bob Park ", [B], [[B, 2]]))
        page.keyboard.press("End")
        page.keyboard.type("봐 주세요")
        settle(page)
        m = page.evaluate(MENTIONS)
        text = "x @Bob Park 봐 주세요"
        self.assertEqual((m["note"], m["hints"], m["tags"]), (text, [B], [[B, 2]]))
        page.click("#btn-save")
        page.wait_for_selector(".mark .nt-chip", timeout=8000)
        settle(page)
        self.assertEqual((self.sent[-1]["note"], self.sent[-1].get("mentions")), (text, [B]))

    def test_the_list_follows_the_caret(self):
        """In the popover's field and in the panel's note. 'Read @ol' offers Carol; ArrowLeft into the word draws the list
        again for the letters before the caret ('o': Bob and Carol). Moved off the word, the list closes and Enter adds a
        line - the list used to stay, and Enter spliced the name in where the caret went ('Read @Carol Lee  @ol'). A
        caret set from code (no key or click to redraw the list) makes Enter pick nothing: the list follows the caret."""
        for where in ("popover", "panel"):
            with self.subTest(where=where):
                page = self.popover()
                if where == "panel":
                    page.click("#sel-pop [data-act=pop-more]")
                    settle(page)
                key = "field" if where == "popover" else "note"
                self.assertEqual(self.typed(page, "Read @ol")["logins"], [C])
                page.keyboard.press("ArrowLeft")
                settle(page)
                self.assertEqual(page.evaluate(MENTIONS)["logins"], [B, C])
                for _ in range(3):
                    page.keyboard.press("ArrowLeft")
                settle(page)
                self.assertIsNone(page.evaluate(MENTIONS)["list"])
                page.keyboard.press("Enter")
                settle(page)
                m = page.evaluate(MENTIONS)
                self.assertEqual((m[key], m["hints"]), ("Read\n @ol", []))
                line_to_end(page)
                page.keyboard.press("Backspace")
                page.keyboard.press("Backspace")
                self.assertEqual(self.typed(page, "Bo")["logins"], [B])
                page.evaluate("() => document.activeElement.setSelectionRange(4, 4)")
                page.keyboard.press("Enter")
                settle(page)
                m = page.evaluate(MENTIONS)
                self.assertIsNone(m["list"])
                self.assertEqual((m[key], m["hints"]), ("Read\n @Bo", []))

    def test_the_composer_in_the_panel_keeps_its_own_list(self):
        """[자세히] hands the note to the panel: '@' there opens the list by the panel's note, clear of [취소][핀 저장];
        ArrowDown and Enter pick Carol into that note with her hint, and [핀 저장] sends it - as before."""
        page = self.popover()
        page.click("#sel-pop [data-act=pop-more]")
        settle(page)
        m = self.typed(page, "@")
        self.assertTrue(m["inNote"])
        self.assertEqual(m["logins"], [B, C])
        self.assertAlmostEqual(m["list"]["left"], m["noteBox"]["left"], delta=1)
        self.assertFalse(overlaps(m["list"], m["saveRow"]))
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        settle(page)
        m = page.evaluate(MENTIONS)
        self.assertEqual((m["note"], m["hints"], m["line"]), ("@Carol Lee ", [C], "담당 Carol Lee"))
        page.click("#btn-save")
        page.wait_for_function("!COMPOSE.saving&&document.querySelector('#composer').hidden")
        settle(page)
        self.assertEqual((self.sent[-1].get("mentions"), self.sent[-1]["assignee"]), ([C], C))
