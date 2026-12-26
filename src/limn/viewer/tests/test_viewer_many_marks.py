"""A document of many pages and many pins costs the tab no more than what changed or stands in view (docs/handbook/viewer.md
§모바일 레이아웃).

With thousands of pins every badge was compared with every other, every mark was made anew for the text of one page, a
scroll measured every page and every badge, and the list was drawn twice as it opened: a tab stood still for seconds. Each
test counts the work - elements made, boxes read, draws - instead of timing it, and compares the result with the plain rule
the shortcut stands for.
"""

import json
import random
import unittest
from urllib.parse import urlparse

from helpers import add_pin, extract_js_fn, run_node
from helpers_access import ALICE, actor
from helpers_browser import BrowserBase, settle

A = actor(ALICE)
DESKTOP = {"viewport": {"width": 1440, "height": 900}}
NO_COACH = "try{localStorage.setItem('pinPrefs',JSON.stringify({coach:{touch:1,mouse:1,sel:1,side:1}}))}catch(e){}"
# The rule of markHitRooms with every two boxes compared.
EVERY_PAIR = """
function everyPair(boxes, reach) {
  const rooms = boxes.map(() => ({t: null, r: null, b: null, l: null}));
  const cut = (room, side, value) => {room[side] = room[side] === null ? value : Math.min(room[side], value);};
  boxes.forEach((a, i) => boxes.slice(i + 1).forEach((c, k) => {
    const j = i + 1 + k, x = c.x + c.w / 2 - (a.x + a.w / 2), y = c.y + c.h / 2 - (a.y + a.h / 2);
    if (Math.abs(x) >= reach || Math.abs(y) >= reach) return;
    const down = Math.abs(y) >= Math.abs(x), far = down ? y : x, size = down ? (a.h + c.h) / 2 : (a.w + c.w) / 2;
    const room = Math.max(0, (Math.abs(far) - size) / 2), sides = down ? ['b', 't'] : ['r', 'l'];
    cut(rooms[i], sides[far >= 0 ? 0 : 1], room);
    cut(rooms[j], sides[far >= 0 ? 1 : 0], room);
  }));
  return rooms;
}"""
# Count, while `work` runs, how often the box of an element that matches the selector is read.
COUNT_READS = """() => {window.readsOf = (selector, work) => {
  const own = Element.prototype.getBoundingClientRect; let reads = 0;
  Element.prototype.getBoundingClientRect = function () {if (this.matches(selector)) reads++; return own.call(this);};
  try {work();} finally {Element.prototype.getBoundingClientRect = own;}
  return reads;};}"""
# Sixty more pages under the document's own, each a copy of page 1 with its marks; their marks have ids of their own.
MORE_PAGES = """() => {const first = document.querySelector('#p1').closest('.pgw') || document.querySelector('#p1');
  for (let i = 0; i < 60; i++) {const copy = first.cloneNode(true), page = copy.matches('.pg') ? copy : copy.querySelector('.pg');
    page.id = 'p' + (100 + i); page.dataset.page = String(100 + i);
    page.querySelectorAll('.mark').forEach(m => {m.dataset.pin = String(9000 + i); m.querySelector('button').dataset.id = String(9000 + i);});
    document.querySelector('#doc').append(copy);}}"""
# Every badge's stop and whether a cover hides it.
BADGE_STATES = """() => [...document.querySelectorAll('.mark button.mark-jump')].map(b => [b.dataset.id, b.tabIndex, MARK_HIDDEN.has(b)])"""


class BadgeRooms(unittest.TestCase):
    """markHitRooms() over many badges, run under node."""

    def test_the_rooms_are_those_of_every_pair_compared(self):
        """Three hundred badges in a crowd, some of them on one spot or level with another, get the same rooms, in the
        same order, as when each is compared with every other."""
        rng = random.Random(1226)
        boxes = [
            {"x": rng.randrange(0, 700, 7), "y": rng.randrange(0, 900, 9), "w": rng.choice((26, 34.5)), "h": 26}
            for _ in range(300)
        ]
        boxes += boxes[:20]
        out = run_node(
            extract_js_fn("markHitRooms")
            + EVERY_PAIR
            + "\nconst boxes=%s; console.log(JSON.stringify([markHitRooms(boxes,44), everyPair(boxes,44)]));"
            % json.dumps(boxes)
        )
        if out is None:
            self.skipTest("node not available")
        got, wanted = json.loads(out)
        self.assertEqual(got, wanted)
        self.assertGreater(sum(room["t"] is not None for room in got), 100)

    def test_a_badge_is_compared_with_the_near_ones_alone(self):
        """Two thousand badges down a book, none near another: a badge's height is read a few dozen times (the order
        takes log n), not once for every other badge."""
        out = run_node(
            extract_js_fn("markHitRooms")
            + """
            let reads = 0; const boxes = Array.from({length: 2000}, (_, i) => ({x: 0, y: i * 60, w: 26, get h() {reads++; return 26;}}));
            markHitRooms(boxes, 44); console.log(reads / boxes.length);"""
        )
        if out is None:
            self.skipTest("node not available")
        self.assertLess(float(out), 60)


class ManyMarks(BrowserBase):
    """Pins on both pages of the fixture, drawn in the real viewer."""

    def setUp(self):
        """Three open pins on page 1 and one on page 2."""
        super().setUp()
        self.ids = [
            add_pin(
                {
                    "file": str(self.main),
                    "page": page,
                    "lo": line,
                    "hi": line,
                    "note": "핀 %d" % line,
                    "frac": [0.2, y, 0.3, 0.03],
                },
                A,
            ).record["id"]
            for page, line, y in ((1, 4, 0.1), (1, 8, 0.4), (1, 12, 0.7), (2, 16, 0.3))
        ]

    def view(self, init=""):
        """The viewer with the four marks drawn."""
        page = self.open(4, init=NO_COACH + init, **DESKTOP)
        page.wait_for_function("document.querySelectorAll('.mark').length === 4", timeout=8000)
        settle(page)
        page.evaluate(COUNT_READS)
        return page

    def test_a_page_whose_marks_did_not_change_keeps_them(self):
        """A change of the pin on page 2 makes that page's mark anew and leaves the three of page 1 as they are; what
        stands on the pages is what a draw from nothing makes."""
        page = self.view()
        got = page.evaluate(
            """async id => {const marks_ = () => [...document.querySelectorAll('.mark')], was = marks_();
              const described = () => new Promise(r => setTimeout(() => r(marks_().map(m => m.outerHTML)), 100));
              was[0].classList.add('hi');
              PINS.find(pin => pin.id === id).note = '바뀐 메모'; marks();
              const now = marks_(), look = await described();
              now.forEach(m => m.remove()); marks();
              return {same: now.map((m, i) => m === was[i]), look, anew: await described()};}""",
            self.ids[3],
        )  # a tooltip's description is put on a control just after it is drawn (platform/tooltip.ts)
        self.assertEqual(got["same"], [True, True, True, False])
        self.assertEqual(got["look"], got["anew"])
        self.assertIn("바뀐 메모", got["look"][3])
        self.assertNotIn("hi", got["look"][0].split('"')[1].split())  # what a card's hover lit goes, as before

    def test_marks_go_over_what_came_onto_their_page(self):
        """Something put on page 1 after its marks (a layer of links) has them drawn again over it, and in order."""
        page = self.view()
        got = page.evaluate(
            """() => {const layer = document.createElement('i'), page = document.querySelector('#p1'); page.append(layer); marks();
              return [...page.children].slice(-4).map(e => e === layer ? 'layer' : Number(e.dataset.pin));}"""
        )
        self.assertEqual(got, ["layer", *self.ids[:3]])

    def test_a_scroll_reads_only_the_pages_and_badges_near_the_view(self):
        """On 62 pages a scroll's pass reads the boxes of a few badges and finds the page being read from a few pages'
        boxes; the stops and what the covers hide are those of a pass over every badge, at each of several places."""
        page = self.view()
        page.evaluate(MORE_PAGES)
        got = page.evaluate(
            """states => {const left = document.querySelector('#left'), out = [], read = eval(states);
              markCoverSkip();
              for (const part of [0, 0.02, 0.5, 0.97, 0.3]) {
                left.scrollTop = part * left.scrollHeight;
                const badges = readsOf('.mark-jump', () => markCoverSkip(true)), scrolled = read();
                markCoverSkip();
                const top = left.getBoundingClientRect().top + 1;
                const first = [...document.querySelectorAll('.pg')].find(p => p.getBoundingClientRect().bottom > top);
                let spot; const pages = readsOf('.pg', () => {spot = topAnchor();});
                out.push({badges, pages, same: JSON.stringify(scrolled) === JSON.stringify(read()), page: spot.page === Number(first.dataset.page)});
              }
              return out;}""",
            BADGE_STATES,
        )
        self.assertEqual([(at["same"], at["page"]) for at in got], [(True, True)] * 5)
        self.assertLessEqual(max(at["badges"] for at in got), 30, got)  # of the 184 on the pages
        self.assertLessEqual(max(at["pages"] for at in got), 10, got)

    def test_a_zoom_hands_nothing_down_to_every_page(self):
        """A zoom of pages of one width sets their widths and no property the whole document inherits; a page made
        narrower than the widest says by how much, at each scale."""
        page = self.view()
        got = page.evaluate(
            """() => {const doc = document.querySelector('#doc'), blocks = [doc, ...document.querySelectorAll('.pgw')];
              const seen = new MutationObserver(() => {}); blocks.forEach(b => seen.observe(b, {attributes: true, attributeFilter: ['style']}));
              setScale(PAGE_SCALE * 1.1, false); const equal = seen.takeRecords().length;
              const narrow = document.querySelector('#p2'); narrow.dataset.ptw = String(Number(narrow.dataset.ptw) / 2);
              setScale(PAGE_SCALE * 1.1, false);
              const width = id => parseFloat(document.querySelector(id).style.width);
              return [equal, parseFloat(narrow.parentElement.style.getPropertyValue('--pg-short')), width('#p1') - width('#p2')];}"""
        )
        self.assertEqual(got[0], 0)
        self.assertGreater(got[1], 100)
        self.assertEqual(got[1], got[2])

    def test_the_first_list_is_drawn_once_and_a_last_visit_draws_none(self):
        """The people are there when the first list comes, so its cards are made once; a person whose last visit alone
        changed is on no card differently, and one with a new name is."""
        page = self.view(
            """window.madeCards = 0; new MutationObserver(all => all.forEach(one => {
              if (one.target.id === 'pins' && [...one.addedNodes].some(node => node.matches && node.matches('.pin.card'))) madeCards++;
            })).observe(document, {childList: true, subtree: true});"""
        )
        self.assertEqual(page.evaluate("madeCards"), 1)
        self.seen = "2031-01-01 10:00:00"
        page.evaluate("loadPeople()")
        settle(page)
        self.assertEqual(page.evaluate("[madeCards, PEOPLE[0].last_seen]"), [1, self.seen])
        self.name = "새 이름"
        page.evaluate("loadPeople()")
        settle(page)
        self.assertEqual(page.evaluate("madeCards"), 2)

    seen: str | None = None
    name: str | None = None

    def route(self, route):
        """The fixture's routes, with the first person's last visit and name as the test sets them."""
        if (self.seen or self.name) and urlparse(route.request.url).path == "/api/people":
            answer = self.answer(route.request)
            body = json.loads(answer["body"])
            body["people"][0].update({"last_seen": self.seen, **({"name": self.name} if self.name else {})})
            return route.fulfill(**{**answer, "body": json.dumps(body)})
        return super().route(route)


class ManyCards(BrowserBase):
    """A list of three hundred open pins: the one the server holds, answered three hundred times with notes of several
    lengths."""

    COUNT = 300
    # How many cards the first draw left for the browser to lay out at once.
    LAID_OUT = """window.laidOut = []; new MutationObserver(all => all.forEach(one => {
        if (one.target.id === 'pins' && one.addedNodes.length > 100) laidOut.push(document.querySelectorAll('#pins .pin.card:not(.lazy)').length);
      })).observe(document, {childList: true, subtree: true});"""
    # Each card's place in the list as it stands, and with every card laid out.
    PLACES = """() => {const cards = [...document.querySelectorAll('#pins .pin.card')], list = document.querySelector('#list');
      const places = () => cards.map(card => Math.round(card.getBoundingClientRect().top + list.scrollTop));
      const guessed = places(); cards.forEach(card => card.classList.remove('lazy')); return [guessed, places()];}"""

    def setUp(self):
        """The one pin the rows are made from."""
        super().setUp()
        add_pin({"file": str(self.main), "page": 1, "lo": 4, "hi": 4, "note": "핀", "frac": [0.2, 0.1, 0.3, 0.03]}, A)

    def route(self, route):
        """The fixture's routes, with the pin list answered as COUNT pins."""
        if urlparse(route.request.url).path != "/api/pins":
            return super().route(route)
        answer = self.answer(route.request)
        row = json.loads(answer["body"])[0]
        rows = [{**row, "id": 1 + i, "note": "긴 메모를 여러 줄로 적는다. " * (1 + i % 9)} for i in range(self.COUNT)]
        return route.fulfill(**{**answer, "body": json.dumps(rows)})

    def test_far_cards_are_not_laid_out_at_once_and_end_at_their_own_heights(self):
        """The first draw leaves a view's worth of the cards to lay out, not all of them; once the page is idle every
        card stands exactly where it stands with all of them laid out."""
        page = self.open(self.COUNT, init=NO_COACH + self.LAID_OUT, **DESKTOP)
        self.assertLess(page.evaluate("laidOut[0]"), 100)
        self.assertGreater(page.evaluate("document.querySelectorAll('#pins .pin.card.lazy').length"), 200)
        guessed, laid_out = page.evaluate(self.PLACES)
        self.assertEqual(guessed, laid_out)

    def test_a_jump_right_after_the_draw_stays_where_it_lands(self):
        """A press that jumps to a card far down the list before its height was read lands on it, and it does not move
        while the heights are read; a reply box opened far down is in a card the browser does not skip."""
        page = self.open(self.COUNT, init=NO_COACH, **DESKTOP)
        landed = page.evaluate(
            """() => {document.querySelectorAll('#pins .lazy').forEach(card => card.classList.remove('lazy'));
              LAZY_IO.disconnect(); document.querySelector('#pins').replaceChildren(); drawPins();
              const lazy = document.querySelectorAll('#pins .pin.card.lazy').length, card = document.querySelector('#pins .pin.card[data-id="250"]');
              jumpToCard(250); return [lazy, card.getBoundingClientRect().top];}"""
        )
        self.assertGreater(landed[0], 200)  # they stood at a guess when the jump was made
        settle(page)
        top = page.evaluate("document.querySelector('#pins .pin.card[data-id=\"250\"]').getBoundingClientRect().top")
        self.assertAlmostEqual(top, landed[1], delta=1)
        self.assertTrue(0 < top < 900, top)
        held = page.evaluate(
            """() => {document.querySelector('#list').scrollTop = 0; document.querySelector('#pins .pin.card[data-id="280"] [data-act=reply-open]').click();
              drawPins(); return document.querySelector('#pins .pin.card[data-id="280"]').matches('.lazy') || !document.querySelector('#pins .reply-box');}"""
        )
        self.assertFalse(held)


if __name__ == "__main__":
    unittest.main()
