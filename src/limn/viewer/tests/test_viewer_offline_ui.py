"""The queued pins on screen (js/offline/view.ts, docs/handbook/viewer.md §끊긴 채 보기와 핀 쌓기).

A pin made while cut off waits in this browser's queue (IndexedDB limnOffline). The person has to see where they already
pinned, which pins are held back and why, and be able to drop one or pin it again. The pure parts - which records draw a
mark, how a record's place and reason are said - run under node on the served source. The screen is read in the real
viewer with records seeded through the shipped queue functions (offAdd, offlineSync): the marks on the page and their
filters (document, build, page, line pins), the panel's section and its rows, [버리기] and its undo in the row's place,
[다시 찍기] putting the note in the composer for the next drag, the desktop status line, and the harsh records the contract
names (an empty quote, a 3,000-character note, a page past the document, another build, a held record with no reason,
another document's record).

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_offline_ui.py
"""

import json
import shutil
import unittest

from helpers import extract_js_fn, run_node
from helpers_browser import BrowserBase, Finger, clock_now, clock_still, settle, until

DESKTOP = {"viewport": {"width": 1440, "height": 900}}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
NO_COACH = "try{localStorage.setItem('pinPrefs',JSON.stringify({coach:{touch:1,mouse:1,sel:1,side:1}}))}catch(e){}"
BUILD = "pages-20260925100000"  # BrowserBase's build

# Seeds the queue with records (each merged over a whole record of the build on screen) through the shipped functions.
SEED = """async recs=>{for(const r of recs){const rec=Object.assign({v:1,label:'Demo',doc:DEFAULT_DOC,build:META.pages_build,
  pt:{w:612,h:792},rect:null,quote:'q',note:'n',kind_req:'fix',assignee:'agent',mentions:[],at:new Date().toISOString(),
  held:false,why:'',sent:false,place:null,lines:null,idem:offlineKey()},r); await offAdd(rec);} await offlineSync(); return OFF.n;}"""
QUEUE = "async()=>(await offAll()).map(r=>r.note)"
MARKS = """()=>[...document.querySelectorAll('.qmark')].map(m=>({page:Number(m.parentElement.dataset.page),held:m.classList.contains('held'),
  left:m.style.left,top:m.style.top,label:m.querySelector('button').getAttribute('aria-label')}))"""
ROWS = """()=>[...document.querySelectorAll('#queue-rows>.qrow')].map(r=>({label:r.getAttribute('aria-label'),held:r.classList.contains('held'),
  why:(r.querySelector('.q-why')||{}).textContent||null,old:!!r.querySelector('.q-old'),go:!!r.querySelector('.q-go'),
  at:(r.querySelector('.q-go,.q-at')||{}).textContent||'',h:Math.round(r.getBoundingClientRect().height),note:r.querySelector('.q-note').textContent}))"""


def node_json(test, js):
    """Run js under node and return what it printed as JSON; skip the calling test when node is missing."""
    if not shutil.which("node"):
        test.skipTest("node not available")
    return json.loads(run_node(js))


STUBS = """
function translate(s){return s;}
function translateTemplate(s,p){return s.replace(/\\{(\\w+)\\}/g,function(_,k){return String(p[k]);});}
"""


class QueueRowsLogic(unittest.TestCase):
    """offUiRows, offUiWhy, offUiPlace, offUiFrac and statusShown, on the served source."""

    def run_js(self, body, *names):
        return node_json(self, STUBS + "\n".join(extract_js_fn(n) for n in names) + "\n" + body)

    def test_a_mark_is_drawn_only_on_this_document_and_build_and_a_page_it_has(self):
        """Of seven records only this document's, drawn on the build on screen, on a page the document has, with a box on
        the page, draw a mark; another document's rows come after this document's, each in the order they were kept."""
        got = self.run_js(
            """
            const B='b1',f=[0.1,0.2,0.3,0.05];
            const all=[{id:1,doc:'cl',build:B,page:1,frac:f},{id:2,doc:'ms',build:B,page:1,frac:f},
              {id:3,doc:'ms',build:'b0',page:1,frac:f},{id:4,doc:'ms',build:B,page:9,frac:f},
              {id:5,doc:'ms',build:B,page:null,frac:null,lines:{file:'a.md',lo:1,hi:2}},{id:6,build:B,page:2,frac:[0.9,0.1,0.3,0.1]},
              {id:7,build:B,page:2,frac:f,held:true},null,'junk'];
            console.log(JSON.stringify(offUiRows(all,'ms','ms',B,2).map(r=>[r.rec.id,r.here,r.mark,r.old,r.lines,r.held])));
            """,
            "offUiFrac",
            "offUiRows",
        )
        self.assertEqual(
            got,
            [
                [2, True, True, False, False, False],
                [3, True, False, True, False, False],  # another build: listed, said, not drawn
                [4, True, False, False, False, False],  # page 9 of 2
                [5, True, False, False, True, False],  # a line pin has no page
                [6, True, False, False, False, False],  # a box past the page's right edge
                [7, True, True, False, False, True],  # no document: the default one, which is on screen
                [1, False, False, False, False, False],  # another document's, last
            ],
        )

    def test_a_held_record_always_says_why_and_a_place_reads_as_a_page_or_lines(self):
        """A held record with an empty reason says the reason held records have; a waiting one says none. A place is
        '3쪽', a line pin's 'intro.md 12–14줄' or '12줄', and nothing when the record says neither. An excerpt is cut at its
        limit with an ellipsis, never inside an emoji."""
        got = self.run_js(
            """
            console.log(JSON.stringify([offUiWhy({held:true,why:''}),offUiWhy({held:true,why:'  '}),offUiWhy({held:true,why:'빌드 없음'}),
              offUiWhy({held:false,why:'x'}),offUiPlace({page:3}),offUiPlace({page:null,lines:{file:'notes/intro.md',lo:12,hi:14}}),
              offUiPlace({page:null,lines:{file:'a.md',lo:12,hi:12}}),offUiPlace({page:0}),offUiPlace({}),
              offUiClip('  a\\n b  ',10),offUiClip('x'.repeat(30),10).length,offUiClip('x'.repeat(8)+'😀😀😀',10).toWellFormed()]));
            """,
            "offUiWhy",
            "offUiPlace",
            "offUiClip",
        )
        self.assertEqual(
            got,
            [
                "위치를 찾지 못했습니다",
                "위치를 찾지 못했습니다",
                "빌드 없음",
                "",
                "3쪽",
                "intro.md 12–14줄",
                "a.md 12줄",
                "",
                "",
                "a b",
                10,
                "xxxxxxxx😀…",
            ],
        )

    def test_a_box_must_lie_on_the_page(self):
        got = self.run_js(
            "console.log(JSON.stringify([[0,0,1,1],[0.1,0.2,0.3,0.4],[0,0,0,0.1],[0.8,0,0.3,0.1],[-0.1,0,0.2,0.2],"
            "[0.1,0.1,NaN,0.1],[0.1,0.1,0.1],'x',null].map(offUiFrac)));",
            "offUiFrac",
        )
        self.assertEqual(got, [True, True, False, False, False, False, False, False, False])

    def test_the_desktop_line_shows_the_kept_pins(self):
        """On the desktop the line keeps the kept pins' item (no chip counts them) and still drops what its chips say."""
        got = self.run_js(
            """
            const K=STATUS_KIND,list=[{kind:K.OFFLINE},{kind:K.QUEUED},{kind:K.STALE},{kind:K.NOTICE}];
            console.log(JSON.stringify([statusShown(list,true).map(i=>i.kind),statusShown(list,false).length]));
            """,
            "statusShown",
        )
        self.assertEqual(got, [["queued", "notice"], 4])


class QueuedPinsScreen(BrowserBase):
    """The real viewer (two pages, build pages-20260925100000) with records seeded into its queue."""

    def view(self, recs=None, lang="ko", **device):
        page = self.open(0, lang=lang, init=NO_COACH, **(device or DESKTOP))
        if recs:
            page.evaluate(SEED, recs)
            settle(page)
        return page

    def three(self):
        return [
            {"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "첫째", "quote": "Line 5"},
            {"page": 1, "frac": [0.2, 0.4, 0.5, 0.05], "note": "둘째"},
            {"page": 1, "frac": [0.2, 0.6, 0.5, 0.05], "note": "셋째", "held": True, "why": "빌드가 없어졌습니다"},
        ]

    def test_an_attempted_save_stays_queued_when_the_lookup_does_not_prove_a_replay(self):
        """A pin number alone in a lookup response must not erase an attempted write."""
        page = self.view([{**self.three()[0], "sent": True}])
        page.route("**/api/pin", lambda route: route.fulfill(json={"id": 42}))
        page.evaluate("offlineFlush()")
        self.assertEqual(page.evaluate(QUEUE), ["첫째"])
        self.assertTrue(page.evaluate("async () => (await offAll())[0].sent"))

    def test_with_no_queue_nothing_is_drawn(self):
        """No record: no mark, no section, and the status line says nothing of kept pins."""
        page = self.view()
        self.assertEqual(page.evaluate(MARKS), [])
        self.assertTrue(page.is_hidden("#sec-queue"))
        self.assertEqual(
            page.evaluate("statusShown(statusList(statusInput()),true).filter(i=>i.kind==='queued').length"), 0
        )

    def test_three_on_one_page_with_one_held(self):
        """Three marks on page 1 at their boxes, the held one apart by its class and its name; the section lists the three
        with their state in words, the held one with its reason; the desktop status line counts them."""
        page = self.view(self.three())
        marks = page.evaluate(MARKS)
        self.assertEqual(
            [(m["page"], m["held"], m["top"]) for m in marks], [(1, False, "20%"), (1, False, "40%"), (1, True, "60%")]
        )
        self.assertEqual(marks[2]["label"], "보류된 핀 — 목록에서 보기")
        self.assertEqual(marks[0]["label"], "쌓인 핀 — 목록에서 보기")
        self.assertTrue(page.is_visible("#sec-queue"))
        self.assertEqual(page.inner_text("#queue-toggle .sec-n"), "3")
        self.assertEqual(page.inner_text("#queue-toggle .q-held-n"), "보류 1")
        rows = page.evaluate(ROWS)
        self.assertEqual(
            [r["label"] for r in rows], ["쌓인 핀: 대기 · 1쪽", "쌓인 핀: 대기 · 1쪽", "쌓인 핀: 보류 · 1쪽"]
        )
        self.assertEqual([r["why"] for r in rows], [None, None, "빌드가 없어졌습니다"])
        self.assertTrue(page.is_visible("#status-wide #status"))
        self.assertEqual(page.inner_text("#status .st-tx"), "오프라인 핀 3개 · 1개는 확인이 필요합니다")
        # the frames let every press through to the page; only their badges take one
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.qmark')).pointerEvents"), "none")
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.qmark')).borderRadius"), "0px")
        # a badge answers 24px round its centre with a mouse, as a saved one does
        self.assertEqual(
            page.evaluate("getComputedStyle(document.querySelector('.qmark-jump'),'::after').width"), "24px"
        )

    def test_harsh_records_do_not_break_the_screen(self):
        """An empty quote, a 3,000-character note, page 9 of 2, another build, a held record with no reason, another
        document's record and a line pin: three marks (the ones drawn on this build and page), seven rows, the long note
        folded, the reasons and the other build said, and the panel not wider than itself."""
        page = self.view(
            [
                {"page": 1, "frac": [0.1, 0.1, 0.3, 0.05], "quote": "", "note": "인용 없음"},
                {"page": 1, "frac": [0.5, 0.1, 0.3, 0.05], "note": "가" * 3000},
                {"page": 9, "frac": [0.1, 0.1, 0.3, 0.05], "note": "뒤 쪽"},
                {"page": 1, "frac": [0.1, 0.5, 0.3, 0.05], "note": "다른 빌드", "build": "pages-20200101000000"},
                {"page": 2, "frac": [0.1, 0.5, 0.3, 0.05], "note": "사유 없음", "held": True, "why": ""},
                {"page": 1, "frac": [0.1, 0.5, 0.3, 0.05], "note": "다른 문서", "doc": "other"},
                # a line pin as offlineQueueSave writes one: no page, no fractions, its lines
                {
                    "lines": {
                        "file": "notes/intro.md",
                        "name": "intro.md",
                        "lo": 12,
                        "hi": 14,
                        "text": "a\nb\nc",
                        "kind": "lines",
                        "scope": None,
                    },
                    "note": "줄 핀",
                },
            ]
        )
        self.assertEqual([(m["page"], m["held"]) for m in page.evaluate(MARKS)], [(1, False), (1, False), (2, True)])
        rows = page.evaluate(ROWS)
        self.assertEqual(
            [r["note"][:5] for r in rows],
            ["인용 없음", "가가가가가", "뒤 쪽", "다른 빌드", "사유 없음", "줄 핀", "다른 문서"],
        )
        self.assertLess(rows[1]["h"], 220)  # three lines of note, not a wall of text
        self.assertEqual(rows[4]["why"], "위치를 찾지 못했습니다")
        self.assertTrue(rows[3]["old"])
        self.assertEqual((rows[2]["at"], rows[2]["go"]), ("9쪽", False))  # no page 9 to go to
        self.assertEqual((rows[5]["at"], rows[5]["go"]), ("intro.md 12–14줄", False))
        self.assertEqual((rows[6]["at"], rows[6]["go"]), ("other1쪽", False))  # an unknown document: named, not a link
        self.assertEqual(page.evaluate("document.querySelectorAll('#queue-rows .q-quote').length"), 6)
        self.assertEqual(
            page.evaluate("(()=>{const l=document.getElementById('list');return l.scrollWidth<=l.clientWidth;})()"),
            True,
        )

    def test_drop_leaves_its_undo_in_place_and_undo_puts_it_back(self):
        """[버리기] takes the record out of the queue and its mark off the page; an undo row stands in its place, its
        [되돌리기] puts the same record back (same id, same note) where it was. Its window ends by itself. Cut off all
        along: a record put back while connected is sent."""
        page = self.view(self.three())
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()")
        page.click("#queue-rows>.qrow:nth-child(2) [data-q=drop]")
        page.wait_for_function("OFF.n===2")
        settle(page)
        self.assertEqual(page.evaluate(QUEUE), ["첫째", "셋째"])
        self.assertEqual(len(page.evaluate(MARKS)), 2)
        kids = page.evaluate(
            "[...document.querySelectorAll('#queue-rows>*')].map(e=>e.dataset.undo?'undo':e.dataset.qid)"
        )
        self.assertEqual(kids[1], "undo")
        self.assertEqual(
            page.evaluate("document.activeElement.dataset.q"), "undo"
        )  # the focus stays where it was pressed
        page.click("#queue-rows [data-q=undo]")
        page.wait_for_function("OFF.n===3")
        settle(page)
        self.assertEqual(page.evaluate(QUEUE), ["첫째", "둘째", "셋째"])
        self.assertEqual(page.evaluate("document.querySelectorAll('#queue-rows>[data-undo]').length"), 0)
        self.assertEqual(len(page.evaluate(MARKS)), 3)
        page.click("#queue-rows>.qrow:nth-child(3) [data-q=drop]")
        page.wait_for_function("OFF.n===2")
        page.wait_for_function("!document.querySelector('#queue-rows>[data-undo]')", timeout=12000)
        self.assertEqual(page.evaluate(QUEUE), ["첫째", "둘째"])

    def test_the_last_drop_keeps_the_section_for_its_undo(self):
        page = self.view([self.three()[0]])
        page.click("#queue-rows [data-q=drop]")
        page.wait_for_function("OFF.n===0")
        settle(page)
        self.assertTrue(page.is_visible("#sec-queue"))
        self.assertTrue(page.is_visible("#queue-rows [data-q=undo]"))
        page.click("#queue-rows [data-q=undo-x]")
        settle(page)
        self.assertTrue(page.is_hidden("#sec-queue"))

    def test_redo_puts_the_note_in_the_composer_for_the_next_drag(self):
        """[다시 찍기] takes the record out and puts its note (and its kind) in the hidden composer; the next drag opens the
        composer with that note. A note already being written is not overwritten."""
        page = self.view(
            [
                {"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "다시 찍을 메모", "kind_req": "question"},
                {"page": 1, "frac": [0.2, 0.4, 0.5, 0.05], "note": "남는 메모"},
            ]
        )
        page.click("#queue-rows>.qrow:nth-child(1) [data-q=redo]")
        page.wait_for_function("OFF.n===1")
        settle(page)
        self.assertEqual(page.input_value("#note"), "다시 찍을 메모")
        self.assertEqual(page.evaluate("KIND_NEW"), "question")
        self.assertTrue(page.is_hidden("#composer"))
        self.assertEqual(page.evaluate(QUEUE), ["남는 메모"])
        box = page.evaluate(
            "(()=>{const r=document.getElementById('p1').getBoundingClientRect();return [r.left,r.top,r.width,r.height];})()"
        )
        x, y = box[0] + box[2] * 0.25, box[1] + box[3] * 0.75
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + box[2] * 0.3, y + box[3] * 0.05, steps=6)
        page.mouse.up()
        page.wait_for_function("!!COMPOSE.current", timeout=8000)
        self.assertEqual(page.input_value("#sel-pop textarea"), "다시 찍을 메모")
        # a note being written now: the other record is not taken back over it
        page.fill("#sel-pop textarea", "쓰는 중")
        page.click("#queue-rows>.qrow [data-q=redo]")
        settle(page)
        self.assertEqual(page.evaluate(QUEUE), ["남는 메모"])
        self.assertEqual(page.input_value("#note"), "쓰는 중")
        self.assertIn("작성 중인 메모가 있습니다", page.evaluate("LINE.map(n=>n.title).join('|')"))

    def test_the_menu_row_says_whether_this_instance_is_kept(self):
        """Following is silent, so [더보기]'s row is where a person sees it is on: nothing at its end for an instance
        never kept, '받아 둠' once the kept record exists."""
        page = self.view()
        self.assertTrue(page.evaluate("document.getElementById('m-offline-n').hidden"))
        page.evaluate("async()=>{await offKeptSet(v=>v||{key:OFF_KEPT,docs:{},old:[]});}")
        page.evaluate("openMore('document')")
        settle(page)
        self.assertEqual(page.inner_text("#m-offline-n"), "받아 둠")
        self.assertTrue(page.is_visible("#m-offline-n"))
        # the next visit reads the record and says so again
        page.reload(wait_until="load")
        page.wait_for_function(
            "typeof OFF!=='undefined'&&OFF.kept!==undefined&&!document.getElementById('m-offline-n').hidden"
        )
        self.assertEqual(page.evaluate("document.getElementById('m-offline-n').textContent"), "받아 둠")

    def test_a_drag_made_while_cut_off_opens_the_composer_and_reports_no_failure(self):
        """The server cannot be reached: the selection stays, the composer opens on it and says the lines are found
        later - not '위치 찾기 실패' beside that. Its place names no file (there is none yet) and it is marked as chosen
        offline, not as a view-only PDF."""
        page = self.view()
        page.route("**/api/pick*", lambda route: route.abort())  # the request never reaches the server
        box = page.evaluate(
            "(()=>{const r=document.getElementById('p1').getBoundingClientRect();return [r.left,r.top,r.width,r.height];})()"
        )
        x, y = box[0] + box[2] * 0.25, box[1] + box[3] * 0.3
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + box[2] * 0.3, y + box[3] * 0.05, steps=6)
        page.mouse.up()
        page.wait_for_function("!!COMPOSE.current&&COMPOSE.current.offline===true", timeout=8000)
        settle(page)
        self.assertEqual(page.inner_text("#c-loc"), "쪽 1 영역")
        self.assertEqual(page.inner_text("#c-page"), "오프라인")
        said = page.evaluate("LINE.map(n=>n.title)")
        self.assertIn("연결이 끊겨 줄은 뒤에 찾습니다", said)
        self.assertEqual([t for t in said if "실패" in t], [], said)
        self.assertNotIn("실패", page.inner_text("#right"))  # nor as a banner in the composer

    def test_a_selection_made_while_known_cut_off_opens_its_note_with_the_panel_folded(self):
        """The server is known to be out of reach, so the pick asks nothing and ends at once. The note still opens by the
        box, as it does online: with the sheet or the panel folded it is the only field there is. A long press on a
        phone, a mouse drag on a desktop."""
        for name, device in (("phone", PHONE), ("desktop", DESKTOP)):
            with self.subTest(name):
                page = self.view(**device)
                page.evaluate("setSide(false)")
                settle(page)
                page.context.set_offline(True)
                page.wait_for_function("offlineNow()", timeout=8000)
                box = page.locator("#p1").bounding_box()
                x, y = box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.1
                if name == "phone":
                    finger = Finger(page.context.new_cdp_session(page)).down(x, y)
                    page.wait_for_function("LONG_PRESS===null&&LONG_PRESS_PICKED!==null", timeout=8000)
                    finger.up()
                else:
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + box["width"] * 0.3, y + 40, steps=6)
                    page.mouse.up()
                page.wait_for_function("!!COMPOSE.current&&COMPOSE.current.offline===true", timeout=8000)
                settle(page)
                self.assertFalse(page.evaluate("SIDE_OPEN"), "the panel stays folded, as it does online")
                self.assertTrue(page.is_visible("#sel-pop textarea"))
                self.assertEqual(page.inner_text("#sel-pop .sp-loc"), "1쪽 · 영역 · 글자 없음")
                self.assertFalse(page.evaluate("COMPOSE.picking"))

    def test_a_save_pressed_before_the_cut_off_selection_stands_is_kept(self):
        """[핀 저장] pressed while the words under the box are still being read waits for the selection, as it waits for
        the server's answer online, and then keeps the pin."""
        page = self.view()
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()", timeout=8000)
        waited = page.evaluate(
            """()=>{document.getElementById('note').value='pressed early';
              pick({page:1,x0:60,y0:60,x1:300,y1:90,frac:[0.1,0.1,0.4,0.04],pdf_build:META.pages_build,doc:DOC});
              savePin(); return !!COMPOSE.pendingSave;}"""
        )
        self.assertTrue(waited)
        page.wait_for_function("OFF.n===1", timeout=8000)
        self.assertEqual(page.evaluate(QUEUE), ["pressed early"])

    def test_two_presses_of_save_while_cut_off_keep_one_pin(self):
        """[핀 저장] pressed again before the queue has answered the first press: one record, not two under two keys
        that reconnecting would write as two pins."""
        page = self.view()
        page.route("**/api/pick*", lambda route: route.abort())
        box = page.evaluate(
            "(()=>{const r=document.getElementById('p1').getBoundingClientRect();return [r.left,r.top,r.width,r.height];})()"
        )
        x, y = box[0] + box[2] * 0.25, box[1] + box[3] * 0.3
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + box[2] * 0.3, y + box[3] * 0.05, steps=6)
        page.mouse.up()
        page.wait_for_function("!!COMPOSE.current&&COMPOSE.current.offline===true", timeout=8000)
        page.fill("#sel-pop textarea", "pressed twice")
        kept = page.evaluate(
            "async () => { const one = savePin(), two = savePin(); await Promise.all([one, two]); return (await offAll()).length; }"
        )
        self.assertEqual(kept, 1)
        self.assertFalse(page.evaluate("COMPOSE.saving"))

    def test_a_record_that_is_not_a_queued_pin_is_left_in_the_store_and_not_drawn(self):
        """A record the store holds that no Limn wrote (isQueuedPin): it is not counted, drawn or sent, and the store
        keeps it as it is - nothing deletes it. The queued pins beside it are drawn as ever."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "real"}])
        got = page.evaluate(
            """async () => {
              await offIn(OFF_STORE, 'readwrite', s => s.add({v: 1, note: 'by hand'}));
              await offlineSync();
              const raw = await offRecords();
              return {n: OFF.n, queue: (await offAll()).map(r => r.note), stored: raw.map(r => r.note).sort(),
                rows: document.querySelectorAll('#queue-rows>.qrow').length};}"""
        )
        self.assertEqual(got, {"n": 1, "queue": ["real"], "stored": ["by hand", "real"], "rows": 1})

    def test_a_write_whose_transaction_is_rolled_back_is_not_a_write(self):
        """The store's request succeeds and its transaction then aborts (the browser out of room at the commit): the
        write answers null, as a refused one does, and nothing is in the queue - so [핀 저장] says it failed instead of
        closing on a pin that is gone."""
        page = self.view()
        got = page.evaluate(
            """async () => {
              const id = await offIn(OFF_STORE, 'readwrite', s => { const r = s.add({v: 1, note: 'rolled back'});
                r.addEventListener('success', () => s.transaction.abort()); return r; });
              return {id, n: (await offAll()).length};}"""
        )
        self.assertEqual(got, {"id": None, "n": 0})

    def test_a_record_that_may_be_on_the_server_is_not_taken_back(self):
        """Sent once with no answer: its pin may exist, and drawn again it would be made twice. [다시 찍기] leaves the
        record in the queue and the composer empty, and says why; [버리기] still works."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "보낸 적 있는 메모", "sent": True}])
        page.click("#queue-rows [data-q=redo]")
        settle(page)
        self.assertEqual(page.evaluate(QUEUE), ["보낸 적 있는 메모"])
        self.assertEqual(page.input_value("#note"), "")
        self.assertIn("서버에 이미 있을 수 있습니다", page.evaluate("LINE.map(n=>n.title).join('|')"))
        page.click("#queue-rows [data-q=drop]")
        page.wait_for_function("OFF.n===0")

    def keep(self, page, note, y=0.2):
        """Press [핀 저장] on a selection made while cut off, once the connection is back: kept, then sent at once."""
        return page.evaluate(
            """([note,y])=>offlineQueueSave({kind:'region',page:1,frac:[0.2,y,0.5,0.05],quote:'q',name:'',offline:true,
              pdf_build:META.pages_build,doc:DOC,rect:{x0:122,y0:792*y,x1:428,y1:792*y+40},levels:[],overlaps:[]},
              note,{kind:'fix',assignee:'agent'},[])""",
            [note, y],
        )

    def test_a_record_dropped_while_its_place_is_asked_for_stays_dropped(self):
        """Another tab of this browser drops the record ([버리기]) while this one asks where its box lies. The refusal
        that comes back does not put the record there again as a held pin."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "버린 핀"}])
        asked = []
        page.route("**/api/pick", lambda route: asked.append(route))
        page.evaluate("void offlineFlush()")
        until(page, lambda: page.evaluate("OFF.flushing") and asked)
        page.evaluate("async()=>{const [rec]=await offAll(); await offDel(rec.id);}")
        asked[0].fulfill(json={"error": "위치를 찾지 못했습니다"})
        page.wait_for_function("!OFF.flushing")
        settle(page)
        self.assertEqual(page.evaluate(QUEUE), [])

    # The undo of a pin just kept, on the pin's own dotted mark.
    KEPT_UNDO = ".qmark>.nt-chip [data-act=notice-act]"

    def cut_off(self, **device):
        """The viewer cut off from the server, its clock still, so an offer's six seconds do not run out on a slow
        machine."""
        page = self.view(clock=clock_now(), **(device or DESKTOP))
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()")
        clock_still(page)
        return page

    def undos(self, page):
        """How many undos stand anywhere on screen."""
        return page.evaluate("[...NOTICES.values()].filter(notice=>notice.undo).length")

    def test_a_kept_pin_offers_its_undo_on_its_mark(self):
        """Right after a pin is kept its own mark holds [되돌리기], with a mouse and on a phone, where the status line is a
        dot. A press takes the record back out of the queue, and the offer goes with the mark."""
        for name, device in (("desktop", DESKTOP), ("phone", PHONE)):
            with self.subTest(device=name):
                page = self.cut_off(**device)
                self.assertTrue(self.keep(page, "되돌릴 핀"))
                undo = page.locator(self.KEPT_UNDO)
                undo.wait_for(state="visible", timeout=8000)
                box = undo.bounding_box()
                self.assertTrue(box["x"] >= 0 and box["x"] + box["width"] <= device["viewport"]["width"], box)
                undo.click()
                until(page, "OFF.n===0")
                self.assertEqual((page.evaluate(QUEUE), self.undos(page)), ([], 0))

    def test_the_status_list_says_a_kept_pin_once(self):
        """The count of kept pins says that they go out later. The offer to undo does not say it a second time there."""
        page = self.cut_off(**PHONE)
        self.assertTrue(self.keep(page, "한 번만"))
        said = page.evaluate("statusList(statusInput()).map(item=>statusText(item,'long').join(''))")
        self.assertEqual([line for line in said if "핀" in line], ["오프라인 핀 1개 · 연결되면 반영합니다"])

    def test_the_offer_stays_on_the_mark_when_the_marks_are_drawn_anew(self):
        """Another pin is kept, or the queue is read again: every mark is drawn anew and the newest one still has its
        offer. The older pin's goes to the status line, as a saved pin's does."""
        page = self.cut_off()
        self.assertTrue(self.keep(page, "첫째"))
        self.assertTrue(self.keep(page, "둘째", y=0.5))
        page.evaluate("offlineSync()")
        self.assertEqual(page.locator(self.KEPT_UNDO).count(), 1)
        newest = page.evaluate("document.querySelector('.qmark:has(>.nt-chip)').dataset.qid")
        self.assertEqual(int(newest), page.evaluate("async()=>(await offAll()).at(-1).id"))
        page.click(self.KEPT_UNDO)
        until(page, "OFF.n===1")
        self.assertEqual(page.evaluate(QUEUE), ["첫째"])

    def test_a_kept_pin_that_was_sent_offers_no_undo(self):
        """The connection was back, so the kept pin went out at once. It is a pin of the server's now, which the offer
        could not take back: the offer goes as the pin leaves the queue."""
        page = self.view(clock=clock_now(), **DESKTOP)
        clock_still(page)
        self.assertTrue(self.keep(page, "이미 보낸 핀"))
        until(page, "OFF.n===0&&!OFF.flushing")
        self.assertEqual(self.undos(page), 0)
        self.assertEqual(page.evaluate("async()=>{await loadPins(); return OPEN_ALL.map(p=>p.note)}"), ["이미 보낸 핀"])

    def test_the_undo_of_a_kept_pin_on_its_way_says_it_was_not_undone(self):
        """[되돌리기] is pressed while the pin's write is out: the server may have the pin. The line says that it was not
        taken back instead of closing as if it had been."""
        page = self.view(clock=clock_now(), **DESKTOP)
        clock_still(page)
        held = []
        page.route("**/api/pin", lambda route: held.append(route))
        self.assertTrue(self.keep(page, "보내는 핀"))
        until(page, lambda: bool(held))
        page.evaluate("noticeAct([...NOTICES.values()].find(notice=>notice.undo).n)")
        until(page, "LINE.some(n=>n.title==='이미 보낸 핀이라 되돌리지 못했습니다')")
        held[0].fallback()
        until(page, "OFF.n===0&&!OFF.flushing")

    def test_a_kept_pin_discarded_in_the_list_leaves_one_undo(self):
        """The person keeps a pin while cut off and discards it in the list. The row's own [되돌리기] is the one undo then:
        the offer on the mark goes with the mark, so no press says that the pin cannot be brought back."""
        page = self.cut_off()
        self.assertTrue(self.keep(page, "버린 핀"))
        page.click("#queue-rows [data-q=drop]")
        until(page, "OFF.n===0")
        self.assertEqual(self.undos(page), 0)
        page.click("#queue-rows [data-q=undo]")
        until(page, "OFF.n===1")
        self.assertEqual(page.evaluate(QUEUE), ["버린 핀"])

    def test_the_undo_of_a_kept_pin_another_tab_discarded_does_not_say_it_was_sent(self):
        """Another tab of this browser discarded the record, which this one has not read yet. Nothing was ever sent: the
        line says the pin is no longer in the list, not that it is on the server to be deleted there."""
        page = self.cut_off()
        self.assertTrue(self.keep(page, "버린 핀"))
        page.evaluate("async()=>{const [rec]=await offAll(); await offDel(rec.id);}")
        page.click(self.KEPT_UNDO)
        until(page, "LINE.some(n=>n.title==='쌓인 핀 목록에 이미 없어 되돌리지 못했습니다')")
        self.assertNotIn("이미 보낸 핀", page.evaluate("LINE.map(n=>n.title).join('|')"))

    # Every operation on the queue fails from here on, as a phone's browser that lost its storage process while the tab
    # was in the background refuses them, until the page is reloaded.
    REFUSE = """OFF.db.transaction=()=>{throw new DOMException('Connection to Indexed Database server lost','UnknownError')}"""

    def test_the_undo_of_a_kept_pin_the_store_refuses_does_not_say_the_pin_is_gone(self):
        """[되돌리기] is pressed when the browser refuses the queue. The pin is still kept and goes out later, so the line
        says that it could not be taken back and why, not that the list no longer holds it, and the list still shows it."""
        page = self.cut_off()
        self.assertTrue(self.keep(page, "남은 핀"))
        page.evaluate("()=>{%s}" % self.REFUSE)
        page.click(self.KEPT_UNDO)
        until(page, "LINE.length>0")
        said = page.evaluate("LINE.map(n=>[n.title,n.desc])")
        self.assertIn(["되돌리지 못했습니다", "이 브라우저가 오프라인 보관을 막고 있습니다"], said)
        self.assertFalse([title for title, _ in said if "이미 없어" in title])
        self.assertEqual((page.evaluate("OFF.n"), page.locator("#queue-rows .qrow").count()), (1, 1))

    def test_a_record_the_store_refuses_to_drop_is_not_said_to_be_dropped(self):
        """[버리기] and [다시 찍기] when the browser refuses the queue: the record is still there and will be sent. Neither
        stands an undo for a drop that did not happen, and the note is not also put in the composer, where it would make
        a second pin."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "못 버린 핀"}])
        page.evaluate("()=>{%s}" % self.REFUSE)
        for act, title in (("drop", "버리지 못했습니다"), ("redo", "다시 찍지 못했습니다")):
            page.click("#queue-rows [data-q=%s]" % act)
            until(page, "LINE.some(n=>n.title==='%s'&&n.desc.includes('보관을 막고 있습니다'))" % title)
            self.assertEqual(page.locator("#queue-rows>[data-undo]").count(), 0)
            self.assertEqual(page.locator("#queue-rows .qrow").count(), 1)
            self.assertEqual(page.input_value("#note"), "")
            page.evaluate("LINE.slice().forEach(n=>noticeClose(n.n))")

    def test_another_person_s_kept_pins_are_neither_shown_nor_counted(self):
        """A shared browser: the notes one person kept while cut off are not another person's to read or to drop, and
        they are still in the store for their writer."""
        page = self.open(0, **DESKTOP)
        n = page.evaluate(SEED, [{"note": "theirs", "by": "carol@example.com"}, {"note": "from an older Limn"}])
        self.assertEqual(n, 1)
        self.assertEqual([row["note"] for row in page.evaluate(ROWS)], ["from an older Limn"])
        self.assertEqual(
            page.evaluate("async()=>(await offRecords()).map(r=>r.note)"), ["theirs", "from an older Limn"]
        )

    def test_a_kept_pin_notes_who_wrote_it(self):
        """A pin kept while cut off carries the login of the person on the screen."""
        page = self.open(0, **DESKTOP)
        self.open_composer(page)
        page.fill("#note", "kept by me")
        page.evaluate("clearInterval(LIGHT_TIMER); setPollFails(2)")
        page.evaluate("async()=>{await savePin();}")
        self.assertEqual(
            page.evaluate("async()=>(await offAll()).map(r=>[r.note,r.by===META.me.login&&!!r.by])"),
            [["kept by me", True]],
        )

    def test_redo_of_a_pin_whose_document_is_gone_says_so_and_keeps_it(self):
        """The document left the instance while the pin waited: there is no page to pin it on again. The press says so
        instead of doing nothing, and the row keeps the note."""
        page = self.open(0, **DESKTOP)
        page.evaluate("clearInterval(LIGHT_TIMER); setPollFails(2)")
        page.evaluate(SEED, [{"note": "on a gone document", "doc": "gone", "held": True, "why": "no such document"}])
        before = page.evaluate("NOTICES.size")
        page.locator("#queue-rows>.qrow").get_by_role("button", name="다시 찍기").click()
        page.wait_for_function("n=>NOTICES.size>n", arg=before)
        self.assertIn("설정에 없는 문서", page.evaluate("[...NOTICES.values()].at(-1).title"))
        self.assertEqual(page.evaluate(QUEUE), ["on a gone document"])
        self.assertEqual(page.input_value("#note"), "")

    def test_a_record_put_back_after_the_connection_returned_is_sent(self):
        """A kept pin is discarded while cut off, and its row's [되돌리기] is pressed once the connection is back. The
        send that the reconnection started found an empty queue, so the undo itself sends the pin. The page's clock stands
        still from the discard on, so the row's offer lasts until the press."""
        page = self.view(clock=clock_now(), **DESKTOP)
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()")
        clock_still(page)
        self.assertTrue(self.keep(page, "되살린 핀"))
        page.click("#queue-rows [data-q=drop]")
        until(page, "OFF.n===0")
        page.context.set_offline(False)
        until(page, "!offlineNow()&&!OFF.flushing")
        page.click("#queue-rows [data-q=undo]")
        until(page, "!document.querySelector('#queue-rows>[data-undo]')&&!OFF.flushing")
        self.assertEqual(page.evaluate(QUEUE), [])
        self.assertEqual(page.evaluate("async()=>{await loadPins(); return OPEN_ALL.map(p=>p.note)}"), ["되살린 핀"])

    def test_a_pin_kept_while_the_queue_is_being_sent_goes_out_too(self):
        """A second pin is kept while the first is on its way. Both are written now; the second does not wait for the
        next time the connection is lost and found."""
        page = self.view()
        asked = []
        page.route("**/api/pick", lambda route: asked.append(route))
        self.assertTrue(self.keep(page, "첫째"))
        until(page, lambda: page.evaluate("OFF.flushing") and asked)
        self.assertTrue(self.keep(page, "둘째", 0.4))
        page.unroute("**/api/pick")
        asked[0].fallback()
        page.wait_for_function("OFF.n===0&&!OFF.flushing")
        self.assertEqual(
            page.evaluate("async()=>{await loadPins(); return OPEN_ALL.map(p=>p.note).sort()}"), ["둘째", "첫째"]
        )

    def test_the_queue_works_again_after_the_browser_closed_its_store(self):
        """The browser may close the store under an open tab (its data cleared, its storage process gone). The next pin
        made while cut off is kept in a store opened again, not refused until the page is reloaded."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "지워진 핀"}])
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()")
        page.context.new_cdp_session(page).send(
            "Storage.clearDataForOrigin", {"origin": page.evaluate("location.origin"), "storageTypes": "indexeddb"}
        )
        self.assertTrue(self.keep(page, "새 핀"))
        self.assertEqual(page.evaluate(QUEUE), ["새 핀"])

    def test_redo_undo_takes_the_note_back_out(self):
        """Cut off, [다시 찍기] and then its row's [되돌리기]: the composer is empty again and the record is in the queue."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "되돌릴 메모"}])
        page.context.set_offline(True)
        page.wait_for_function("offlineNow()")
        page.click("#queue-rows [data-q=redo]")
        page.wait_for_function("OFF.n===0")
        settle(page)
        page.click("#queue-rows [data-q=undo]")
        page.wait_for_function("OFF.n===1")
        settle(page)
        self.assertEqual(page.input_value("#note"), "")
        self.assertEqual(page.evaluate(QUEUE), ["되돌릴 메모"])

    def test_redo_undo_on_another_document_leaves_that_documents_note(self):
        """A take-back's undo pressed after the document changed: the note field is that document's draft, so it is not
        cleared (even holding the same words) and the record is not put back; the line says why."""
        page = self.view([{"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "같은 글"}])
        page.click("#queue-rows [data-q=redo]")
        page.wait_for_function("OFF.n===0")
        settle(page)
        page.evaluate("DOC='other'")  # as after a switch: the field now holds the other document's draft
        page.click("#queue-rows [data-q=undo]")
        settle(page)
        self.assertEqual(page.input_value("#note"), "같은 글")
        self.assertEqual(page.evaluate(QUEUE), [])
        self.assertIn("다른 문서로 옮겨 되돌리지 않았습니다", page.evaluate("LINE.map(n=>n.title).join('|')"))
        self.assertEqual(page.evaluate("document.querySelectorAll('#queue-rows>[data-undo]').length"), 0)
        page.evaluate("DOC=DEFAULT_DOC")

    def test_a_marks_badge_shows_its_row_and_starts_no_selection(self):
        """A mouse press on a mark's badge never starts a box on the page; its click brings the row into view, flashed."""
        page = self.view(self.three())
        page.click(".qmark.held .qmark-jump")
        page.wait_for_function("document.querySelector('.qrow.held').classList.contains('flash')", timeout=4000)
        self.assertEqual(page.evaluate("!!COMPOSE.current||!!document.querySelector('.sel')"), False)

    def test_a_rows_page_link_goes_to_that_page(self):
        page = self.view([{"page": 2, "frac": [0.2, 0.5, 0.5, 0.05], "note": "둘째 쪽"}])
        page.click("#queue-rows .q-go")
        page.wait_for_function("document.getElementById('left').scrollTop>100", timeout=5000)

    def test_pages_drawn_again_get_their_marks_again(self):
        """The page boxes are made anew (a new build, another document, a zoom that rebuilds them): the marks, which went
        with the old boxes, are drawn on the new ones."""
        page = self.view(self.three())
        old = page.evaluate(
            "(()=>{window._p1=document.getElementById('p1'); return document.querySelectorAll('.qmark').length;})()"
        )
        page.evaluate("buildDoc()")
        page.wait_for_function(
            "document.getElementById('p1')!==window._p1&&document.querySelectorAll('#p1 .qmark').length===3",
            timeout=5000,
        )
        self.assertEqual(old, 3)

    def test_phone_lists_them_in_the_sheet_with_touch_sized_actions(self):
        """On a phone the status line already counts the kept pins; the sheet lists them and each action answers 44px."""
        page = self.view(self.three(), **PHONE)
        self.assertIn("오프라인 핀 3", page.inner_text("#status .st-tx"))
        page.evaluate("setSide(true)")
        settle(page)
        self.assertTrue(page.is_visible("#sec-queue"))
        sizes = page.evaluate(
            "[...document.querySelectorAll('#queue-rows .q-acts button')].map(b=>Math.round(b.getBoundingClientRect().height))"
        )
        self.assertEqual(set(sizes), {44})
        hit = page.evaluate("getComputedStyle(document.querySelector('#queue-rows .q-go'),'::after').height")
        self.assertEqual(hit, "44px")
        badge = page.evaluate("getComputedStyle(document.querySelector('.qmark-jump'),'::after').height")
        self.assertEqual(badge, "44px")

    def test_english_screen_reads_english_outside_what_the_person_wrote(self):
        page = self.view(
            [
                {"page": 1, "frac": [0.2, 0.2, 0.5, 0.05], "note": "a note", "quote": "Line 5"},
                {"page": 1, "frac": [0.2, 0.4, 0.5, 0.05], "note": "held", "held": True, "why": ""},
            ],
            lang="en",
        )
        text = page.inner_text("#sec-queue")
        self.assertNotRegex(text, "[가-힣]")
        self.assertIn("Kept pins", text)
        self.assertIn("Held", text)


if __name__ == "__main__":
    unittest.main()
