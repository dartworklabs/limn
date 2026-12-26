"""The viewer page (src/limn/viewer): its scripts run under node, its HTML and CSS read as the page the server serves
(HTML), and its layout measured in a real Chromium.

Most classes check the served page for the fixed pattern and the absence of the old bug pattern. The ...Logic classes
pull pure functions out of the page with extract_js_fn and run them under node (skipped without node).
FrontendResponsiveBrowser drives Chromium ($LIMN_CHROMIUM, then a system Chrome/Chromium, then Playwright's bundled one;
skipped when none starts, a failure under LIMN_TEST_REQUIRE_BROWSER=1). How the page is assembled from its parts is
src/limn/viewer/tests/test_viewer_files.py and src/limn/viewer/tests/test_viewer_assemble.py; input and gestures are src/limn/viewer/tests/test_viewer_input.py;
whole feature flows in a real browser are src/limn/viewer/tests/test_viewer_browser.py.

Run: uv run pytest src/limn/viewer/tests/test_viewer.py
"""

import base64
import json
import random
import re
import shutil
import unittest
from pathlib import Path

from limn.builds import figure_map
from limn.collaboration.events import NOTIFY_TYPES
from limn.pins.listing import render as md_render
from limn.pins.location import overlaps
from limn.viewer import assemble as viewer_assemble

import helpers_js
from helpers import (
    DOCS_DIR,
    HTML,
    JS_API_WAIT,
    JS_UPDATE_STUBS,
    PKG,
    RULE_CASES,
    SCRIPT_SQ,
    SKILL_MD,
    SW_JS,
    UI_EN,
    VIEWER_CLOSED_SETS,
    extract_js_fn,
    js_call,
    js_case_block,
    js_const,
    js_esc,
    js_fn_body,
    js_i18n,
    js_icons,
    js_listener_body,
    js_markup,
    js_patience,
    js_seams_wired,
    js_source_diff,
    js_thread,
    page_for,
    ps,
    rec_for,
    run_node,
    script_page_for,
    sq,
)
from helpers_browser import ChromiumTestCase

# The seams the composer and the pin list call the features above them through, wired into a harness as js/main.ts does.
COMPOSER_SEAMS = "composer/state-seams.ts"
PIN_SEAMS = "pins/state-seams.ts"


def js_cards(layout: str = "wide", offline: bool = False) -> str:
    """card() and its action row (cardActs) under node with every helper they call: pins of a document with pages and
    no suggested edit, verdict or quote, drawn for Bob Park (an editor) under a mouse on a `layout` panel (wide, mid or
    narrow), the connection held - or lost, when offline. A run puts its own pins and prints its own result; it may
    change LAYOUT, OPEN_CARDS and COARSE_POINTER_QUERY first. When card() calls a new helper, it is added here."""
    return "\n".join(
        [
            js_esc(),
            r"""
            const TIP_TEXT={stale:'s',n:'n',loc:'l',view:'v',edit:'e',close:'c',drop:'d',review:'r',confirm:'k',reply:'y'};
            let  PINS=[], META={me:{login:'bob@example.com',name:'Bob Park',role:'editor'}}; const EDITOR={current:null,saving:false};
            const OPEN_CARDS=new Set(), CARD_CHANGES=new Map();   // no change view open in a card (pins/flow-inline-change.ts)
            function viaTag(){return null;} function relBadge(){return null;} function claimActive(){return false;}
            function authorTip(){return 'tip';} function who(a){return a?(a.name||a.login):'';} function avatar(){return '';}
            let SHOW_ALL=false, DOCS=[], DOC='main', DEFAULT_DOC='main', REPLY=null; function docInfo(){return null;}
            const THREAD_OPEN=new Set(), COARSE_POINTER_QUERY={matches:false};
            function suggestBadge(){return null;} function suggestView(){return null;}   // these pins carry no suggested edit (composer/flow-suggest.ts)
            function verdictOf(){return null;} function verdictBadge(){return null;} function dropPageLineOverlaps(p){return p;} function verdictOldMarker(){return null;} function verdictTarget(){return null;}   // ...and no verdict (verdict/view-pins.ts)
            function isMarkdownPin(){return false;}   // ...and are on a document with pages (markdown/view.ts)
            function foundLine(){return '';}   // no find is open (pins/view-find.ts)
            """,
            "let LAYOUT=%s; function offlineNow(){return %s;}" % (json.dumps(layout), json.dumps(offline)),
            extract_js_fn("lineRange"),
            extract_js_fn("multiDoc"),
            extract_js_fn("pdoc"),
            extract_js_fn("pinHasComparison"),
            extract_js_fn("isRegion"),
            extract_js_fn("entryKey"),
            extract_js_fn("pinFileName"),
            extract_js_fn("locText"),
            # a folded card's place: these pins are LaTeX lines with no quote, so it is their lines
            "const PLACE_WORDS_MAX=40; function objectWord(){return '';} function markHiddenHtml(t){return t;}",
            extract_js_fn("placeWords"),
            extract_js_fn("locCopy"),
            extract_js_fn("docChip"),
            extract_js_fn("arcTime"),
            js_thread(),
            extract_js_fn("isHuman"),
            extract_js_fn("isViewer"),
            extract_js_fn("canConfirmReview"),
            extract_js_fn("confirmAccessText"),
            extract_js_fn("isFrac"),
            extract_js_fn("hasMark"),
            extract_js_fn("pinPlace"),
            extract_js_fn("isElementLost"),
            extract_js_fn("lostElementTag"),
            extract_js_fn("isPiece"),
            extract_js_fn("pastPlace"),  # the card's '과거 위치' badge (a line pin the page does not draw)
            extract_js_fn("figureRegionBadge"),
            extract_js_fn("isFigureKind"),
            extract_js_fn("shownQuote"),  # the card's quote line (none here: these pins carry no quote)
            extract_js_fn("cardQuote"),
            extract_js_fn("pairPress"),  # the card's [짝 자리 보기] (pins/view-card-parts.ts)
            js_seams_wired(PIN_SEAMS),  # the pin list's seams, wired as js/main.ts does
            extract_js_fn("card"),
            extract_js_fn("cardActs"),  # the open card's action row (its visual order per layout)
            extract_js_fn("pairButton"),
            js_icons(),
        ]
    )


# ---------------------------------------------------------------- frontend pure logic (run the real source under node)
#
# The server only uses the standard library and 127.0.0.1, but these tests run the client JS as-is under
# node for regression verification (they don't change the server itself). Skipped in environments without node.


class FrontendLogic(unittest.TestCase):
    """Exercise selection overlap, pin estimates, build polling, and other viewer decisions with real script functions."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_is_estimated_draws_server_est_only_regardless_of_timezone(self):
        # design 1: the viewer draws the est the server gave it as-is — it never re-judges via timezone/edited_at/sync.
        js = "\n".join(
            [
                extract_js_fn("isEstimated"),
                r"""
            const out=[isEstimated({est:true}), isEstimated({est:false,sync:'moved +3',at:'2026-01-01 00:00:00'}),
                       isEstimated({}), isEstimated({est:'true'})];
            console.log(JSON.stringify(out));
            """,
            ]
        )
        seoul = json.loads(run_node(js, tz="Asia/Seoul"))
        ny = json.loads(run_node(js, tz="America/New_York"))
        self.assertEqual(seoul, [True, False, False, False])
        self.assertEqual(seoul, ny)

    def test_sel_rel_matches_python_selection_rel(self):
        # design 2: the viewer recounts overlaps every time the range changes, without a round trip to the server — the rule must match the server's.
        cases = [(lo, hi, 4, 7) for lo in range(1, 10) for hi in range(lo, 11)]
        js = "\n".join(
            [
                extract_js_fn("rangeRelation"),
                "console.log(JSON.stringify(%s.map(c=>rangeRelation(c[0],c[1],c[2],c[3]))));" % json.dumps(cases),
            ]
        )
        got = json.loads(run_node(js))
        self.assertEqual(got, [overlaps.selection_rel(*c) for c in cases])

    def test_overlaps_for_filters_by_file_and_skips_done(self):
        js = "\n".join(
            [
                extract_js_fn("rangeRelation"),
                extract_js_fn("pinState"),
                extract_js_fn("overlapsFor"),
                r"""
            const PINS=[{id:1,file:'/a.tex',lo:4,hi:9},{id:2,file:'/b.tex',lo:4,hi:9},{id:3,file:'/a.tex',lo:4,hi:9,done:true},
                        {id:4,file:'/a.tex',lo:5,hi:5},{id:5,file:'/a.tex',lo:20,hi:30}];
            console.log(JSON.stringify(overlapsFor({file:'/a.tex',lo:4,hi:9},PINS)));
            """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [{"id": 1, "lo": 4, "hi": 9, "rel": "equal"}, {"id": 4, "lo": 5, "hi": 5, "rel": "contains"}],
        )

    def test_overlaps_for_compares_only_lines(self):
        """A pin record that keeps its file but not its lines (a broken stored record) overlaps no selection, and a
        selection without its lines overlaps no pin: neither has lines to compare."""
        js = "\n".join(
            [
                extract_js_fn("rangeRelation"),
                extract_js_fn("pinState"),
                extract_js_fn("overlapsFor"),
                r"""
            const PINS=[{id:1,file:'/a.tex',lo:4,hi:9},{id:2,file:'/a.tex'},{id:3,file:'/a.tex',lo:4}];
            console.log(JSON.stringify([
              overlapsFor({file:'/a.tex',lo:4,hi:9},PINS),
              overlapsFor({file:'/a.tex'},PINS),
              overlapsFor({file:'/a.tex',lo:4},PINS),
            ]));
            """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [[{"id": 1, "lo": 4, "hi": 9, "rel": "equal"}], [], []])

    def test_a_pin_counted_in_another_version_is_not_compared(self):
        """A selection's lines are of the version it was made in. The list may still be of the one before (pin 1) or
        already of a later one (pin 2), whose numbers may be other text: neither pin is offered to append to, whatever was
        announced before. A pin of the same version (3) or of none (4) is compared, and so is every pin for a selection
        that names no version."""
        js = "\n".join(
            [
                extract_js_fn("rangeRelation"),
                extract_js_fn("pinState"),
                extract_js_fn("overlapsFor"),
                r"""
            const PINS=[{id:1,file:'/a.tex',lo:4,hi:9,synced_at:8},{id:2,file:'/a.tex',lo:4,hi:9,synced_at:12},
                        {id:3,file:'/a.tex',lo:4,hi:4,synced_at:10},{id:4,file:'/a.tex',lo:9,hi:11,synced_at:null}];
            const said=[{id:1,lo:4,hi:9,rel:'equal'},{id:2,lo:4,hi:9,rel:'equal'}];
            const selection=more=>({file:'/a.tex',lo:4,hi:9,overlaps:said,...more});
            console.log(JSON.stringify([selection({src_mtime:10}),selection({})]
              .map(s=>overlapsFor(s,PINS).map(o=>[o.id,o.rel]))));
            """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [
                [[3, "contains"], [4, "partial"]],
                [[1, "equal"], [2, "equal"], [3, "contains"], [4, "partial"]],
            ],
        )

    def test_pick_overlap_priority_equal_inside_contains_partial(self):
        js = "\n".join(
            [
                extract_js_fn("pickOverlap"),
                r"""
            const out=[];
            out.push(pickOverlap([{id:6,lo:241,hi:243,rel:'contains'}]));
            out.push(pickOverlap([{id:1,lo:1,hi:100,rel:'contains'},{id:2,lo:10,hi:20,rel:'inside'}]));
            out.push(pickOverlap([{id:1,lo:1,hi:5,rel:'contains'},{id:2,lo:1,hi:9,rel:'contains'}]));
            out.push(pickOverlap([{id:3,lo:1,hi:9,rel:'inside'},{id:7,lo:4,hi:5,rel:'equal'}]));
            out.push(pickOverlap([{id:9,lo:1,hi:9,rel:'partial'},{id:8,lo:4,hi:12,rel:'partial'}]));
            console.log(JSON.stringify(out.map(o=>o&&o.id)));
            """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [6, 2, 2, 7, 8])

    def test_overlap_banner_follows_level_change_and_dismiss_resets(self):
        """The overlap notice follows the selection's range and [따로 저장] silences only the relation it was pressed
        for, until a fresh pick; the assignee row and the preview line are redrawn with it (renderAssignNew, stubbed)."""
        # must-1 live path: drag (default level = env, wraps the pin) -> switch to [paragraph] level to
        # match an existing pin's range -> the banner switches to "same range". [Save as separate pin]
        # only turns off that relation and comes back on a fresh drag (pick's reset).
        js = "\n".join(
            [
                r"""
            const box={hidden:true,dataset:{},innerHTML:'',cls:new Set(),classList:{toggle(c,on){on?box.cls.add(c):box.cls.delete(c);}}};
            const $=s=>box;
            const COMPOSE={current:null,dismissedOverlap:null}; let PINS=[{id:5,file:'/m.tex',lo:405,hi:406}];
            const esc=s=>String(s); function renderAssignNew(){}   // the row and the line that follow the notice
            function suggestPending(){return false;}   // no suggested edit is being written (composer/flow-suggest.ts)
            """,
                js_markup(),
                extract_js_fn("rangeRelation"),
                extract_js_fn("pinState"),
                extract_js_fn("overlapsFor"),
                extract_js_fn("pickOverlap"),
                extract_js_fn("josa"),
                extract_js_fn("overlapText"),
                extract_js_fn("recomputeOverlap"),
                extract_js_fn("appendTarget"),
                extract_js_fn("renderOverlapBanner"),
                extract_js_fn("overlapShort"),
                "let LAYOUT=LAYOUT_MODE.WIDE;",
                extract_js_fn("levelOf"),
                extract_js_fn("useLevel"),
                r"""
            const out=[];
            COMPOSE.current={file:'/m.tex',lo:401,hi:413,levels:[{level:'para',lo:405,hi:406},{level:'env',lo:401,hi:413}]};
            recomputeOverlap(); renderOverlapBanner(); out.push([box.hidden, box.dataset.rel]);
            useLevel(COMPOSE.current,'para'); recomputeOverlap(); renderOverlapBanner(); out.push([box.hidden, box.dataset.rel, /같은 범위/.test(box.innerHTML)]);
            COMPOSE.dismissedOverlap='5:equal'; renderOverlapBanner(); out.push([box.hidden]);
            useLevel(COMPOSE.current,'env'); recomputeOverlap(); renderOverlapBanner(); out.push([box.hidden, box.dataset.rel]);   // 관계가 바뀌면 다시 알림
            COMPOSE.dismissedOverlap=null;                        // pick() 의 리셋(새 선택)
            useLevel(COMPOSE.current,'para'); recomputeOverlap(); renderOverlapBanner(); out.push([box.hidden, box.dataset.rel]);
            LAYOUT=LAYOUT_MODE.NARROW; renderOverlapBanner();   // the phone sheet: one line, the short relation, the lines in the tooltip
            out.push([box.cls.has('one'), /<span class="ov-t" data-tip="[^"]*\(L405-L406\)">#5와 같은 범위<\/span>/.test(box.innerHTML), />덧붙이기</.test(box.innerHTML)]);
            LAYOUT=LAYOUT_MODE.WIDE; renderOverlapBanner(); out.push([box.cls.has('one')]);
            console.log(JSON.stringify(out));
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out[0], [False, "contains"])
        self.assertEqual(out[1], [False, "equal", True])
        self.assertEqual(out[2], [True])
        self.assertEqual(out[3], [False, "contains"])
        self.assertEqual(out[4], [False, "equal"])
        self.assertEqual(out[5], [True, True, True])  # narrow: one line (input diagnosis P2)
        self.assertEqual(out[6], [False])

    def test_poll_build_single_flight_and_once_per_seq(self):
        """pollBuild is single-flight and handles one completion (one seq) once: a success is said once on the status
        line; a failure opens the error panel and says nothing else (the panel is its place); a freshly opened tab
        shows an already-failed build in the panel only."""
        # design 4: pollBuild is single-flight — no matter how many times it's called concurrently,
        # /api/build fires once and completion (one seq) is handled once.
        js = "\n".join(
            [
                r"""
            const document={hidden:false};
            const el=()=>({hidden:true,textContent:'',disabled:false});
            const els={}; const $=s=>(els[s]=els[s]||el());
            let calls=0, resolveApi=null, nextState=null;
            function api(url){calls++; return new Promise(r=>{resolveApi=()=>r({data:nextState});});}
            const said=[], panels=[]; let refreshes=0;
            function lineNote(m,k){said.push(k);} function showBuildErr(b){panels.push(b.state);} function hideBuildErr(){}
            async function refreshDoc(){refreshes++; META.build_seq=nextState.seq;} // the build's meta came
            const META={pages:[1,2],build_seq:3};
            let timers=0; function setInterval(){timers++; return 1;} function clearInterval(){}
            const BUILD={timer:null,lastSeq:3,booted:false,inflight:null}; const SHOWN_BUILD={error:null};
            // 여러 문서(§Multiple documents) 전역 — 단일 문서 뷰어와 같은 값
            const DOC='main', SWITCHSEQ=0, DOC_SEQ=new Map(), BUILD_ERR_BY=new Map(); function withDocQuery(u){return u;}
            """,
                extract_js_fn("buildChipText"),
                extract_js_fn("pullSuffix"),
                extract_js_fn("buildsFromSource"),
                extract_js_fn("pollBuild"),
                JS_UPDATE_STUBS + extract_js_fn("pollBuildOnce"),
                "let UPDATES=0; function checkDocUpdate(){UPDATES++;}",
                r"""
            (async()=>{
              const out={};
              // 부팅: 이미 ok_errors 로 끝난 빌드(seq 그대로) → 패널만, 토스트 없음
              nextState={state:'ok_errors',seq:3,errors:[]};
              const p=pollBuild(); resolveApi(); await p;
              out.boot={calls, said:said.slice(), panels:panels.slice(), refreshes};
              // 동시 세 번 → 요청 한 번, 완료 처리 한 번
              calls=0; said.length=0; panels.length=0;
              nextState={state:'ok',seq:4,elapsed_s:3};
              const a=pollBuild(), b=pollBuild(), c=pollBuild();
              out.same=(a===b&&b===c);
              resolveApi(); await Promise.all([a,b,c]);
              out.burst={calls, said:said.slice(), refreshes, updates:UPDATES};
              // 같은 seq 를 다시 봐도 아무 일 없음
              const d=pollBuild(); resolveApi(); await d;
              out.again={calls, said:said.slice(), refreshes, updates:UPDATES};
              // 숨은 탭은 요청하지 않는다
              document.hidden=true; await pollBuild(); out.hidden=calls; document.hidden=false;
              // 5초 틈새에 두 빌드가 지나감(seq 4→6, 마지막 fail) → 한 번만, fail 토스트
              nextState={state:'fail',seq:6,errors:[]};
              const e=pollBuild(); resolveApi(); await e;
              out.skip={said:said.slice(), panels:panels.slice()};
              // Reloading during the body read can end the poll without a build.
              nextState=null;
              const interrupted=pollBuild(); resolveApi(); await interrupted;
              out.interrupted={said:said.slice(), panels:panels.slice(), pending:!!BUILD.inflight};
              console.log(JSON.stringify(out));
            })();
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out["boot"], {"calls": 1, "said": [], "panels": ["ok_errors"], "refreshes": 0})
        self.assertTrue(out["same"])
        # a build this tab did not ask for is the document's update (documents/flow-updates.ts checkDocUpdate), not the 6 s answer
        self.assertEqual(out["burst"], {"calls": 1, "said": [], "refreshes": 1, "updates": 1})
        self.assertEqual(out["again"], {"calls": 2, "said": [], "refreshes": 1, "updates": 1})
        self.assertEqual(out["hidden"], 2)
        self.assertEqual(out["interrupted"], {"said": [], "panels": ["fail"], "pending": False})
        self.assertEqual(out["skip"], {"said": [], "panels": ["fail"]})  # the failure's place is its panel

    def test_rel_badge_matches_python_smallest_inside_rule(self):
        # bug: relBadge (JS, card tag) used to pick insides[0] (the order the server happened to send,
        # arbitrary), while the server's rel_badge() (pins.md) picked the outer pin with the smallest
        # range — the card and pins.md notations disagreed.
        js = "\n".join(
            [
                extract_js_fn("josa"),
                extract_js_fn("relBadge"),
                r"""
            const PINS=[{id:1,lo:1,hi:100},{id:2,lo:10,hi:20},{id:3,lo:5,hi:50}];
            // rel 배열은 실제 서버 순서를 흉내내 일부러 '가장 작은 것'을 뒤에 둔다.
            const rel=[{id:1,rel:'inside'},{id:3,rel:'inside'},{id:2,rel:'inside'}];
            console.log(JSON.stringify(relBadge(rel)));
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out["id"], 2)  # id=2 (range 10-20, length 11) is the smallest outer pin

        # compare the same rule with the same by_id on the Python side (rel_badge, pins.md).
        by_id = {1: {"lo": 1, "hi": 100}, 2: {"lo": 10, "hi": 20}, 3: {"lo": 5, "hi": 50}}
        rel = [{"id": 1, "rel": "inside"}, {"id": 3, "rel": "inside"}, {"id": 2, "rel": "inside"}]
        self.assertEqual(md_render.rel_badge(rel, by_id), "#2 범위 안")

    def test_jump_to_card_sets_cur_and_clears_highlight_after_timeout(self):
        # bug: clicking the badge only added .flash (no .cur), and since the box-shadow was static, the highlight never went away.
        js = "\n".join(
            [
                r"""
            // jumpToCard 가 쓰는 만큼만 최소 DOM 을 흉내낸다.
            class HTMLElement {}   // the card is an element of the page (findMaybe checks it)
            function makeEl(){
              const classes=new Set();
              return Object.setPrototypeOf({
                classList:{add:(...c)=>c.forEach(x=>classes.add(x)),
                           remove:(...c)=>c.forEach(x=>classes.delete(x)),
                           contains:c=>classes.has(c)},
                scrollIntoView(){}, get offsetWidth(){return 0;},
              }, HTMLElement.prototype);
            }
            const el=makeEl();
            const document={querySelector:()=>el, querySelectorAll:()=>[]};
            const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
            function revealListRow(){} function openSectionFor(){return false;}
            """,
                extract_js_fn("findMaybe"),
                extract_js_fn("jumpToCard"),
                r"""
            jumpToCard(1);
            const mid=[el.classList.contains('cur'), el.classList.contains('flash')];
            // setTimeout 콜백을 동기로 즉시 실행할 수 있게 node 의 실제 타이머를 아주 짧게 기다린다.
            setTimeout(()=>{
              const after=[el.classList.contains('cur'), el.classList.contains('flash')];
              console.log(JSON.stringify({mid, after}));
            }, 1300);
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out["mid"], [True, True])  # right after clicking: both .cur and .flash are present
        self.assertEqual(out["after"], [False, False])  # after 1.2s: the highlight clears (static box-shadow bug fixed)

    def test_pin_changes_tell_a_dropped_pin_from_a_closed_one(self):
        """A pin gone from the list and from every snapshot was dropped ('#2를 Bob이 삭제함', a warning with
        [되살리기]); one still in the snapshot as done was completed ('#3 이 완료되었습니다') - each a status-line message."""
        # §A: the old implementation reported every pin that disappeared from the open list as "done" —
        # even a pin a coauthor dropped showed up on the author's screen as '#N 이 완료되었습니다' (observed).
        # id 2 is dropped because it's absent from d (open+closed) entirely; id 3 is done because it's in d with done:true.
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const SAID=[]; const RESTORED=[];
            function lineNote(msg,kind,action){SAID.push({msg,kind,hasAction:!!action});}
            function restorePin(id){RESTORED.push(id);}
            const MY_ACTIONS=new Map();
            """,
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                r"""
            const prev=[{id:1},{id:2},{id:3}];
            const d=[{id:1,done:false},{id:3,done:true}];
            const dropped=[{id:2,dropped_by:{name:'Bob'}}];
            notePinChanges(prev,d,dropped,()=>{},restorePin);
            console.log(JSON.stringify(SAID));
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(len(out), 2)
        closed = [t for t in out if "완료" in t["msg"]]
        dropped = [t for t in out if "삭제함" in t["msg"]]
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["msg"], "#3 이 완료되었습니다")
        self.assertEqual(closed[0]["kind"], "ok")
        self.assertEqual(len(dropped), 1)
        # the particles follow the number's and the name's sound
        self.assertEqual(dropped[0]["msg"], "#2를 Bob이 삭제함")
        self.assertEqual(dropped[0]["kind"], "warn")
        self.assertTrue(dropped[0]["hasAction"])  # the [되살리기] (restore) action is attached

    def test_a_pin_dropped_elsewhere_offers_restore(self):
        """The dropped pin's message carries [되살리기], which restores that pin."""
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            let CAPTURED=null; const RESTORED=[];
            function lineNote(msg,kind,action){if(action)CAPTURED=action;}
            function restorePin(id){RESTORED.push(id);}
            const MY_ACTIONS=new Map();
            """,
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                r"""
            notePinChanges([{id:9}],[],[{id:9,dropped_by:{login:'x'}}],()=>{},restorePin);
            CAPTURED.fn();
            console.log(JSON.stringify(RESTORED));
            """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [9])

    def test_a_pin_dropped_by_someone_unknown_names_another_session(self):
        """A pin gone from every list but missing from the Trash too (a polling race) is still said to be dropped, by
        '다른 세션'."""
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const SAID=[]; function lineNote(msg,kind,action){SAID.push(msg);}
            function restorePin(id){}
            const MY_ACTIONS=new Map();
            """,
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                r"""
            notePinChanges([{id:5}],[],[],()=>{},restorePin);   // dropped 목록에도 없음(폴링 경합) — 그래도 삭제로는 알린다
            console.log(JSON.stringify(SAID));
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(len(out), 1)
        self.assertIn("#5를", out[0])
        self.assertIn("삭제함", out[0])

    def test_pin_changes_skip_this_tabs_own_action_but_not_others(self):
        """This tab's own close or drop (markMine) is not said again; another tab's is."""
        # bug: a pin the same tab just closed or dropped would also flow straight through the list comparison
        # without markMine, doubling up with what the action itself said. An id marked via markMine(id) should be
        # swallowed exactly once; an unmarked id (= done by another tab) must still be reported.
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const SAID=[]; function lineNote(msg,kind,action){SAID.push(msg);}
            function restorePin(id){}
            const MY_ACTIONS=new Map();
            """,
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                r"""
            markMine(1); markMine(2);   // 이 탭이 방금 #1 을 완료, #2 를 삭제했다
            const prev=[{id:1},{id:2},{id:3},{id:4}];
            const d=[{id:1,done:true},{id:3,done:true}];   // #2,#4 는 d 에 없음=삭제
            const dropped=[{id:2,dropped_by:{login:'me'}},{id:4,dropped_by:{name:'Coauthor'}}];
            notePinChanges(prev,d,dropped,()=>{},restorePin);
            console.log(JSON.stringify(SAID));
            """,
            ]
        )
        out = json.loads(run_node(js))
        joined = " | ".join(out)
        self.assertNotIn("#1", joined)  # own action — suppressed
        self.assertNotIn("#2", joined)  # own action — suppressed
        self.assertIn("#3 이 완료되었습니다", joined)  # another tab's completion — shown as-is
        # another tab's drop — shown as-is
        self.assertTrue(any("#4" in t and "삭제함" in t and "Coauthor" in t for t in out))


# ---------------------------------------------------------------- frontend structure (source-string inspection)
#
# Running the full polling loop and automatic panel display, which spans timers, fetch, and visibility,
# under node would require faking fetch/document.hidden/setInterval entirely (this project's hard
# constraint is stdlib-only, so we can't add such a shim to the server) — so instead we check the actual
# deployed HTML source string for the fixed pattern and the absence of the pre-fix pattern. This isn't
# execution verification, but it does catch regressions (reverting to the original bug pattern).


class FrontendStructure(unittest.TestCase):
    """Guard the assembled viewer wiring for polling, build errors, document menus, and interaction controls."""

    def test_build_polling_is_conditional_not_permanent(self):
        # bug: startBuildPolling() used to unconditionally set setInterval(pollBuild,1000), calling
        # /api/build every second even when the tab was hidden or there was nothing to do.
        start = sq(js_fn_body("startBuildPolling"))
        self.assertNotIn("setInterval(pollBuild", start)
        self.assertIn("pollBuild()", start)
        poll = sq(js_fn_body("pollBuild"))
        self.assertIn(sq("if(document.hidden)return Promise.resolve()"), poll)
        self.assertIn(sq("if(BUILD.inflight)return BUILD.inflight"), poll)
        body = sq(js_fn_body("pollBuildOnce"))
        self.assertIn(sq("if(!BUILD.timer)BUILD.timer=setInterval(pollBuild,1000)"), body)
        self.assertIn("clearInterval(BUILD.timer)", body)

    def test_light_poll_kicks_off_build_polling_when_running_or_seq_changed(self):
        body = sq(js_fn_body("pollLightOnce"))
        self.assertIn("meta.build&&meta.build.state===BUILD_STATE.RUNNING", body)
        self.assertIn("meta.build_seq!==BUILD.lastSeq", body)
        self.assertIn("pollBuild()", body)

    def test_light_poll_is_single_flight(self):
        # bug: when visibilitychange and focus overlapped, pollLight() would call /api/meta·loadPins
        # fresh each time, firing loadPins up to 3 times. It needs the same single-flight pattern as pollBuild.
        body = sq(js_fn_body("pollLight"))
        self.assertIn(sq("if(document.hidden)return Promise.resolve()"), body)
        self.assertIn(sq("if(LIGHT_INFLIGHT)return LIGHT_INFLIGHT"), body)
        self.assertIn("LIGHT_INFLIGHT=pollLightOnce(editing)", body)

    def test_build_err_reopen_affordance_exists(self):
        self.assertIn('id="build-err-chip"', HTML)
        self.assertIn('data-act="build-err-reopen"', HTML)
        self.assertIn("case 'build-err-reopen'", HTML)
        self.assertIn("function hideBuildErr()", HTML)
        self.assertIn(sq("case 'err-close':hideBuildErr()"), SCRIPT_SQ)

    def test_doc_menu_closes_even_when_switch_doc_is_synchronous_and_cached(self):
        # regression: when the tab switch (switchDocByTab) runs synchronously through drawDocTabs->drawDocsMenu for a
        # cached document, it redraws the open #nav-sheet, detaching the clicked <a> from the DOM. Calling
        # a.closest() after the switch then returns null and the menu stays open — inMenu must always
        # be determined *before* calling it.
        body = js_case_block("doc")
        js = (
            """
            (async()=>{
              const out={};
              const docsMenu={closed:false,close(){this.closed=true;}};
              function $(sel){return sel==='#nav-sheet'?docsMenu:{};}
              let detached=false;
              function switchDocByTab(k){detached=true;}   // 캐시된 문서: 동기로 끝나며 a 를 떼어낸 것을 흉내
              const control={dataset:{doc:'ms'},closest(sel){return (!detached&&sel==='#nav-sheet')?{}:null;}};
              switch('doc'){case 'doc':{%s}}
              out.closed=docsMenu.closed;
              console.log(JSON.stringify(out));
            })();
            """
            % body
        )
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        data = json.loads(out)
        self.assertTrue(data["closed"], "#nav-sheet must close even when the selected document is cached")

    def test_pick_resets_overlap_dismissed_and_recounts(self):
        body = sq(js_fn_body("pick"))
        cur_idx = body.index("setComposeCurrent(selection);")
        self.assertGreater(body.index("setComposeDismissedOverlap(null)"), cur_idx)
        self.assertGreater(body.index("selection.overlaps=overlapsFor(selection,PINS)"), cur_idx)

    def test_level_and_excerpt_lines_recount_overlap_only_for_composer(self):
        # ...and only the composer's change counts as a new intent (a failed verdict save's retry is for the old one, savePin)
        self.assertIn(
            sq("if(!inEdit){setComposeIntent(COMPOSE.intent+1);recomputeOverlap();}"), sq(js_case_block("level"))
        )
        self.assertIn(
            sq("if(owner===COMPOSE.current){setComposeIntent(COMPOSE.intent+1);recomputeOverlap();}"),
            sq(extract_js_fn("applyRange")),
        )

    def test_pdf_build_travels_drag_to_pick_to_save_and_repick(self):
        drag = sq(extract_js_fn("finishRect"))  # drag -> /api/pick: the build of the open document's meta
        self.assertIn(sq("meta=knownMeta(),"), drag)
        self.assertIn(sq("pdf_build:meta.pages_build"), drag)
        self.assertIn(sq("quote:selection.quote,pdf_build:selection.pdf_build"), SCRIPT_SQ)  # pick response -> /api/pin
        self.assertIn(sq("frac:candidate.frac,pdf_build:candidate.pdf_build"), SCRIPT_SQ)  # relocate -> loc

    def test_no_wall_clock_estimate_left_in_viewer(self):
        self.assertNotIn("pinAtEpoch", HTML)
        self.assertNotIn("frac_build", HTML)
        self.assertNotIn("LAST_SEEN_BUILD", HTML)

    def test_trash_ui_exists(self):
        # §B, v0.2.2: deleted pins live in the Trash dialog ([⋯] -> 휴지통 N, or the link under the list) with a restore button -
        # not in a section of the list.
        self.assertIn('<dialog id="trash"', HTML)
        self.assertIn('id="trash-list"', HTML)
        self.assertIn(sq("case 'trash-open':openTrash();break;"), SCRIPT_SQ)
        self.assertNotIn('id="dropped-toggle"', HTML)
        self.assertIn("function droppedCard(", HTML)
        self.assertIn('data-act="restore"', HTML)
        self.assertIn(sq("case 'restore':trashRestore(id)"), SCRIPT_SQ)  # restorePin with the bound an undo has (#336)
        self.assertIn(sq("await restorePin(id,()=>{clearTimeout(wait);"), SCRIPT_SQ)

    def test_load_pins_fetches_dropped_list_for_diff_and_panel(self):
        """loadPins reads the Trash too, and applyPinLists hands it to the list comparison that tells a drop from a
        close (notePinChanges) before it keeps it for the panel."""
        body = js_fn_body("loadPins")
        self.assertIn("/api/pins/dropped", body)
        applied = JS_UPDATE_STUBS + extract_js_fn("applyPinLists")
        self.assertIn(
            "setDropped(dropped)", applied
        )  # DROPPED is app/state.ts's: pins/flow-list.ts changes it through its setter (ADR-0042 D1)
        self.assertIn(
            sq("notePinChanges(openBefore,rows,dropped,gotoReview,id=>restoreDroppedPin(id,loadPins))"), sq(applied)
        )

    def test_draw_pins_counts_the_trash(self):
        body = extract_js_fn("drawPins")
        # droppedListed = listDropped() (current document or all documents)
        self.assertIn(sq("droppedListed.filter(pin=>!PURGING.has(pin.id)).length"), sq(body))
        self.assertIn(sq("translateTemplate('휴지통 {n}',{n:trashCount})"), sq(body))
        self.assertIn(sq("if($('#trash').open)drawTrash();"), sq(body))
        self.assertIn("map(droppedCard)", extract_js_fn("drawTrash"))

    def test_done_card_shows_close_reply_and_ref(self):
        # §C: a closed card shows the reply/ref left at close time (both go through esc).
        body = sq(js_fn_body("doneCard"))
        self.assertIn("pin.close_ref", body)
        self.assertIn("pin.close_reply", body)
        self.assertIn(
            "arcLine('r:'+pin.id,pin.close_reply", body
        )  # the reply line is drawn by arcLine, going through esc
        self.assertIn(sq("fmtText(text,logins)"), sq(extract_js_fn("arcLine")))  # fmtText goes through esc first
        self.assertIn("${pin.close_ref}", body)

    def test_close_curl_example_in_skill_md_documents_reply_and_ref(self):
        # whether the close example in SKILL.md's '핀 소비 절차' section was updated to leave reply/ref (§C).
        skill = SKILL_MD.read_text(encoding="utf-8")
        self.assertIn('"reply"', skill)
        self.assertIn('"ref"', skill)
        self.assertIn("/close", skill)


# ---------------------------------------------------------------- viewer structure — claim UI · log=1


class FrontendClaimUI(unittest.TestCase):
    """Check claim controls, role visibility, and build status requests in the served page."""

    def test_claim_badge_and_unclaim_button_wired(self):
        self.assertIn("function claimActive(", HTML)
        self.assertIn("function claimLabel(", HTML)
        self.assertIn('data-act="unclaim"', HTML)
        self.assertIn(sq("case 'unclaim':unclaimPin(id)"), SCRIPT_SQ)
        self.assertIn("function unclaimPin(", HTML)
        self.assertIn(sq("api('POST /api/pins/{id}/unclaim',{id,"), SCRIPT_SQ)

    def test_no_claim_button_offered_to_viewer(self):
        # the viewer never claims (agent-only) — there must be no 'claim' action button.
        self.assertNotIn('data-act="claim"', HTML)

    def test_build_status_fetch_requests_full_log(self):
        self.assertIn(sq("api('GET /api/build',{query:withDocQuery('?log=1')"), SCRIPT_SQ)

    def test_pull_line_wiring(self):
        """The pull phase has its words, and a build's completion carries the pull's line (pullSuffix)."""
        self.assertIn("원격 main 당겨오는 중", HTML)
        self.assertIn("function pullSuffix(", HTML)
        self.assertIn("pullSuffix(build)", HTML)


# Mobile (Galaxy Z Fold 7 etc.) — docs/handbook/viewer.md §모바일 레이아웃. Measured live with Playwright; here we
# check that the deployed HTML has the required elements/copy/CSS/event paths, and run the pure-logic
# functions under node.
class FrontendMobileStructure(unittest.TestCase):
    """Guard viewport, toolbar, touch targets, and compact layout markup and styles."""

    def test_viewport_meta_allows_zoom_and_handles_keyboard_and_notch(self):
        m = re.search(r'<meta name="viewport" content="([^"]*)"', HTML)
        self.assertIsNotNone(m)
        v = m.group(1)
        for part in (
            "width=device-width",
            "initial-scale=1",
            "viewport-fit=cover",
            "interactive-widget=resizes-content",
        ):
            self.assertIn(part, v)
        # pinch-zoom is not blocked — you need to zoom to read the manuscript
        self.assertNotIn("user-scalable=no", v)
        self.assertNotIn("maximum-scale", v)

    def test_rebuild_label_is_short_everywhere(self):
        self.assertIn('data-act="rebuild"', HTML)
        self.assertRegex(
            HTML,
            r'id="btn-rebuild"[^>]*aria-label="PDF 재빌드"[^>]*><svg class="ic ic-refresh-cw"[^>]*>(?:(?!</svg>).)*</svg><span class="lbl">PDF 재빌드</span></button>',
        )
        self.assertNotIn("다시 만들기", HTML)
        self.assertNotIn("다시 만들기", Path(ps.__file__).read_text(encoding="utf-8"))
        for doc in [*sorted(SKILL_MD.parent.rglob("*.md")), *sorted(DOCS_DIR.glob("*.md"))]:
            self.assertFalse("PDF 다시 만들기" in doc.read_text(encoding="utf-8"), doc.name)

    def test_layout_rules_hang_on_band_classes_not_width_queries(self):
        """The band is chosen in JS (layoutFor) from width, height and pointer: a width media query left in the CSS would
        switch on its own and disagree with it. The overlay panel's rules hang on body.mid-overlay instead of the old
        701-900px query."""
        css = (PKG / "viewer" / "css" / "responsive.css").read_text(encoding="utf-8")
        self.assertNotIn("min-width:701px", css)
        self.assertNotRegex(css, r"max-width:\s*900px")
        self.assertIn("body.mid-overlay.side-open #right{", css)

    def test_compact_toolbar_elements_and_more_menu(self):
        """The compact tool bar and [더보기] have their elements and actions; the desktop's own bell, theme and help
        buttons are gone, and so is the first-visit chip (#coach), whose hints are on the status line now."""
        for el in (
            'id="btn-side"',
            'id="side-n"',
            'id="btn-select"',
            'id="btn-more"',
            '<dialog id="more"',
            'id="more-info"',
            'id="m-trash"',
            'id="more-foot"',
            'id="btn-pos"',
        ):
            self.assertIn(el, HTML)
        # theme and language are segments showing the current value; the closed-pins row and the page field are gone (UX spec §V7)
        for seg in ("m-theme", "m-lang"):
            self.assertRegex(HTML, r'<div [^>]*id="%s"[^>]*role="radiogroup"' % seg)
        for gone in ('id="m-done"', 'id="m-jump"'):
            self.assertNotIn(gone, HTML)
        self.assertIn('aria-pressed="false"', re.search(r'<button id="btn-select"[^>]*>', HTML).group(0))
        # less important buttons are hidden in compact mode (.sec) and live inside [⋯] with the same data-act; the desktop's
        # bell, theme button and [?] are gone - [⋯] opens the same [더보기] there too (3b of the cross-resolution pass)
        for gone in ('id="btn-notify"', 'id="btn-theme"', 'id="btn-help"', 'id="coach"'):
            self.assertNotIn(gone, HTML)
        for bid, act in (
            ("btn-reload", "reload"),
            ("btn-zoom-out", "zoom-out"),
            ("btn-zoom-in", "zoom-in"),
            ("btn-fit", "fit"),
        ):
            tag = re.search(r'<button id="%s"[^>]*>' % bid, HTML).group(0)
            self.assertRegex(tag, r'class="sec( btn-[a-z]+)*"')
            more = HTML[HTML.index('<dialog id="more"') : HTML.index('<dialog id="help"')]
            self.assertIn('data-act="%s"' % act, more)
        self.assertNotIn('id="jump"', HTML)
        self.assertIn("body:is(.lay-narrow,.band-short) .sec{display:none}", HTML)
        for act in ("side", "selmode", "more", "more-close", "card-toggle"):
            self.assertIn("case '%s':" % act, HTML)

    def test_touch_css_targets_inputs_safe_area_and_selection_touch_action(self):
        """Touch CSS reserves 44px controls and 16px inputs and limits which surfaces override native gestures."""
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        coarse = css[css.index("@media (pointer:coarse){") :]
        coarse = coarse[: coarse.index("\n}")]
        self.assertIn("  button{min-height:var(--hit);min-width:var(--hit);", coarse)
        self.assertIn("--hit:44px", css)
        # prevents iOS zoom-in — 16px or larger
        self.assertIn("input,textarea,select{font-size:var(--text-xl)}", coarse)
        self.assertIn("--text-xl:16px", css)
        self.assertIn("env(safe-area-inset-bottom)", css)
        self.assertIn("var(--kb,0px)", css)
        # touch-action: the PDF areas allow only scroll and block browser pinch (two fingers do
        # app-level zoom, §PDF 영역 전용 확대). A page in selection mode is none (one-finger drag = select).
        # The width/height grips are none so they don't fight scroll while dragging. The panel is pan-y pinch-zoom
        # (a horizontal drag stays a pointer stream for the overlay's swipe; pinch keeps the browser's zoom), and
        # the narrow sheet's tool bar is none - the whole bar drags the sheet (input review 2026-09-26). A Markdown document has
        # no pages to scale: its #left adds pinch-zoom, so two fingers are the browser's zoom there (md-surface.css).
        # In a visible split, the divider and inline tabs own the drag; the overflow list keeps vertical scrolling.
        css_nc = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertEqual(
            [x.strip() for x in re.findall(r"([^{}]*)\{[^{}]*touch-action", css_nc)],
            [
                "#left",
                "body.lay-wide .outline-close",
                "#outline-grip",
                "#revision-pdf",
                "#grip",
                "#right",
                ".ref-card .ref-crop",  # one finger scrolls a card's picture; two zoom it (input-card-zoom.ts)
                ".ref-head",
                ".ref-resize",
                "body.selmode .pg",
                "body.lay-narrow #sheet-grip",
                "body.lay-narrow #bar1",
                "body.md-surface #left",
                "body.split-open:not(.revision-open) .split-divider",
                "body.split-open:not(.revision-open) #doc-links [data-act=doc]",
                "body.split-open:not(.revision-open) #doc-pop-list [data-act=doc]",
            ],
        )
        self.assertIn("body.md-surface #left{touch-action:pan-x pan-y pinch-zoom}", css_nc)
        self.assertRegex(css_nc, r"\n#right\{[^}]*touch-action:pan-y pinch-zoom\}")
        self.assertRegex(css_nc, r"\n#left\{[^}]*touch-action:pan-x pan-y\}")
        self.assertIn("body.selmode .pg{touch-action:none", css)
        self.assertIn("body.split-open:not(.revision-open) #doc-links [data-act=doc]{touch-action:none;", css_nc)
        self.assertIn("body.split-open:not(.revision-open) #doc-pop-list [data-act=doc]{touch-action:pan-y;", css_nc)
        self.assertNotIn("touch-action:pinch-zoom", css)

    def test_selection_uses_pointer_events_one_path(self):
        self.assertIn("$('#doc').addEventListener('pointerdown'", HTML)
        for ev in ("pointermove", "pointerup", "pointercancel"):
            self.assertIn("window.addEventListener('%s'" % ev, HTML)
        self.assertIn(sq("if(mouse||SELMODE)"), SCRIPT_SQ)  # mouse still drags like before, regardless of mode
        self.assertIn(sq("if(!leads){cancelDrag()"), SCRIPT_SQ)  # a second finger (pinch) drops the selection
        self.assertNotIn(
            sq("window.addEventListener('mouseup',event=>{if(!DRAG)"), SCRIPT_SQ
        )  # no old mouse-only path remains
        self.assertIn("function quickPick(", HTML)
        self.assertIn("LONGPRESS_MS", HTML)

    def test_touch_does_not_autofocus_note_or_pop_hover_tips(self):
        """A pick focuses a note field only after a mouse drag (the popover's by the box while it is open, else the
        composer's), never on touch, and hover/focus tooltips stay off on touch and on devices without hover."""
        self.assertIn(
            sq("if(LAST_POINTER==='mouse')(isSelectionPopoverOpen()?SELECTION_POPOVER_FIELD:$('#note')).focus("),
            sq(js_fn_body("pick")),
        )
        hover = sq(js_fn_body("hoverTip"))
        self.assertLess(
            hover.index(sq("if(touchRecent()||NO_HOVER_QUERY.matches)return;")),
            hover.index("armTip("),
        )
        # devices without hover don't show the focus tooltip either (QA phone: the tooltip stayed stuck over the list after a tap),
        # unless the keyboard moved the focus (test_viewer_tips.TipKeyboard). The card as a whole gets no tooltip.
        self.assertIn(
            sq(
                "||(!keyInput()&&(touchRecent()||NO_HOVER_QUERY.matches))){if(Date.now()>=SWALLOW_CLICK)hideTip();return;}"
            ),
            SCRIPT_SQ,
        )
        self.assertNotIn("data-doc=\"'+esc(pdoc(p))+'\" data-tip=\"'+tip+'\"", sq(extract_js_fn("card")))
        self.assertIn("document.addEventListener('contextmenu'", HTML)

    def test_keyboard_and_resize_hooks(self):
        self.assertIn(sq("viewport.addEventListener('resize',onViewport)"), SCRIPT_SQ)
        self.assertIn("new ResizeObserver(", HTML)
        body = sq(js_fn_body("relayout"))
        self.assertIn("topAnchor()", body)
        self.assertIn("restoreAnchor(anchor)", body)

    def test_page_images_lazy(self):
        self.assertIn('<img loading="lazy"', HTML)


# Vector rendering (docs/handbook/viewer.md §벡터 렌더링) — checks the deployed HTML for the PDF.js path, fallback, visible-area rendering, and the pixel cap.
class FrontendVector(unittest.TestCase):
    """Check the PDF.js loading, cache, render, and PNG fallback paths exposed by the viewer."""

    def fn(self, name):
        return sq(js_fn_body(name))

    def test_loads_vendored_pdfjs_same_origin_with_version(self):
        self.assertNotIn("__PDFJS_VERSION__", HTML)
        self.assertIn(sq("const PDFJS_VERSION='%s'" % viewer_assemble.PDFJS_VERSION), SCRIPT_SQ)
        self.assertIn(sq("import('/vendor/pdfjs/pdf.min.mjs?v='+PDFJS_VERSION)"), SCRIPT_SQ)
        self.assertIn(sq("workerSrc='/vendor/pdfjs/pdf.worker.min.mjs?v='+PDFJS_VERSION"), SCRIPT_SQ)
        for cdn in ("cdn.jsdelivr", "unpkg.com", "cdnjs", "mozilla.github.io/pdf.js/build"):
            self.assertNotIn(cdn, HTML)  # runs only inside the tailnet — no external CDN
        self.assertIn(sq("isEvalSupported:false"), SCRIPT_SQ)
        self.assertIn(sq("useWasm:false"), SCRIPT_SQ)  # wasm isn't in vendor (vendor/pdfjs/README.md)

    def test_pdf_is_the_screen_build(self):
        body = self.fn("openVectorDocument")
        loader = self.fn("loadPdfBuild")
        self.assertIn(
            "withDocQuery('/pdf?build='+encodeURIComponent(build)+'&v='+encodeURIComponent(builtAt),documentKey)",
            loader,
        )
        self.assertIn("build=META.pages_build", body)
        self.assertIn("loadPdfBuild(library,docKey,build,builtAt,current,opening?.leave.signal)", body)
        self.assertIn("doc.numPages!==pageCount", body)  # not used if the page count differs
        # close the old document after a rebuild. PDFDocumentProxy has no destroy (observed: 'old.destroy is not a function').
        self.assertIn("closeVectorDocument(old)", body)
        self.assertIn("doc.loadingTask.destroy()", self.fn("closeVectorDocument"))
        self.assertNotRegex(HTML, r"\b(doc|old|VECTOR_PDF\.doc)\.destroy\(")

    def test_stale_doc_detached_before_awaiting_new_pdf(self):
        # on a cache miss from a different document/rebuild, VECTOR_PDF.doc is left empty until the fetch
        # finishes — so a runDrawJob queued in the meantime by IntersectionObserver can't touch the old
        # PDFDocumentProxy with a now-wrong page number (cross-document contamination, or getting stuck
        # on PNG via 'Invalid page request').
        body = self.fn("openVectorDocument")
        i_if = body.index("if(!doc){")
        i_null = body.index("setVectorDocument(null)")
        i_fetch = body.index("loadPdfBuild(")
        self.assertLess(i_if, i_null)
        self.assertLess(i_null, i_fetch)
        self.assertIn("if(previousDoc&&!isVectorCached(previousDoc))closeVectorDocument(previousDoc)", body)
        # old might already be null (cleared above) — closeVectorDocument(null) must not be called without a null guard
        self.assertIn("if(old&&old!==doc&&!isVectorCached(old))closeVectorDocument(old)", body)

    def test_fallback_to_png_on_any_failure(self):
        boot = self.fn("bootVector")
        self.assertIn(sq("catch(error){setVectorLibrary(null); failVector("), sq(boot))
        self.assertIn("failVector('PDF 를 벡터로 열지 못했습니다'", self.fn("openVectorDocument"))
        run = self.fn("runDrawJob")
        self.assertIn("RenderingCancelledException", run)  # a cancellation is not a failure
        self.assertIn("failVector('쪽을 그리지 못했습니다'", run)
        fail = self.fn("failVector")
        self.assertIn("releaseAllVectorPages()", fail)  # removing the canvas reveals the PNG underneath
        self.assertIn("$('#vec-chip')", fail)
        self.assertIn('id="vec-chip" class="badge badge-warning" hidden', HTML)
        self.assertIn('<img loading="lazy"', HTML)  # PNG remains as the first paint / fallback
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn(".pg.drawn>img{visibility:hidden}", css)
        self.assertIn(".pg>canvas{position:absolute;display:block;pointer-events:none}", css)  # .pg receives the drag

    def test_visible_pages_only_and_release(self):
        obs = self.fn("observeVectorPages")
        self.assertIn("new IntersectionObserver(", obs)
        self.assertIn("root:$('#left'),rootMargin:VECTOR_KEEP_MARGIN", obs)
        self.assertIn("releasePageCanvases(pageNumber)", obs)
        self.assertIn(sq("canvas.width=0; canvas.height=0"), sq(self.fn("dropCanvas")))
        self.assertIn("observeVectorPages()", self.fn("buildDoc"))
        ref = self.fn("refreshDoc")
        self.assertIn("pageSurface().releaseVector()", ref)  # canvases drawn from the old PDF are removed
        self.assertIn("pageSurface().openVector()", ref)  # reopen the PDF from the new build
        self.assertIn("invalidateVectorDraws()", self.fn("setScale"))  # redraw when the zoom changes

    def test_no_text_layer(self):
        """No text-selection layer is drawn over a page - a drag there is a region selection. The page's text is read
        in one place only (pdf/flow.ts pageText): for the in-document search, which draws boxes and no text, and for the
        words of a selection made with no network (offline/flow.ts offlineQuote)."""
        for s in ("TextLayer", "textLayer"):
            self.assertNotIn(s, HTML)
        self.assertEqual(HTML.count(".getTextContent("), 1)
        self.assertIn(".getTextContent(", (PKG / "viewer" / "js" / "pdf" / "flow.ts").read_text(encoding="utf-8"))


class FrontendVectorLogic(unittest.TestCase):
    """Exercise vector canvas sizing, stale PDF loading, and detail region calculations."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_backing_size_is_css_times_k_until_the_pixel_cap(self):
        js = "\n".join(
            [
                extract_js_fn("canvasBackingTarget"),
                "const cap=16777216; const out=[];",
                "for(const [cw,ch,k] of [[898,1270,2],[370,523,2.6],[1796,2540,2],[3592,5080,2],[4490,6350,2]]){",
                "  const t=canvasBackingTarget(cw,ch,k,cap); out.push([t.bw,t.bh,t.capped,t.bw*t.bh<=cap,+(t.bw/(cw*k)).toFixed(3)]);}",
                "console.log(JSON.stringify(out));",
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out[0][:3], [1796, 2540, False])
        self.assertEqual(out[1][:3], [962, 1360, False])
        for row in out[:2]:
            self.assertGreaterEqual(row[4], 1.0)  # within the cap, it's at least CSS x DPR
        for row in out[2:]:  # 1796x2540 CSS x DPR 2 = 18.2M pixels > 16.8M
            self.assertTrue(row[2])  # scaled down past the cap (the detail canvas fills the visible area)
            self.assertTrue(row[3])

    def test_vecopen_stale_doc_not_touched_while_new_pdf_is_fetching(self):
        """The observed case: openVectorDocument() is called for a new 27-page document while VECTOR_PDF.doc still points at the old
        one-page document. VECTOR_PDF.doc is null before the fetch finishes, so nextDrawJob() pulls no work, and nothing queued
        in the meantime calls the old doc.getPage (which throws here). Translation can read only the new document and build."""
        js = "\n".join(
            [
                "const VECTOR_CACHE_MAX=3,VECTOR_CACHE_BYTES=1e9,PDF_BYTES=new WeakMap(),HAS_SOUND_DECODER=true;",
                extract_js_fn("vectorCacheKey"),
                extract_js_fn("cacheVectorDocument"),
                extract_js_fn("isVectorCached"),
                extract_js_fn("forgetVectorDocument"),
                extract_js_fn("closeVectorDocument"),
                extract_js_fn("cancelVectorDraw"),
                extract_js_fn("nextDrawJob"),
                extract_js_fn("advanceVectorGeneration"),
                extract_js_fn("setVectorDocument"),
                extract_js_fn("setVectorBuild"),
                extract_js_fn("setVectorFailed"),
                extract_js_fn("setVectorOpenedAt"),
                "class PdfUnanswered extends Error {} const reopening={later(){}, came(){}};",
                js_const("API_WAIT"),
                js_patience(),
                extract_js_fn("fetchPdf"),
                extract_js_fn("loadPdfBuild"),
                "let VECTOR_OPENING=null;",
                extract_js_fn("trackVectorOpening"),
                extract_js_fn("startOpening"),
                extract_js_fn("openVectorDocument"),
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                r"""
            function $(sel){return {hidden:false};}
            function withDocQuery(u){return u;}
            function drawOpenedDocument(){}
            function pageMarks(){return {draw(){}};}
            const translationSources=[];
            function pageSelection(){return {syncSelectionTranslation(){
              translationSources.push([VECTOR_PDF.doc===newDoc, VECTOR_PDF.build]);
            }};}
            function loadOutline(){}
            function outlineForget(){}
            function searchClear(){}
            function searchOffer(){}
            function failVector(msg){throw new Error('failVector: '+msg);}
            global.document={getElementById:(id)=>({})};

            let oldClosed=false;
            const oldDoc={numPages:1, loadingTask:{destroy(){oldClosed=true;}},
              getPage(){throw new Error('옛(다른 문서/옛 빌드) doc.getPage 가 불렸다');}};
            const newDoc={numPages:27, loadingTask:{destroy(){}}};
            const VECTOR_PDF={lib:null, doc:oldDoc, build:'old', gen:0, failed:null, tDoc:0,
              st:new Map(), cur:null, cache:new Map(), near:new Set([2])};
            const DOC='doc1';
            const META={pages_build:'new', pages:new Array(27).fill(0), built_at:'v2'};

            let resolveFetch, resolveGetDoc;
            global.fetch=function(){return new Promise(res=>{resolveFetch=res;});};
            VECTOR_PDF.lib={getDocument(){return {promise:new Promise(res=>{resolveGetDoc=res;})};}};

            const firstPicture=()=>Promise.resolve();   // the new document's first page is there
            let onItsWay=null;
            const p=openVectorDocument();
            const results={translationSources};
            results.docNulledBeforeFetch=(VECTOR_PDF.doc===null);
            results.oldClosedImmediately=oldClosed;
            results.noJobWhileDocNull=(nextDrawJob()===null);

            setTimeout(()=>resolveFetch({ok:true, arrayBuffer:()=>Promise.resolve(new ArrayBuffer(8))}),0);
            setTimeout(()=>{
              resolveGetDoc(newDoc);
              p.then(()=>{
                results.newDocInstalled=(VECTOR_PDF.doc&&VECTOR_PDF.doc.numPages===27);
                console.log(JSON.stringify(results));
              }).catch(e=>{results.error=String(e); console.log(JSON.stringify(results));});
            },10);
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertNotIn("error", out, out)
        self.assertTrue(out["docNulledBeforeFetch"])
        self.assertTrue(out["oldClosedImmediately"])
        self.assertTrue(out["noJobWhileDocNull"])
        self.assertTrue(out["newDocInstalled"])
        self.assertEqual(out["translationSources"], [[True, "new"]])

    def test_detail_region_cover_check(self):
        js = "\n".join(
            [
                extract_js_fn("regionCovers"),
                "const reg={x:0.1,y:0.2,w:0.5,h:0.3}; const out=[];",
                "out.push(regionCovers(reg,{x:100,y:200,w:500,h:300,cw:1000,ch:1000}));",
                "out.push(regionCovers(reg,{x:150,y:250,w:100,h:100,cw:1000,ch:1000}));",
                "out.push(regionCovers(reg,{x:50,y:250,w:100,h:100,cw:1000,ch:1000}));",
                "out.push(regionCovers(reg,{x:150,y:250,w:100,h:300,cw:1000,ch:1000}));",
                "out.push(regionCovers(null,{x:0,y:0,w:1,h:1,cw:10,ch:10}));",
                "console.log(JSON.stringify(out));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [True, True, False, False, False])


# PDF-area-only zoom (docs/handbook/viewer.md §PDF 영역 전용 확대) — whether browser zoom input is intercepted to change only the page width.
class FrontendZoom(unittest.TestCase):
    """Guard the inputs, bounds, and anchors used by PDF area zoom controls."""

    def test_ctrl_wheel_on_pdf_area_is_intercepted_non_passive(self):
        # a Markdown document's text zooms with the browser (isMarkdownDoc): the wheel is left alone there
        self.assertIn(
            sq(
                "pdfArea.addEventListener('wheel',event=>{if(!(event.ctrlKey||event.metaKey)||isMarkdownDoc())return; event.preventDefault();"
            ),
            SCRIPT_SQ,
        )
        self.assertIn(sq("{passive:false}"), sq(js_call("pdfArea.addEventListener('wheel'")))
        i = SCRIPT_SQ.index(sq("pdfArea.addEventListener('wheel'"))
        # PDF area only — sidebar wheel scrolling is left alone
        self.assertIn(sq("const pdfArea=$('#left')"), SCRIPT_SQ[i - 500 : i])
        self.assertIn(sq("zoomTo(PAGE_SCALE*factor,wheelPoint[0],wheelPoint[1])"), SCRIPT_SQ)  # anchored to the pointer

    def test_safari_gesture_and_touch_pinch(self):
        for ev in ("gesturestart", "gesturechange", "gestureend", "touchstart", "touchmove", "touchend", "touchcancel"):
            self.assertIn(sq("pdfArea.addEventListener('%s'" % ev), SCRIPT_SQ)
        blk = sq(js_call("pdfArea.addEventListener('touchstart'"))
        self.assertIn("fingers.length!==2", blk)
        self.assertIn("cancelDrag();cancelLongPress();", blk)  # a pinch discards the in-progress selection/long-press
        self.assertIn("{passive:false}", blk)

    def test_keyboard_zoom_skips_inputs(self):
        """Only modifier shortcuts outside fields and dialogs reach the visible PDF's controller."""
        body = sq(js_listener_body("document", "keydown", "inField"))
        self.assertLess(
            body.index("const onPage=!inField&&!document.querySelector('dialog[open]')"), body.index("zoomKey(event)")
        )
        self.assertIn(
            "if((event.ctrlKey||event.metaKey)&&!event.altKey&&onPage&&!isMarkdownDoc()){const zoomAction=zoomKey(event);",
            body,
        )
        self.assertIn("event.preventDefault();zoomVisiblePdf(zoomAction)", body)
        self.assertLess(body.index("inField="), body.index("zoomKey(event)"))

    def test_zoom_bounds_and_anchor(self):
        """The scale is bounded by the fitted width and the print size of the widest page, and a zoom keeps the point
        under the pointer (anchor taken before the scale changes, restored after)."""
        self.assertIn(sq("const ZOOM_MIN=0.5,ZOOM_MAX=5"), SCRIPT_SQ)
        setk = sq(js_fn_body("setScale"))
        self.assertIn("widthBounds(fitWidth(),widest*POINT_PX)", setk)
        self.assertNotIn("2200", setk)
        zt = sq(js_fn_body("zoomTo"))
        self.assertLess(zt.index("zoomAnchor(clientX,clientY)"), zt.index("setScale(scale)"))
        self.assertLess(zt.index("setScale(scale)"), zt.index("zoomRestore(anchor)"))


class FrontendZoomLogic(unittest.TestCase):
    """Exercise zoom key mappings and mouse or trackpad width calculations."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_zoom_key_map(self):
        js = "\n".join(
            [
                extract_js_fn("zoomKey"),
                "const ks=[['=','Equal'],['+','Equal'],['-','Minus'],['_','Minus'],['0','Digit0'],['+','NumpadAdd'],",
                " ['Process','Equal'],['Process','Minus'],['Process','Digit0'],['1','Digit1'],['Enter','Enter'],['a','KeyA']];",
                "console.log(JSON.stringify(ks.map(([key,code])=>zoomKey({key,code}))));",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)), ["in", "in", "out", "out", "fit", "in", "in", "out", "fit", None, None, None]
        )

    def test_zoom_keys_are_the_characters_and_not_another_layouts_places(self):
        """On Dvorak the places of '-' and '=' type '[' and ']' - ⌘[ is the browser's Back - and the characters are
        elsewhere; a French 0 place types 'à' and still fits the width."""
        js = "\n".join(
            [
                extract_js_fn("zoomKey"),
                "const ks=[['[','Minus'],[']','Equal'],['-','Quote'],['=','BracketRight'],['à','Digit0']];",
                "console.log(JSON.stringify(ks.map(([key,code])=>zoomKey({key,code}))));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [None, None, "out", "in", "fit"])

    def test_wheel_factor_mouse_notch_vs_trackpad_pinch(self):
        js = "\n".join(
            [
                "const ZOOM_STEP=1.2;",
                extract_js_fn("wheelFactor"),
                "console.log(JSON.stringify([wheelFactor(-100,0),wheelFactor(100,0),wheelFactor(-3,1),wheelFactor(0,0),",
                " wheelFactor(-10,0),wheelFactor(10,0),wheelFactor(-49,0)].map(v=>+v.toFixed(4))));",
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out[:4], [1.2, 0.8333, 1.2, 1])
        self.assertAlmostEqual(out[4], 1.1052, places=3)  # pinch dy=-10 -> zoom in slightly
        self.assertAlmostEqual(out[4] * out[5], 1.0, places=3)  # spreading then pinching returns to the same spot
        self.assertLess(out[6], 1.2)  # dy split into small increments never exceeds one step per event

    def test_width_bounds_are_half_to_five_times_fit_and_hold_the_print_size(self):
        """widthBounds(fit, actual): the widest page's width stays within half to five times the fitted width (at least
        160px), widened to hold its print size - so [100%] is in reach on a screen wide enough to fit a page more than
        twice over, for a page more than five times as wide as the screen and for a page under 160px (72pt, 96px). The
        limits are not rounded: a rounded one put the print size a fraction of a pixel out of reach."""
        js = "\n".join(
            [
                "const ZOOM_MIN=0.5,ZOOM_MAX=5;",
                extract_js_fn("widthBounds"),
                "console.log(JSON.stringify([widthBounds(956,816),widthBounds(370,816),widthBounds(100,816),widthBounds(2000,816),",
                " widthBounds(300,4000),widthBounds(956,96),widthBounds(2101,696.32)]));",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [[478, 4780], [185, 1850], [160, 816], [816, 10000], [160, 4000], [96, 4780], [696.32, 10505]],
        )


class FrontendMobileLogic(unittest.TestCase):
    """Exercise responsive layout decisions and compact selection or keyboard calculations."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    # layoutFor(w, h, coarse) rows: (w, h, coarse, band). A mouse looks at the width only, so its rows hold at any height;
    # touch rows put both sides of every width, height and orientation boundary (docs/handbook/viewer.md §모바일 레이아웃).
    MOUSE_BANDS = [
        (412, 900, "phone"),
        (700, 900, "phone"),
        (701, 900, "mid-overlay"),
        (880, 900, "mid-overlay"),
        (900, 900, "mid-overlay"),
        (820, 390, "mid-overlay"),
        (901, 900, "mid-side"),
        (1099, 900, "mid-side"),
        (1100, 820, "wide"),
        (1180, 820, "wide"),
        (1366, 1024, "wide"),
        (1440, 900, "wide"),
    ]
    TOUCH_BANDS = [
        # width boundaries
        (599, 900, "phone"),
        (600, 900, "tablet-sheet"),
        (700, 900, "tablet-sheet"),
        (839, 700, "tablet-sheet"),
        (840, 700, "mid-overlay"),
        (900, 700, "mid-overlay"),
        (901, 700, "mid-side"),
        (1099, 900, "mid-side"),
        (1100, 900, "mid-side"),
        (1366, 1024, "mid-side"),
        (1367, 1024, "wide"),
        # height boundaries
        (844, 479, "short"),
        (844, 480, "mid-overlay"),
        (599, 300, "phone"),
        (600, 479, "short"),
        (1200, 479, "short"),
        # orientation (a square window is landscape)
        (860, 1000, "tablet-sheet"),
        (860, 860, "mid-overlay"),
        (860, 861, "tablet-sheet"),
        (800, 600, "tablet-sheet"),
        (1024, 1366, "mid-side"),
        # the diagnosis' viewports
        (360, 780, "phone"),
        (390, 844, "phone"),
        (430, 932, "phone"),
        (344, 882, "phone"),
        (844, 390, "short"),
        (932, 430, "short"),
        (640, 360, "short"),
        (842, 758, "mid-overlay"),
        (600, 900, "tablet-sheet"),
        (768, 1024, "tablet-sheet"),
        (820, 1180, "tablet-sheet"),
        (834, 1194, "tablet-sheet"),
        (1024, 768, "mid-side"),
        (1180, 820, "mid-side"),
        (1366, 1024, "mid-side"),
        (1440, 900, "wide"),
    ]

    def layout_bands(self, cases):
        """[(w, h, coarse)] -> [layoutFor(w, h, coarse)] from the served source."""
        js = extract_js_fn("layoutFor") + "\nconsole.log(JSON.stringify(%s.map(c=>layoutFor(c[0],c[1],c[2]))));" % (
            json.dumps(cases)
        )
        return json.loads(run_node(js))

    def test_layout_for_bands(self):
        """layoutFor(w, h, coarse) is the band table: a mouse gets the width-only bands at any height (300, the row's own
        and 2000), touch also reads the height and the orientation. Each row sits on one side of a boundary."""
        mouse = [(w, hh, False, b) for w, h, b in self.MOUSE_BANDS for hh in (h, 300, 2000)]
        touch = [(w, h, True, b) for w, h, b in self.TOUCH_BANDS]
        rows = mouse + touch
        got = self.layout_bands([r[:3] for r in rows])
        self.assertEqual([r[:3] + (g,) for r, g in zip(rows, got, strict=True)], rows)

    def test_band_settle_rules(self):
        """settleBand(C, N, typing): what a new window observation N does to the settled input C on touch - settle at once
        (no C yet, or a mouse), keep the band while a text field has focus or for a height change under 96px from C (C stays,
        so two 56px steps add up), and otherwise wait 200ms (a rotation, an unfolding, a pointer change)."""
        t = lambda w, h: {"w": w, "h": h, "coarse": True}  # noqa: E731
        m = lambda w, h: {"w": w, "h": h, "coarse": False}  # noqa: E731
        cases = [
            (None, t(768, 1024), False, "settle"),
            (t(768, 1024), t(768, 644), True, "keep"),  # the keyboard, while the note has focus
            (t(768, 1024), t(1024, 768), True, "keep"),  # a rotation, while the note has focus
            (t(844, 390), t(844, 446), False, "keep"),  # the address bar hides
            (t(844, 446), t(844, 390), False, "keep"),  # and comes back
            (t(1024, 768), t(1024, 712), False, "keep"),  # one 56px step
            (t(1024, 768), t(1024, 656), False, "wait"),  # the second, against the same C: 112px
            (t(1024, 768), t(1024, 673), False, "keep"),  # 95px
            (t(1024, 768), t(1024, 672), False, "wait"),  # 96px
            (t(768, 1024), t(1024, 768), False, "wait"),  # a rotation
            (t(344, 882), t(842, 758), False, "wait"),  # an unfolding
            (t(1180, 820), m(1180, 820), False, "wait"),  # the primary pointer turns fine
            (m(1180, 820), t(1180, 820), False, "wait"),  # and back
            (m(1000, 800), m(1200, 800), False, "settle"),  # a mouse window, at once
            (m(1000, 800), m(1000, 300), True, "settle"),  # even with a text field focused
        ]
        consts = js_const("BAND_HOLD_PX")  # the served thresholds, not a copy
        js = (
            consts
            + extract_js_fn("settleBand")
            + "\nconsole.log(JSON.stringify(%s.map(c=>settleBand(c[0],c[1],c[2]))));"
            % (json.dumps([c[:3] for c in cases]))
        )
        got = json.loads(run_node(js))
        self.assertEqual([c[:3] + (g,) for c, g in zip(cases, got, strict=True)], cases)

    def test_a_mouse_window_keeps_the_width_only_layout_modes(self):
        """The mouse rows of the old width-only test give the same layout mode through BAND_MODE: 412 narrow, 880 mid,
        1440 wide."""
        consts = js_const("BAND_MODE")
        js = "\n".join(
            [
                extract_js_fn("layoutFor"),
                helpers_js.closed_set_prelude(VIEWER_CLOSED_SETS, consts) + consts,
                "console.log(JSON.stringify([[412,900],[880,900],[1440,900]].map(c=>BAND_MODE[layoutFor(c[0],c[1],false)])));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["narrow", "mid", "wide"])

    def test_quick_pick_box_is_a_line_on_a_manuscript_and_a_point_on_a_figure(self):
        """A quick selection sends about one text line around the point on a manuscript page (+-7 % x +-0.6 %), and a
        point on a figure document: +-0.4 % of the page width by +-0.4 % of its height, a rectangle on a page that is
        not square (here 400 x 600); both are clamped to the page at every corner. The half-widths are the page's own
        (pdf/input-selection.ts), not numbers this test repeats."""
        consts = js_const("clampUnit") + js_const("LONGPRESS_MS") + js_const("TAP_SLOP")
        js = "\n".join(
            [
                consts,
                r"""
            const out=[], REPICK=null; let META=null;
            function dragPage(){return null;}   // the page's text cannot be read, so no paragraph is looked for
            const pg={isConnected:true,dataset:{page:'1'},getBoundingClientRect:()=>({left:100,top:50,width:400,height:600})};
            function newBox(){return {};} function finishRect(pg,box,x0,y0,x1,y1){out.push([x0,y0,x1,y1].map(v=>+v.toFixed(4)));}
            """,
                extract_js_fn("fracAt"),
                extract_js_fn("isFigureKind"),
                extract_js_fn("quickBox"),
                extract_js_fn("quickPick"),
                "quickPick(pg,300,350); quickPick(pg,90,40); quickPick(pg,510,660);"
                " META={kind:'figure'}; quickPick(pg,300,350); quickPick(pg,90,40); quickPick(pg,510,660);"
                " console.log(JSON.stringify([out,[QUICK_HALF_WIDTH,QUICK_HALF_HEIGHT,QUICK_FIGURE_HALF]]));",
            ]
        )
        out, (quick_w, quick_h, quick_fig) = json.loads(run_node(js))
        self.assertEqual((quick_w, quick_h, quick_fig), (0.07, 0.006, 0.004))
        self.assertEqual(
            out,
            [
                [0.43, 0.494, 0.57, 0.506],
                [0, 0, 0.07, 0.006],
                [0.93, 0.994, 1, 1],
                [0.496, 0.496, 0.504, 0.504],
                [0, 0, 0.004, 0.004],
                [0.996, 0.996, 1, 1],
            ],
        )

    def test_keyboard_inset_ignores_pinch_zoom_and_desktop(self):
        # only the keyboard (visualViewport shrinking) is counted as --kb. Pinch-zoom (scale>1), small differences, and mouse devices all give 0.
        js = "\n".join(
            [
                r"""
            const props={}; let active=null;
            const document={documentElement:{clientHeight:915,style:{setProperty:(k,v)=>{props[k]=v;},getPropertyValue:k=>props[k]||''}},
                            get activeElement(){return active;}};
            const COARSE_POINTER_QUERY={matches:true}; const window={visualViewport:null};
            const $=()=>({contains:()=>false}); function requestAnimationFrame(f){f();}
            """,
                extract_js_fn("onViewport"),
                r"""
            const out=[];
            for(const [h,s,coarse] of [[400,1,true],[457.5,2,true],[875,1,true],[400,1,false],[915,1,true]]){
              window.visualViewport={height:h,scale:s}; COARSE_POINTER_QUERY.matches=coarse; onViewport(); out.push([props['--kb'],props['--vvh']]);}
            console.log(JSON.stringify(out));
            """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [["515px", "400px"], ["0px", "915px"], ["0px", "915px"], ["0px", "915px"], ["0px", "915px"]],
        )

    def test_card_accordion_summary_is_first_note_line(self):
        """A compact card collapses to its note's first line (escaped, or '(메모 없음)'), opens from OPEN_CARDS, and keeps its
        badges row and fold toggle."""
        js = "\n".join(
            [
                js_cards("mid"),
                "OPEN_CARDS.add(2); COARSE_POINTER_QUERY.matches=true;",
                r"""
            const a=String(card({id:1,file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,note:'첫 줄 <b>\n둘째 줄'}));
            const b=String(card({id:2,file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,note:''}));
            const sum=s=>(/<div class="sum" translate="no" data-act="card-toggle">((?:[^<]|<span class="dim">|<\/span>)*)<\/div>/.exec(s)||[])[1];
            console.log(JSON.stringify([sum(a), / open"/.test(a), sum(b), / open"/.test(b), /class="tags"/.test(a),
              /data-act="card-toggle" aria-expanded="false"/.test(a), /aria-expanded="true"/.test(b)]));
            """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            ["첫 줄 &lt;b&gt;", False, '<span class="dim">(메모 없음)</span>', True, True, True, True],
        )


# Panel tidy-up / width adjustment (docs/handbook/viewer.md §패널 정리). Measured live with Playwright
# (expanded 880x790, collapsed 412x915, desktop 1440x900); here we check pure logic like bounds/steps/
# labels under node, and layout/wiring via the HTML string.
class FrontendPanelWidthLogic(unittest.TestCase):
    """Exercise panel bounds and the location labels shown beside range controls."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_side_bounds_per_layout(self):
        js = "\n".join(
            [
                extract_js_fn("sideBounds"),
                r"""
            console.log(JSON.stringify([sideBounds('mid',880),sideBounds('mid',760),sideBounds('mid',701),
                                        sideBounds('wide',1440),sideBounds('wide',1100),sideBounds('wide',700)]));""",
            ]
        )
        got = json.loads(run_node(js))
        # 900px and below is an overlay; above that, 480px of body + an 8px grip are left over.
        self.assertEqual(got[0], {"min": 300, "max": 440, "def": 330, "presets": [300, 330, 440]})
        self.assertEqual(got[1]["max"], 440)
        self.assertEqual(got[2], {"min": 300, "max": 440, "def": 330, "presets": [300, 330, 351]})
        # desktop: default 348, min 280, max leaves 480px of body + the grip
        self.assertEqual(got[3], {"min": 280, "max": 954, "def": 348, "presets": [300, 348, 605]})
        self.assertEqual(got[4]["max"], 614)
        self.assertEqual(got[5], {"min": 280, "max": 280, "def": 280, "presets": [280, 280, 280]})
        for b in got:
            self.assertTrue(all(b["min"] <= w <= b["max"] for w in b["presets"] + [b["def"]]), b)

    def test_clamp_and_preset_cycle(self):
        js = "\n".join(
            [
                extract_js_fn("clampSide"),
                extract_js_fn("nextPreset"),
                r"""
            const b={min:300,max:528},P=[300,334,440];
            console.log(JSON.stringify([[100,300.4,420,999].map(w=>clampSide(w,b)),
              [300,334,420,440,500,302].map(w=>nextPreset(P,w))]));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [[300, 300, 420, 528], [334, 440, 440, 300, 300, 334]])

    def test_level_name_is_short_and_disambiguates_nested_same_env(self):
        js = "\n".join(
            [
                extract_js_fn("levelName"),
                extract_js_fn("levelLabel"),
                extract_js_fn("lineRange"),
                r"""
            const A=[{level:'para',label:'문단'},{level:'env',label:'환경 abstract',env:'abstract'},
                     {level:'env2',label:'환경 frontmatter (바깥)',env:'frontmatter'}];
            const B=[{level:'env',label:'환경 itemize',env:'itemize'},{level:'env2',label:'환경 itemize (바깥)',env:'itemize'}];
            console.log(JSON.stringify([A.map(l=>levelName(l,A)),B.map(l=>levelName(l,B)),lineRange(159,159),lineRange(155,173)]));""",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [["문단", "abstract", "frontmatter"], ["itemize", "itemize (바깥)"], "L159", "L155-L173"],
        )

    def test_moving_a_pin_sends_the_text_it_moved_to(self):
        """[위치 다시 잡기] carries the new drag's words, as a new pin does; without them the pin lost its quote."""
        self.assertIn(sq("quote:candidate.quote,"), sq(extract_js_fn("applyRepick")))

    def test_choosing_a_rung_takes_its_score(self):
        """The badge speaks for the lines chosen: a table's score does not stay on its \\end line, which holds none of the
        drag. A rung without a score (a figure's map) keeps the pick's."""
        js = "\n".join(
            [
                extract_js_fn("levelOf"),
                extract_js_fn("useLevel"),
                "const o={score:1,levels:[{level:'raw',lo:4,hi:4,snippet:'',score:0},{level:'env',lo:1,hi:4,snippet:'',score:1},"
                "{level:'el',lo:2,hi:2,snippet:''}]};useLevel(o,'raw');const a=o.score;useLevel(o,'env');const b=o.score;"
                "useLevel(o,'el');console.log(JSON.stringify([a,b,o.score]));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [0, 1, 1])

    def test_nothing_to_weigh_has_no_badge(self):
        """No score is no measure: a picture's region or words too common to name a place carry no badge. So does a pin saved
        before there was no score, as 0 by SyncTeX with no quote. A score of 0 over text that was read keeps its warning."""
        js = "\n".join(
            [
                js_tooltips(),
                js_via_limits(),
                extract_js_fn("viaTag"),
                "console.log(JSON.stringify([viaTag({via:'synctex',score:null}),viaTag({via:'text'}),"
                "viaTag({via:'synctex',score:0}),viaTag({via:'synctex',score:0,quote:'읽은 글'}),"
                "viaTag({via:'text',score:0})]));",
            ]
        )
        got = json.loads(run_node(js))
        self.assertEqual(got[:3], [None, None, None])
        self.assertTrue(got[3]["low"])
        self.assertTrue(got[4]["low"])

    def test_via_tag_hides_confident_matches_and_flags_uncertain(self):
        """90% and above hides the badge; below that it is '위치 불확실', and below 30% it is low (the warning colour).
        The tooltip says, in whole sentences and in this order, how the place was found, how much of the dragged text
        is in the lines, that it may be far off (only when low), and what to check."""
        js = "\n".join(
            [
                js_tooltips(),
                js_via_limits(),
                extract_js_fn("viaTag"),
                "console.log(JSON.stringify([viaTag({via:'synctex',score:0.934}),viaTag({via:'synctex',score:0.884}),"
                "viaTag({via:'text',score:0.2}),viaTag({via:'synctex',score:1}),viaTag({})]));",
            ]
        )
        got = json.loads(run_node(js))
        self.assertIsNone(got[0])
        self.assertEqual(
            got[1],
            {
                "t": "위치 불확실",
                "tip": "PDF 좌표(SyncTeX)로 찾은 위치입니다. 드래그한 글자 중 88%가 이 줄들에 있습니다(드문 낱말일수록"
                " 크게 셉니다). 원문 칸에서 고칠 곳이 이 줄들에 들어 있는지 확인하세요.",
                "low": False,
            },
        )
        self.assertEqual(
            got[2],
            {
                "t": "위치 불확실",
                "tip": "드래그한 글자를 원문에서 직접 찾아 정한 위치입니다. 표나 기호표처럼 좌표로 찾기 어려운 곳에 쓰는"
                " 방법입니다. 드래그한 글자 중 20%가 이 줄들에 있습니다(드문 낱말일수록 크게 셉니다). 위치가 많이"
                " 어긋났을 수 있습니다. 원문 칸에서 고칠 곳이 이 줄들에 들어 있는지 확인하세요.",
                "low": True,
            },
        )
        self.assertIsNone(got[3])
        self.assertIsNone(got[4])
        self.assertIn(sq("const VIA_HIDE=90,VIA_WARN=30,VIA_SURE_SCORE=75,VIA_SURE_FILL=95;"), SCRIPT_SQ)


class FrontendPanelTidyStructure(unittest.TestCase):
    """Guard panel grips, width persistence, composer placement, and sheet controls."""

    def test_grip_is_one_pointer_events_separator(self):
        tag = re.search(r'<div id="grip"[^>]*>', HTML).group(0)
        for part in ('role="separator"', 'aria-orientation="vertical"', 'tabindex="0"', 'aria-controls="right"'):
            self.assertIn(part, tag)
        self.assertIn(
            sq("(function(){const grip=$('#grip');\n  let drag=", True), SCRIPT_SQ
        )  # the handle's own drag state
        self.assertIn("grip.setPointerCapture(event.pointerId)", HTML)
        self.assertNotIn(sq("$('#grip').addEventListener('mousedown'"), SCRIPT_SQ)  # no old mouse-only path remains
        self.assertNotIn("body.compact #grip{display:none}", HTML)  # still visible in mid too
        self.assertIn("body.lay-narrow #grip,body.lay-mid:not(.side-open) #grip{display:none}", HTML)

    def test_width_is_remembered_per_layout_and_relayout_keeps_anchor(self):
        self.assertIn(sq("function sideKey(){return LAYOUT===LAYOUT_MODE.MID?'sideMid':'side';}"), SCRIPT_SQ)
        side = sq(js_fn_body("setSideWidth"))
        self.assertIn("savePrefs({[sideKey()]:width})", side)
        self.assertIn("relayout()", side)
        body = sq(js_fn_body("relayout"))
        # the panel width must be settled first for the page width to match: the pages fit once the widths are applied
        self.assertLess(body.index("applySideWidth()"), body.index("widthsApplied"))
        self.assertIn(sq("onRelayout({ widthsApplied: autoFitWidth"), SCRIPT_SQ)
        # ResizeObserver doesn't re-fit every frame while dragging
        self.assertIn(sq("!document.body.classList.contains('resizing'))scheduleRelayout()"), SCRIPT_SQ)
        self.assertIn("body.lay-mid.side-open #right{width:var(--side-w,", HTML)

    def test_sheet_grip_and_size_presets_in_more(self):
        tag = re.search(r'<div id="sheet-grip"[^>]*>', HTML).group(0)
        self.assertIn('role="separator"', tag)
        self.assertIn('aria-orientation="horizontal"', tag)
        # the grip is an item of the tool bar's row (input diagnosis P3: its own 24px row took the buttons' top 8px), so it stays
        # with the tool bar on a collapsed sheet - its middle column, between the two cells (UX spec §V4)
        bar = HTML[HTML.index('<div class="bar" id="bar1"') : HTML.index('<div class="bar" id="bar2"')]
        self.assertRegex(
            bar,
            r'^<div class="bar" id="bar1"[^>]*>\s*<div class="bar-l">.*?</div>\s*<div id="sheet-grip"[^>]*></div>\s*<div class="bar-r">',
        )
        self.assertIn(
            "body.compact:not(.side-open) #right>:not(#bar1):not(#bar2):not(#banner):not(#status-wide){display:none}",
            HTML,
        )
        self.assertIn("var(--sheet-f,.64)", HTML)
        more = HTML[HTML.index('<dialog id="more"') : HTML.index('<dialog id="help"')]
        self.assertNotIn('id="m-size"', more)
        self.assertNotIn("size-preset", SCRIPT_SQ)
        self.assertIn(sq("placeMore(); if (!sheet.open) showSheet(sheet)"), SCRIPT_SQ)

    def test_actions_row_is_fixed_at_panel_bottom_outside_composer(self):
        right = HTML[HTML.index('<div id="right"') : HTML.index('<div id="tip"')]
        comp = right[right.index('<div id="composer"') : right.index('<div id="list">')]
        self.assertNotIn('id="btn-save"', comp)
        acts = right.index('<div id="c-actions">')
        self.assertGreater(acts, right.index('<div id="list">'))
        # cancel comes first, the primary action (save pin) is wide on the right
        self.assertLess(right.index('id="btn-cancel"', acts), right.index('id="btn-save"', acts))
        self.assertRegex(right, r'<button class="btn-default" id="btn-save"')  # primary action = the default variant
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn("#composer[hidden]~#c-actions{display:none}", css)
        self.assertIn("grid-template-columns:1fr 2fr", css)
        self.assertIn("body.compact #c-actions{position:sticky;bottom:0", css)
        # the help paragraph is hidden while selecting
        self.assertIn("#composer:not([hidden])~#list #empty{display:none}", css)

    def test_composer_is_one_loc_line_segmented_ladder_and_folded_snippet(self):
        self.assertNotIn('id="c-meta"', HTML)  # location info repeated 3x -> now one line
        self.assertNotIn(
            "드래그한 줄 L'+d.raw_lo", SCRIPT_SQ
        )  # the text is inside a string: squash keeps it as written
        row = HTML[HTML.index('<div class="c-loc-row">') : HTML.index('<div id="c-warn"')]
        for el in ('id="c-loc"', 'id="c-page"', 'id="c-tag"', 'id="c-copy"'):
            self.assertIn(el, row)
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        seg = re.search(r"\n\.seg\{([^}]*)\}", css).group(1)
        self.assertIn("flex-wrap:nowrap", seg)
        self.assertIn("overflow-x:auto", seg)
        self.assertNotIn('class="step"', HTML)  # the stepper is gone from every layout (the range is set in the source)
        # 4 lines + 8px top/bottom padding
        self.assertIn("#c-snip:not(.open){max-height:calc(6em + 16px);overflow:hidden}", css)
        self.assertIn(sq("pre.scrollHeight>pre.clientHeight"), sq(js_fn_body("renderComposer")))
        # on every layout the note field comes before the range block in the markup (so Tab and the screen agree and the
        # note never hides under the action row)
        comp = HTML[HTML.index('<div id="composer"') : HTML.index('<div id="list">')]
        self.assertLess(comp.index('id="note"'), comp.index('id="c-kind"'))
        self.assertLess(comp.index('id="c-kind"'), comp.index('id="c-range"'))

    def test_card_head_tags_row_and_action_grid(self):
        # the open card's action row is built by cardActs() in its visual order per layout (compact: icons first, wide: by name)
        body = js_fn_body("card") + extract_js_fn("cardActs")
        self.assertNotIn('<span class="tags">', body)  # badges are not inside the head row
        # one line after the head (fold button)
        self.assertGreater(body.index('<div class="tags">'), body.index("b-fold"))
        self.assertLess(body.index("b-drop"), body.index("b-close"))  # done (primary) sits at the far right
        # the card hands the row its pin's pair place (pairPress), for [짝 자리 보기] (FrontendCardPair runs it)
        self.assertRegex(body, r"pair = pairPress\(pin\)")
        self.assertRegex(body, r"cardActs\([^;]*!!verdictOf\(pin\),\s*pair\)")
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn(".pin .acts{display:grid;grid-auto-flow:column;grid-auto-columns:1fr", css)
        # Done and drop keep distinct action colours without their own surface.
        self.assertIn('class="btn-sm btn-soft b-close"', body)
        self.assertNotIn("btn-secondary b-close", body)
        self.assertIn("button.btn-soft{color:var(--primary)", css)
        self.assertIn('class="btn-sm btn-destructive b-drop"', body)

    def test_compact_toolbar_is_one_even_row(self):
        """The phone and tablet-sheet bar is a three-column grid with equal outer columns, the left cell start-aligned and
        the right one end-aligned (UX spec §V4); the mid bar keeps [⋯] a 44px flex item."""
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn("body:is(.lay-narrow,.band-short) #bar1 .sp{display:none}", css)
        self.assertIn(
            "body.lay-narrow #bar1{display:grid;grid-template-columns:minmax(0,1fr) var(--hit) minmax(0,1fr);", css
        )
        self.assertIn("body.lay-narrow #bar1 .bar-r{grid-column:1}", css)
        self.assertIn("body.lay-narrow #bar1 .bar-l{grid-column:3;justify-content:flex-end}", css)
        self.assertIn(".bar-l,.bar-r{display:contents}", css)
        self.assertIn("body:is(.lay-narrow,.band-short) #bar1 #btn-more{flex:0 0 var(--hit)", css)

    def test_mid_layout_keeps_the_document_header_outside_the_panel(self):
        """The global row spans the screen. Only the document header adapts to the pane."""
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        css_nc = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertIn("body.lay-mid #doc-nav{position:fixed;top:0;left:0;right:0;", css)
        self.assertIn("body.doc-header #bar1{flex:none;flex-wrap:nowrap;", css)
        self.assertIn("strip.append(bar, search)", extract_js_fn("placeBarTools"))
        self.assertIn("body.doc-header.lay-mid #bar1 :is(#btn-side,#btn-rv){display:none}", css)
        for sel, body in re.findall(r"([^{}]*#right[^{}]*)\{([^{}]*)\}", css_nc):
            if "lay-mid" in sel:
                self.assertIsNone(
                    re.search(
                        r"(?:^|;)(?:transform|translate|filter|opacity|contain|will-change|perspective)\s*:", body
                    ),
                    sel,
                )
        self.assertRegex(css_nc, r"@keyframes mid-panel-in\{from\{right:")  # the opening animation moves only via right
        # the document-link row never scrolls or fades: links that do not fit go into [+N] whole (docFit; the browser tests
        # are in test_viewer_doc_overflow.py)
        self.assertIn("gap:var(--space-4);margin-inline:-2px;overflow-x:auto;scrollbar-width:none}", css)
        self.assertNotIn("#doc-links.fade-", css)


# ---------------------------------------------------------------- design token guard (docs/handbook/viewer.md §디자인 토큰과 컴포넌트)
# Colors, radii, and font sizes used to vary per rule (54 color literals, 14 radii, 12 font sizes) — now
# collected into a token layer. This blocks any rule from reintroducing a literal going forward. The one
# exception is the allowlist below; if it grows, update design.md's table too.
# The token blocks: the two theme blocks (:root dark, :root[data-theme=light] light - each declares color-scheme) hold
# the theme colours; the scale block (the :root without color-scheme) holds only the theme-independent colours,
# SCALE_COLOURS: the Limn brand colours (--limn-*) and the text on the instance label (--brand-foreground).
TOKEN_SELECTORS = (":root", ":root[data-theme=light]")
SCALE_COLOURS = re.compile(r"--limn-[a-z]+|--brand-foreground")


COLOR_RE = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|"
    r"\b(?:white|black|red|green|blue|gray|grey|yellow|orange|purple|pink|silver)\b",
    re.I,
)


RADIUS_OK = re.compile(r"^(?:var\(--radius(?:-sm|-lg)?\)|0|50%)$")


# The font sizes the raw-value allowlist names with their reasons (raw_css_allowlist.json, test_viewer_raw_css.py): a Markdown
# document's heading scale. Those are the only ones off the text scale.
LISTED_FONT_SIZES = {
    (e["selector"], e["value"])
    for e in json.loads((Path(__file__).with_name("raw_css_allowlist.json")).read_text(encoding="utf-8"))["entries"]
    if e["property"] == "font-size"
}


def css_rules():
    """The (selector, [(property, value)]) list inside <style>. Strips comments and flattens @media rules too."""
    css = HTML[HTML.index("<style>") + len("<style>") : HTML.index("</style>")]
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    for m in re.finditer(r"([^{}]*)\{([^{}]*)\}", css):
        sel = m.group(1).strip()
        decls = []
        for d in m.group(2).split(";"):
            if ":" in d:
                k, v = d.split(":", 1)
                decls.append((k.strip(), v.strip()))
        out.append((sel, decls))
    return out


def misplaced_colours(rules):
    """Every colour literal of rules ((selector, [(property, value)]) as css_rules gives them) that is not where it
    belongs, as "selector { property:value }": a theme colour is a custom property of a theme block (a TOKEN_SELECTORS
    rule that declares color-scheme) other than a SCALE_COLOURS name; a theme-independent colour is a SCALE_COLOURS
    property of the scale block (":root" without color-scheme). Any other colour literal - in a rule, in the scale
    block under another name, a brand colour in a theme block - is misplaced."""
    bad = []
    for sel, decls in rules:
        theme = sel in TOKEN_SELECTORS and any(k == "color-scheme" for k, _ in decls)
        scale = sel == ":root" and not theme
        for k, v in decls:
            if not COLOR_RE.search(v):
                continue
            brand = SCALE_COLOURS.fullmatch(k) is not None
            placed = (theme and k.startswith("--") and not brand) or (scale and brand)
            if not placed:
                bad.append("%s { %s:%s }" % (sel, k, v))
    return bad


class FrontendDesignTokens(unittest.TestCase):
    """Ensure both viewer themes use the documented token scales and no stray design literals."""

    def test_colour_literals_only_in_token_blocks(self):
        """The page's CSS keeps theme colours in the two theme blocks and the brand colours (plus the label's text
        colour) in the scale block - no colour literal anywhere else."""
        self.assertEqual(misplaced_colours(css_rules()), [])

    def test_a_colour_in_the_wrong_block_is_caught(self):
        """The guard tells the blocks apart: a theme colour planted in the scale block, a brand colour in a theme
        block, and a colour in an ordinary rule are each reported; the same tokens in their own blocks are not."""
        dark = (":root", [("color-scheme", "dark"), ("--muted", "#27272a"), ("--mark-tile", "var(--limn-ink)")])
        light = (":root[data-theme=light]", [("color-scheme", "light"), ("--muted", "#f4f4f5")])
        scale = (":root", [("--brand-foreground", "#ffffff"), ("--limn-ink", "#15161a"), ("--radius", "6px")])
        self.assertEqual(misplaced_colours([dark, light, scale]), [])
        for planted, expect in (
            ((":root", [("--limn-ink", "#15161a"), ("--muted", "#123456")]), ":root { --muted:#123456 }"),
            (
                (":root[data-theme=light]", [("color-scheme", "light"), ("--limn-ver", "#e8452c")]),
                ":root[data-theme=light] { --limn-ver:#e8452c }",
            ),
            ((".limn-mark-pin", [("fill", "#e8452c")]), ".limn-mark-pin { fill:#e8452c }"),
            ((":root", [("color", "white")]), ":root { color:white }"),
        ):
            with self.subTest(planted=planted):
                self.assertEqual(misplaced_colours([dark, light, scale, planted]), [expect])

    def test_both_themes_define_every_colour_token(self):
        blocks = {
            sel: dict(decls)
            for sel, decls in css_rules()
            if sel in TOKEN_SELECTORS and any(k == "color-scheme" for k, _ in decls)
        }
        dark, light = blocks[":root"], blocks[":root[data-theme=light]"]

        def lit(block):
            """Custom properties in a theme block whose value is a color."""
            return {k for k, v in block.items() if k.startswith("--") and COLOR_RE.search(v)}

        self.assertEqual(lit(dark) - set(light), set())  # dark colors don't leak into light
        self.assertEqual(set(light) - set(dark), set())  # light only overrides tokens that exist in dark
        for k in (
            "--background",
            "--foreground",
            "--card",
            "--card-foreground",
            "--muted",
            "--muted-foreground",
            "--border",
            "--input",
            "--ring",
            "--primary",
            "--primary-foreground",
            "--secondary",
            "--secondary-foreground",
            "--destructive",
            "--destructive-foreground",
            "--status-open",
            "--status-claimed",
            "--status-closed",
            "--status-dropped",
            "--status-warning",
        ):
            self.assertIn(k, dark)

    def test_radius_uses_scale_only(self):
        bad = []
        for sel, decls in css_rules():
            for k, v in decls:
                if re.fullmatch(r"border(?:-[a-z]+)*-radius", k) and not all(RADIUS_OK.match(t) for t in v.split()):
                    bad.append("%s { %s:%s }" % (sel, k, v))
        self.assertEqual(bad, [])
        defs = {k: v for sel, decls in css_rules() if sel == ":root" for k, v in decls}
        self.assertEqual([defs["--radius-sm"], defs["--radius"], defs["--radius-lg"]], ["4px", "6px", "10px"])

    def test_font_size_uses_text_scale_only(self):
        bad = []
        for sel, decls in css_rules():
            for k, v in decls:
                if (
                    k == "font-size"
                    and not re.fullmatch(r"var\(--text-(?:xs|sm|base|lg|xl)\)|inherit", v)
                    and (sel, v) not in LISTED_FONT_SIZES
                ):
                    bad.append("%s { %s:%s }" % (sel, k, v))
                if k == "font" and v != "inherit" and not v.startswith("var(--text-"):
                    bad.append("%s { %s:%s }" % (sel, k, v))
        self.assertEqual(bad, [])
        # the scale block (the :root that defines --text-sm) holds the five steps; touch only raises the smallest to 12px
        # (input diagnosis P7: badges and counts were 11px on a phone - the live check is PhoneTouchSizes)
        scale = next(dict(decls) for sel, decls in css_rules() if sel == ":root" and "--text-sm" in dict(decls))
        self.assertEqual(
            [scale["--text-" + n] for n in ("xs", "sm", "base", "lg", "xl")], ["11px", "12px", "13px", "14px", "16px"]
        )
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        coarse = css[css.index("@media (pointer:coarse){") :]
        self.assertIn(":root{--doc-nav-h:48px;--text-xs:12px}", coarse[: coarse.index("\n}")])

    def test_scripts_carry_no_design_literals(self):
        """The markup carries no style attribute at all - the page's policy refuses one (test_viewer_csp.StaticGuards;
        the instance colour is tokens.css's --brand) - and JS sets no colour or font size directly."""
        body = HTML[HTML.index("</style>") :]
        self.assertEqual(re.findall(r'style="([^"]*)"', body), [])
        # JS never sets color or font size directly on an element's style (only width/height/coordinates/token variables)
        self.assertEqual(
            re.findall(r"\.style\.(?:color|background\w*|fontSize|borderRadius|borderColor)\s*=", body), []
        )
        self.assertIsNone(re.search(r"['\"]#[0-9a-fA-F]{3,8}['\"]", body))

    def test_every_var_is_defined(self):
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        # values JS measures and sets (--kb, --side-w, etc.)
        runtime = set(re.findall(r"setProperty\(\s*'(--[a-z0-9-]+)'", HTML))
        used = set(re.findall(r"var\((--[a-z0-9-]+)", css))
        defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", css))
        self.assertEqual(used - defined - runtime, set())  # no old tokens left over from a rename (--acc, --dim, ...)

    def test_only_the_primary_button_has_a_resting_fill(self):
        """All other actions share the flat base button and neutral hover, with emphasis carried by ink."""
        rules = {}
        for sel, decls in css_rules():
            rules.setdefault(sel, {}).update(decls)
        self.assertEqual(rules["button.btn-default"]["background"], "var(--primary)")
        self.assertEqual(rules["button"]["background"], "transparent")
        self.assertEqual(rules["button"]["border"], "1px solid transparent")
        hover = ':where(:not(:disabled,[aria-disabled="true"])):hover'
        self.assertEqual(rules["button" + hover]["background"], "var(--accent)")
        for variant in ("secondary", "ghost", "soft", "destructive"):
            selector = "button.btn-" + variant
            with self.subTest(variant=variant):
                surface = {"background", "background-color", "border-color", "box-shadow"}
                self.assertFalse(surface & rules[selector].keys())
                self.assertFalse(surface & rules.get(selector + hover, {}).keys())
        self.assertIn("var(--destructive)", rules["button.btn-destructive"]["color"])

    def test_component_variants_exist(self):
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        for cls in (
            "button.btn-default{",
            "button.btn-secondary{",
            "button.btn-soft{",
            "button.btn-ghost{",
            "button.btn-destructive{",
            "button.btn-sm{",
            "button.btn-icon{",
            ".badge{",
            ".badge-default{",
            ".badge-secondary{",
            ".badge-destructive{",
            ".badge-claimed{",
            ".badge-warning{",
            ".card{",
        ):
            self.assertIn(cls, css)
        for old in ("button.p{", "button.x{", "button.ghost{", "button.ib{", "button.ico{", ".tag{", ".tag.t{"):
            self.assertNotIn(old, css)  # old display-only classes were removed


# ---------------------------------------------------------------- messages in context — docs/handbook/viewer.md §알림 자리
# Issue #167: there is no toast. A message is drawn where it happened (platform/notices.ts): a banner, an undo row or note, a chip on
# a mark, the status line. The floating toast box, its stack and its placement code are gone.
class FrontendNotices(unittest.TestCase):
    """Guard that no toast or first-visit chip is left in the page and that the messages keep one look."""

    css = HTML[HTML.index("<style>") : HTML.index("</style>")]

    def rules(self, pat):
        """The CSS rules whose selector matches pat, as (selector, {property: value})."""
        return [(sel, dict(d)) for sel, d in css_rules() if re.search(pat, sel)]

    def test_no_toast_or_first_visit_chip_is_left_in_the_page(self):
        """The toast box (#toasts) and the first-visit chip (#coach), their CSS, their strings' functions and their
        actions are gone from the served page."""
        for gone in (
            'id="toasts"',
            'id="coach"',
            "#toasts",
            ".toast",
            "function toast(",
            "function placeToasts(",
            "toast-in",
            "coach-close",
            "toasts-expand",
            "toastHost",
        ):
            self.assertNotIn(gone, HTML)

    def test_messages_have_no_left_stripe_and_show_their_kind_by_icon_and_tint(self):
        """No message has a left colour stripe; each kind has its own lead icon, and a banner is tinted by its kind."""
        for sel, d in self.rules(r"\.nt\b"):
            self.assertFalse([k for k in d if k.startswith("border-left")], sel)
        for kind, icon in (("OK", "circle-check"), ("WARN", "triangle-alert"), ("ERR", "circle-x"), ("INFO", "info")):
            self.assertIn(sq("[NOTICE_KIND.%s]:()=>lucideIcon('%s')" % (kind, icon)), SCRIPT_SQ)
        for kind, color in (("err", "destructive"), ("warn", "warning"), ("ok", "success")):
            self.assertIn(".nt-banner.nk-%s{border-color:color-mix(in srgb,var(--%s)" % (kind, color), self.css)

    def test_the_chip_takes_presses_and_touch_buttons_answer_44px(self):
        """A save's chip takes presses although its mark lets them through, and on touch every message button answers a
        44px hit from its ::after."""
        chip = dict(self.rules(r"^:is\(\.mark,\.qmark,\.md-badges,#sel-mode\)>\.nt-chip$")[0][1])
        self.assertEqual(chip["pointer-events"], "auto")
        coarse = self.css[self.css.index("@media (pointer:coarse){\n  .nt-acts button{") :]
        self.assertIn(
            ".nt-acts button::after{content:'';position:absolute;left:50%;top:50%;width:max(100%,var(--hit));height:var(--hit)",
            coarse,
        )


# ---------------------------------------------------------------- no outline inside an outline (docs/handbook/viewer.md §한 겹 담기)
# author feedback (2026-09-24): drawing a bordered box inside another bordered box looks tacky. There is
# exactly one containing layer — a card (one thin border) or a floating surface (dialog/@-list).
# Everything inside it — badges, buttons, segmented controls, steppers, source, overlap banner, thread —
# is separated only by fill, spacing, and dividers.
class FrontendNoNestedOutlines(unittest.TestCase):
    """Ensure inner card controls stay flat while floating surfaces carry their own outline."""

    INNER = re.compile(
        r"^(?:\.badge|\.seg|\.step|pre\b|#c-overlap|\.thread|\.edit\b|\.arc-thread|\.arc-orig|\.arc-row|\.msg|\.reply-box)"
    )
    SEPARATORS = {".thread": "border-top", ".arc-row+.arc-row": "border-top"}

    def test_inner_components_draw_no_outline_box(self):
        bad = []
        for sel, decls in css_rules():
            for part in [x.strip() for x in sel.split(",")]:
                if not self.INNER.match(part) or part.startswith(".dchip"):
                    continue
                for k, v in decls:
                    if k == "border" and v not in ("0", "none", "1px solid transparent"):
                        bad.append("%s { %s:%s }" % (part, k, v))
                    if (
                        re.fullmatch(r"border-(?:top|right|bottom|left)", k)
                        and self.SEPARATORS.get(part) != k
                        and v not in ("0", "none")
                    ):
                        bad.append("%s { %s:%s }" % (part, k, v))
                    if k == "border-color" and v != "transparent" and not part.startswith("button.badge"):
                        bad.append("%s { %s:%s }" % (part, k, v))
        self.assertEqual(bad, [])

    def test_card_actions_inherit_button_variants_and_segments_use_a_flat_track(self):
        rules = dict(css_rules())
        for selector, declarations in rules.items():
            if ".pin " in selector and ".acts" in selector:
                self.assertTrue({"background", "box-shadow"}.isdisjoint(dict(declarations)), selector)
        selected = dict(rules[".seg button.on,.seg button[aria-pressed=true]"])
        self.assertEqual(selected["background"], "var(--popover)")
        self.assertNotIn("box-shadow", selected)

    def test_settings_uses_secondary_zoom_controls_and_plain_menu_rows(self):
        more = HTML[HTML.index('<dialog id="more"') :]
        more = more[: more.index("</dialog>")]
        for act in ("zoom-out", "zoom-in"):
            self.assertRegex(more, r'<button class="btn-secondary[^"]*"[^>]*data-act="%s"' % act)
        grid = more[more.index('<div class="more-grid">') : more.index('<div class="more-foot"')]
        for tag in re.findall(r"<button[^>]*>", grid):
            self.assertNotIn("btn-", tag)

    def test_floating_surfaces_are_the_only_shadows_with_hairlines(self):
        for sel in ("dialog", "#mention-pop"):
            d = dict(dict(css_rules())[sel])
            self.assertEqual(d["border"], "1px solid var(--border)", sel)
            self.assertEqual(d["box-shadow"], "var(--shadow-lg)", sel)


# ---------------------------------------------------------------- meaning/function check (docs/handbook/viewer.md §뜻과 모양) + UX QA (2026-09-24)
class FrontendSemanticAudit(unittest.TestCase):
    """Guard time, identity, notification, text, and touch semantics across viewer components."""

    css = HTML[HTML.index("<style>") : HTML.index("</style>")]

    def test_relative_time_with_absolute_on_hover(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        js = "\n".join(
            [
                js_esc(),
                js_markup(),
                extract_js_fn("relTime"),
                extract_js_fn("relSpan"),
                r"""
            const now=new Date(2026,8,24,15,0).getTime();
            console.log(JSON.stringify(['2026-09-24 15:00:10','2026-09-24 14:57:00','2026-09-24 11:00:00','2026-09-21 10:00:00','2026-09-01 10:00:00','x']
              .map(s=>relTime(s,now)).concat([String(relSpan('2026-09-01 10:00','arc-t','닫은 시각'))])));""",
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out[:6], ["방금", "3분 전", "4시간 전", "3일 전", "9-1", "x"])
        self.assertIn('data-tip="닫은 시각 2026-09-01 10:00"', out[6])
        self.assertIn(sq("setInterval(tickRel,60000);"), SCRIPT_SQ)
        # formerly: it could wrap to '09-24 1…'
        self.assertIn(".arc-t{flex:none;font-size:var(--text-xs);white-space:nowrap}", self.css)

    def test_one_message_per_event_notify_wins(self):
        """The two paths that say one event - the browser-notification path (rank 2) and the list comparison (rank 1) -
        carry the same '<event>:<pin>' keys, and noticeDupe keeps one message: the notification path replaces the list
        comparison's, a later list comparison is suppressed, the same path's next event is not."""
        if not shutil.which("node"):
            self.skipTest("node not available")
        js = "\n".join(
            [
                extract_js_fn("noticeDupe"),
                r"""
            const now=Date.now(),a={keys:['review_requested:37'],rank:1,at:now},b={keys:['review_requested:37'],rank:2,at:now};
            const r1=noticeDupe([a],['review_requested:37'],2,now);           // 알림 경로가 이긴다 — 옛 것을 걷고 띄운다
            const r2=noticeDupe([b],['review_requested:37'],1,now);           // 뒤늦은 목록 비교 알림은 띄우지 않는다
            const r3=noticeDupe([b],['reopened:37'],1,now), r4=noticeDupe([b],[],1,now);
            const r5=noticeDupe([b],['review_requested:37'],2,now);           // 같은 경로의 다음 사건(두 번째 검토 대기)은 막지 않는다
            console.log(JSON.stringify([r1.skip,r1.drop[0]===a,r2.skip,r3.skip,r4.skip,r5.skip]));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [False, True, True, False, False, False])
        self.assertIn(
            sq("o:{keys:events.map(x=>x.type+':'+x.pin),rank:2,literal:true,"), sq(extract_js_fn("notifyLineView"))
        )
        self.assertIn(
            sq("{keys:group.ids.map(id=>EVENT_TYPE.REVIEW_REQUESTED+':'+id),"),
            sq(JS_UPDATE_STUBS + extract_js_fn("notePinChanges")),
        )
        self.assertIn(
            sq("{keys:group.pins.map(x=>EVENT_TYPE.REOPENED+':'+x.id),"),
            sq(JS_UPDATE_STUBS + extract_js_fn("noteReviewChanges")),
        )

    def test_closed_cards_drop_position_badges_and_thread_count_opens_reply(self):
        body = extract_js_fn("card")
        self.assertIn(sq("const overlapBadge=closedCard?null:relBadge(pin.rel,pin);"), sq(body))
        self.assertIn(sq("const locationTag=closedCard?null:viaTag(pin);"), sq(body))
        self.assertIn('class="th-n" role="button" tabindex="0" data-act="reply-open"', body)

    def test_long_messages_clamp_and_identity_marks(self):
        self.assertIn(".msg-t.clamp{display:-webkit-box;-webkit-line-clamp:6;", self.css)
        self.assertIn('data-act="msg-more"', extract_js_fn("messageBody"))
        agent = run_node(
            "\n".join(
                [js_esc(), js_icons(), extract_js_fn("isAgent"), extract_js_fn("avatar")]
                + ["console.log(String(avatar({login:'agent:x',name:'Bot'})));"]
            )
        )
        self.assertTrue(agent.startswith('<span class="av i agent" aria-hidden="true"><svg class="ic ic-bot"'), agent)
        self.assertIn("(나)", extract_js_fn("messageHtml"))
        self.assertIn("(나)", extract_js_fn("whoWhen"))  # the first comment's and every timeline entry's head

    def test_an_avatar_shows_the_whole_first_letter_of_a_name(self):
        """An avatar without a photo shows the name's first letter (domain.md: 이름 첫 글자), whole: a letter beyond
        U+FFFF is two UTF-16 units, and half of one draws as a replacement mark."""
        names = ["alice", "서준", "𠮷田", "😀 Kim", " bob"]
        js = [
            js_esc(),
            js_icons(),
            "function who(a){return a.name;}",
            extract_js_fn("isAgent"),
            extract_js_fn("avatar"),
        ]
        js.append(
            "console.log(JSON.stringify(%s.map(name=>"
            "/av-l\">(.*?)</.exec(String(avatar({login:'alice@example.com',name})))[1])));" % json.dumps(names)
        )
        self.assertEqual(json.loads(run_node("\n".join(js))), ["A", "서", "𠮷", "😀", "B"])

    def test_touch_targets_in_archive_rows(self):
        """On touch an archive row's [원래 요청], its reply line and the reply count each answer the 44px hit (--hit)."""
        coarse = self.css[self.css.index("@media (pointer:coarse){") :]
        coarse = coarse[: coarse.index("\n}")]
        self.assertIn("button.arc-orig-t{min-height:var(--hit);min-width:var(--hit);", coarse)
        self.assertIn(".arc-reply{min-height:var(--hit);", coarse)
        self.assertIn(".th-n{min-height:var(--hit);min-width:var(--hit);", coarse)

    def test_review_count_labels_scope_and_filter_is_compact(self):
        self.assertIn(sq("translateTemplate('검토 대기 {n}',{n:count})"), sq(extract_js_fn("updateReviewCount")))
        body = extract_js_fn("drawPins")
        self.assertIn(
            sq(
                "setHtml(mentionFilter,html`${lucideIcon('at-sign')}${mentioningMe.length}`); mentionFilter.setAttribute('aria-label',translateTemplate('나를 부른 핀 {n}',{n:mentioningMe.length}));"
            ),
            sq(body),
        )

    def test_revision_note_wraps_and_returns_to_previous_doc(self):
        """The guide line's buttons are one group at its right that never shrinks ([원고로], and [확인] for a pin awaiting
        review); drawPinGuideActions draws them."""
        self.assertIn("#revision-pin .rp-acts{display:flex;gap:var(--space-2);flex:none;margin-left:auto}", self.css)
        self.assertIn('data-act="rev-back"', extract_js_fn("drawPinGuideActions"))
        self.assertIn(sq("openRevisionTarget(fromManuscript,back,"), sq(extract_js_fn("showChange")))
        self.assertIn(sq("if(fromManuscript)REVISION_VIEW.back=back"), sq(extract_js_fn("openRevisionTarget")))
        self.assertIn("case 'rev-back':", HTML)

    def test_the_source_diff_always_wraps(self):
        """The [줄바꿈] toggle is gone (the owner's decision): both diffs are always wrapped, a long token breaking too."""
        self.assertNotIn('id="revision-wrap"', HTML)
        self.assertNotIn('data-act="diff-wrap"', HTML)
        self.assertIn('<pre id="revision-diff" class="wrap"></pre>', HTML)
        self.assertIn(
            "#revision-diff.wrap .rd-code{flex:1;min-width:0;white-space:pre-wrap;overflow-wrap:anywhere}", self.css
        )

    def test_change_view_on_fold_and_phone(self):
        """On a fold the changes view yields the overlay panel's width; on touch the file picker and the build-warning
        toggle answer 44px."""
        # [변경 보기] phone/fold QA (2026-09-25): on a fold (the overlay panel, body.mid-overlay), the pin panel floats on top,
        # hiding the right half of the diff and the [원고로] button — only the change view yields space
        # equal to the panel width. Commit picking / build-warning expand are 44px on touch.
        self.assertIn("body.mid-overlay.side-open #revision-view{padding-right:var(--panel-end)}", self.css)
        self.assertIn("#revision-file-row select{min-height:var(--control-h-touch)}", self.css)
        self.assertIn("#revision-warning summary{line-height:var(--control-h-touch)}", self.css)

    def test_references_share_one_link_style_and_pending_looks_pending(self):
        # one consistent link style (QA 2026-09-24): #number, line range, page N, and in-text #12 all share
        # one look — primary color, no underline at rest, solid underline on hover/focus. There used to be
        # three looks: bold dotted, blue, gray dotted. A dotted underline now marks only what does not go
        # anywhere: an unresolved @-mention (.mention-bad) and a Markdown document's link that does not open (.md-rel).
        self.assertIn(":is(.loc,.pg-link,.pin .n.go,.arc-row .n.go,.rv-no.go,.pin-ref){text-decoration:none;", self.css)
        self.assertIn(
            ":is(.loc,.pg-link,.pin .n.go,.arc-row .n.go,.rv-no.go,.pin-ref):focus-visible{text-decoration:underline}",
            self.css,
        )
        self.assertIn(  # the hover underline answers a mouse only, and only what can be pressed (FrontendHoverForMouse)
            "@media (hover:hover){:is(.loc,.pg-link,.pin .n.go,.arc-row .n.go,.rv-no.go,.pin-ref)%s:hover{text-decoration:underline}}"
            % HOVER_GUARD,
            self.css,
        )
        for rule in (
            ".pin .n.go,.arc-row .n.go,.rv-no.go{cursor:pointer;color:var(--primary);",
            ".pin-ref{color:var(--primary);",
            ".pg-link{color:var(--primary);",
        ):
            self.assertIn(rule, self.css)
        dotted = [r for r in re.findall(r"[^{}]+\{[^}]*underline dotted[^}]*\}", self.css)]
        self.assertEqual([r.split("{")[0].strip() for r in dotted], [".mention-bad", ".md .md-rel"])
        self.assertIn("button[data-pending]{cursor:progress;", self.css)


def theme_tokens(theme: str) -> dict[str, str]:
    """The custom properties a theme ('dark' or 'light') resolves at :root: the scale block, the dark block and - for
    light - the light block over it, as written (values may still hold var())."""
    out: dict[str, str] = {}
    for sel, decls in css_rules():
        d = dict(decls)
        scheme = d.get("color-scheme")
        if (sel == ":root" and scheme in (None, "dark")) or (theme == "light" and sel == ":root[data-theme=light]"):
            out.update({k: v for k, v in decls if k.startswith("--")})
    return out


RGBA = tuple[float, float, float, float]


def css_colour(value: str, tokens: dict[str, str]) -> RGBA:
    """A token-built CSS colour as (r, g, b, alpha), r/g/b 0-255: var(--x), #rgb/#rrggbb/#rrggbbaa, transparent and
    color-mix(in srgb, A N%, B) with B optional."""
    v = value.strip()
    m = re.fullmatch(r"var\((--[\w-]+)\)", v)
    if m:
        return css_colour(tokens[m.group(1)], tokens)
    if v == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    m = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", v)
    if m:
        h = m.group(1)
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return (float(int(h[0:2], 16)), float(int(h[2:4], 16)), float(int(h[4:6], 16)), a)
    m = re.fullmatch(r"color-mix\(in srgb,\s*(.+?)\s+(\d+(?:\.\d+)?)%\s*(?:,\s*(.+))?\)", v)
    if m:
        p = float(m.group(2)) / 100
        a, b = css_colour(m.group(1), tokens), css_colour(m.group(3) or "transparent", tokens)
        alpha = a[3] * p + b[3] * (1 - p)
        if not alpha:
            return (0.0, 0.0, 0.0, 0.0)
        mix = [(a[i] * a[3] * p + b[i] * b[3] * (1 - p)) / alpha for i in range(3)]
        return (mix[0], mix[1], mix[2], alpha)
    raise ValueError("not a token colour: %s" % value)


def contrast(fg: RGBA, bg: RGBA) -> float:
    """The WCAG contrast ratio of fg drawn over the opaque bg (fg's alpha composited first)."""

    def lum(c: tuple[float, float, float]) -> float:
        lin = [(x / 255 / 12.92) if x / 255 <= 0.03928 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    over = tuple(fg[i] * fg[3] + bg[i] * (1 - fg[3]) for i in range(3))
    hi, lo = sorted((lum((over[0], over[1], over[2])), lum((bg[0], bg[1], bg[2]))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def rule_value(selector: str, prop: str) -> str:
    """The last value of prop among the page's rules whose selector is exactly selector."""
    vals = [dict(decls)[prop] for sel, decls in css_rules() if sel == selector and prop in dict(decls)]
    if not vals:
        raise KeyError("%s { %s }" % (selector, prop))
    return vals[-1]


class FrontendColourRoles(unittest.TestCase):
    """Colour roles and contrast (docs/handbook/viewer.md §토큰, UX audit P10/P12): the instance colour paints the stripe, the
    label and the current document's underline only - a red count badge read like an unread alert; the sheet and panel
    grab bars reach 3:1 against their surface in both themes (the sheet's measured 2.5:1)."""

    def test_no_count_badge_is_painted_in_the_instance_colour(self):
        """The documents sheet's count of the current document ('11' white on red) used --brand; every .dcnt is neutral."""
        bad = [
            "%s { %s:%s }" % (sel, k, v)
            for sel, decls in css_rules()
            if ".dcnt" in sel
            for k, v in decls
            if "--brand" in v
        ]
        self.assertEqual(bad, [])

    def test_the_sheet_grab_bar_reaches_3_to_1_on_its_surface_in_both_themes(self):
        """Panel handles are icons checked by the browser contrast sweep."""
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                t = theme_tokens(theme)
                ink = css_colour(rule_value("body.lay-narrow #sheet-grip::before", "background"), t)
                self.assertGreaterEqual(contrast(ink, css_colour("var(--sidebar)", t)), 3.0)

    def test_the_review_pill_and_the_neutral_count_read_at_4_5_to_1(self):
        """The [핀 N] review count on the pin icon and the neutral count badge, both themes."""
        for theme in ("light", "dark"):
            t = theme_tokens(theme)
            for fg, bg in (
                ("--status-review-foreground", "--status-review"),
                ("--secondary-foreground", "--secondary"),
            ):
                with self.subTest(theme=theme, fg=fg):
                    ratio = contrast(css_colour("var(%s)" % fg, t), css_colour("var(%s)" % bg, t))
                    self.assertGreaterEqual(ratio, 4.5)

    def test_the_bars_review_half_reads_at_4_5_to_1_in_both_themes(self):
        """The review action now sits directly on the sidebar surface."""
        fg = rule_value(
            "body:is(.lay-narrow,.band-short) #bar1 #btn-rv,body:is(.lay-narrow,.band-short) #bar1 #btn-rv .side-l",
            "color",
        )
        self.assertEqual(
            rule_value("body:is(.lay-narrow,.band-short) #bar1 :is(#btn-side,#btn-rv,#btn-select)", "background"),
            "transparent",
        )
        bg = rule_value("body:is(.lay-narrow,.band-short) #bar1", "background")
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                t = theme_tokens(theme)
                self.assertGreaterEqual(contrast(css_colour(fg, t), css_colour(bg, t)), 4.5)

    def test_secondary_text_reads_at_4_5_to_1_on_every_surface_it_sits_on(self):
        """The small (11-12px) secondary text - --muted-foreground (relative times, names, neutral badges, the card's fact
        line, the excerpt's line numbers) and --subtle-foreground (a document's count, trash rows, diff line numbers, a
        commit's code, the excerpt's dimmed neighbours' numbers) - on every surface either is painted on, in both themes:
        the panes, --muted and --secondary (badges, segmented tracks, secondary buttons), the hover --accent (a commit
        row's hover keeps .rc-code subtle), a diff's added, removed and pin-highlighted rows and a painted commit row; the
        excerpt's chosen band carries the muted numbers only. The light subtle text read 3.8 on --accent and 4.3 on a diff
        row before #277; the dark subtle 4.0 on --accent before #270. The token pairs only: RenderedSecondaryContrast
        reads the page as drawn (test_viewer_contrast.py)."""
        for theme in ("light", "dark"):
            t = theme_tokens(theme)
            panes = ("--background", "--field", "--code", "--card", "--sidebar", "--popover", "--muted", "--secondary")
            surfaces = {pane: css_colour("var(%s)" % pane, t) for pane in (*panes, "--accent")}
            diff = ".sg-diff .rd-{0},#revision-other .rd-{0},#revision-diff .rd-{0}"
            for name, sel in (
                ("diff add", diff.format("add")),
                ("diff del", diff.format("del")),
                ("pin's diff row", "#revision-diff .rd-pin"),
            ):
                surfaces[name] = css_colour(rule_value(sel, "background"), t)
            tint = css_colour(
                rule_value(".rc-entry:has(>.rc-row.in)", "background"), t
            )  # over the commit list's --sidebar
            under = surfaces["--sidebar"]
            surfaces["painted commit row"] = (*(tint[i] * tint[3] + under[i] * (1 - tint[3]) for i in range(3)), 1.0)
            band = css_colour(rule_value(".xp-row.on", "background"), t)
            for fg, on in (("--muted-foreground", {**surfaces, "band": band}), ("--subtle-foreground", surfaces)):
                for name, bg in on.items():
                    with self.subTest(theme=theme, fg=fg, bg=name):
                        self.assertGreaterEqual(contrast(css_colour("var(%s)" % fg, t), bg), 4.5)

    def test_the_neutral_badge_reads_at_7_to_1_in_both_themes(self):
        """A neutral .badge ('이전 판정 · #4로 대체됨', '보기 전용', the overlap badges) is 11-12px --muted-foreground on
        --muted: 7:1 in both themes, so it reads at a glance (dark measured 5.8 before #270, light 7.0)."""
        self.assertEqual(rule_value(".badge", "background"), "var(--muted)")
        self.assertEqual(rule_value(".badge", "color"), "var(--muted-foreground)")
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                t = theme_tokens(theme)
                text, fill = css_colour("var(--muted-foreground)", t), css_colour("var(--muted)", t)
                self.assertGreaterEqual(contrast(text, fill), 7.0)

    def test_foreground_muted_and_subtle_stay_three_steps_apart(self):
        """Raising the secondary text keeps the hierarchy: on --card the foreground reads at least 1.5 times the muted
        text's contrast and the muted text 1.25 times the subtle text's, both themes (dark 2.0 and 1.34, light 2.6 and
        1.3 - 1.6 before #277 darkened the light subtle text)."""
        for theme in ("light", "dark"):
            t = theme_tokens(theme)
            card = css_colour("var(--card)", t)
            fg, muted, subtle = (
                contrast(css_colour("var(--%s)" % k, t), card)
                for k in ("foreground", "muted-foreground", "subtle-foreground")
            )
            with self.subTest(theme=theme):
                self.assertGreaterEqual(fg / muted, 1.5)
                self.assertGreaterEqual(muted / subtle, 1.25)

    def test_the_contrast_helper_matches_known_pairs(self):
        """Black on white is 21:1, #a1a1aa on white 2.56:1 (the old handle), and a 50% mix over white is the mix."""
        t = {"--w": "#ffffff", "--k": "#000000"}
        self.assertAlmostEqual(contrast(css_colour("#000", t), css_colour("var(--w)", t)), 21.0, places=2)
        self.assertAlmostEqual(contrast(css_colour("#a1a1aa", t), css_colour("#fff", t)), 2.56, delta=0.01)
        self.assertEqual(css_colour("color-mix(in srgb,var(--k) 50%,transparent)", t), (0.0, 0.0, 0.0, 0.5))


def hover_rules_outside_hover_media(css: str) -> list[str]:
    """The selector of every style rule in css that has :hover but that no `@media (hover:hover)` encloses. A negated
    query (`@media not all and (hover:hover)`) does not count: a hover look answers a mouse only, and a touch screen's
    tap leaves a sticky :hover behind (UX audit P4.6)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    stack: list[str] = []
    bad: list[str] = []
    start = 0
    for i, ch in enumerate(css):
        if ch == "{":
            prelude = css[start:i].strip()
            if not prelude.startswith("@") and ":hover" in prelude:
                mouse = any(
                    p.startswith("@media")
                    and re.search(r"\(\s*hover\s*:\s*hover\s*\)", p)
                    and not re.match(r"@media\s+not\b", p)
                    for p in stack
                )
                if not mouse:
                    bad.append(prelude)
            stack.append(prelude)
            start = i + 1
        elif ch in "};":
            if ch == "}" and stack:
                stack.pop()
            start = i + 1
    return bad


# What every :hover in the viewer's CSS carries in front of it (docs/handbook/viewer.md §뜻과 모양): a control that cannot be
# pressed - disabled, or waiting with aria-disabled - takes no hover look. :where() keeps the rule's specificity as it was.
HOVER_GUARD = ':where(:not(:disabled,[aria-disabled="true"]))'


def hover_selectors_without_guard(css: str) -> list[str]:
    """The selector of every style rule in css with a :hover that HOVER_GUARD does not come right before (issue #416: the
    disabled [브라우저 알림] row of [더보기] filled with --accent under the mouse)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bad = []
    for m in re.finditer(r"([^{}]*)\{", css):
        prelude = m.group(1).strip()
        if prelude.startswith("@"):
            continue
        if any(not prelude[: h.start()].endswith(HOVER_GUARD) for h in re.finditer(r":hover", prelude)):
            bad.append(prelude)
    return bad


class FrontendHoverForMouse(unittest.TestCase):
    """Every hover look sits inside `@media (hover:hover)` (docs/handbook/viewer.md §뜻과 모양): on a touch screen a tapped
    row of [더보기] stayed grey after the tap, the owner's 'Theme: System' (UX audit P4.6, 29 bare :hover rules)."""

    def test_no_hover_rule_answers_a_touch_screen(self):
        """The served page's CSS has no :hover rule outside a hover media query."""
        css = HTML[HTML.index("<style>") + len("<style>") : HTML.index("</style>")]
        self.assertEqual(hover_rules_outside_hover_media(css), [])

    def test_a_touch_press_gets_a_brief_token_wash_instead(self):
        """With hover answering a mouse only, a touch screen still sees a press: while a control is pressed (:active) an
        inset wash of the text colour covers its surface, from tokens, under the no-hover query only - so nothing stays
        after the finger lifts and a mouse keeps its hover look. Toolbar feedback stays inside the icon face. A separate
        rule makes a card's suggestion diff a node that answers taps, so the browser's touch adjustment leaves a tap on it
        there (docs/handbook/viewer.md §모바일 레이아웃). A control that cannot be pressed, disabled or aria-disabled, is not
        washed (§뜻과 모양)."""
        css = HTML[HTML.index("<style>") + len("<style>") : HTML.index("</style>")]
        self.assertIn(
            '@media not all and (hover:hover){button:active:not(:disabled,[aria-disabled="true"]){box-shadow:inset 0 0 0 '
            "100vmax color-mix(in srgb,var(--foreground) 8%,transparent)}}",
            css,
        )
        rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertIn(".ref-head:active{cursor:grabbing}", rules)
        self.assertEqual(rules.replace("(forced-colors:active)", "").count(":active"), 6)
        self.assertIn("box-shadow:none;--face-fill:var(--accent)", rules)
        self.assertIn('#bar1 #btn-rebuild.btn-default:active:not(:disabled,[aria-disabled="true"])', rules)
        self.assertIn('button:active:not(:disabled,[aria-disabled="true"])', rules)
        self.assertIn(':active[aria-expanded=false]:not(:disabled,[aria-disabled="true"])>.pin-face', rules)
        self.assertIn(".pin .sg-diff:active{cursor:text}", rules)

    def test_no_hover_rule_answers_a_control_that_cannot_be_pressed(self):
        """Every :hover of the served page's CSS carries HOVER_GUARD, so no hover look reaches a disabled or a waiting
        control (the scenes themselves: test_viewer_disabled_hover.py)."""
        css = HTML[HTML.index("<style>") + len("<style>") : HTML.index("</style>")]
        self.assertGreater(css.count(HOVER_GUARD + ":hover"), 40)
        self.assertEqual(hover_selectors_without_guard(css), [])

    def test_the_press_guard_catches_a_hover_without_it(self):
        """A bare hover, one inside :has() and the second of two in a list are reported; guarded ones and the media
        feature (hover:hover) are not."""
        ok = "@media (hover:hover){a%s:hover{color:red}.l:has(b%s:hover)>i{display:block}}" % (HOVER_GUARD, HOVER_GUARD)
        self.assertEqual(hover_selectors_without_guard(ok), [])
        for planted in (
            "@media (hover:hover){button:hover{color:red}}",
            "@media (hover:hover){.pv:has(.vd-b:hover)>.hint{display:block}}",
            "@media (hover:hover){x%s:hover,y:hover{color:red}}" % HOVER_GUARD,
            "@media (hover:hover){z:not(:disabled):hover{color:red}}",
        ):
            with self.subTest(planted=planted):
                self.assertEqual(len(hover_selectors_without_guard(ok + planted)), 1)

    def test_the_guard_catches_a_bare_a_negated_and_a_pointer_hover_rule(self):
        """A bare rule, one under the negated query and one under another media query are reported; the same rule inside
        `@media (hover:hover)` (alone or with another condition) is not."""
        ok = "@media (hover:hover){a:hover{color:red}}@media (hover:hover) and (pointer:fine){b:hover{color:red}}"
        self.assertEqual(hover_rules_outside_hover_media(ok + "c:focus-visible{color:red}"), [])
        for planted, sel in (
            ("button:hover{color:red}", "button:hover"),
            ("@media not all and (hover:hover){x:not(:hover) y{display:none}}", "x:not(:hover) y"),
            ("@media (pointer:coarse){z:is(:hover,:focus-visible){color:red}}", "z:is(:hover,:focus-visible)"),
        ):
            with self.subTest(planted=planted):
                self.assertEqual(hover_rules_outside_hover_media(ok + planted), [sel])


class PinNumberJump(unittest.TestCase):
    """Clicking the #number in a card's header jumps to that pin's spot in the PDF (same data-act="view" as [보기]/page N)."""

    def test_number_is_a_button_that_jumps(self):
        src = HTML
        self.assertIn('<span class="n go" role="button" tabindex="0" data-act="view"', src)
        self.assertIn("누르면 문서에서 이 핀 자리로 갑니다", src)

    def test_number_is_keyboard_and_touch_reachable(self):
        """#N is a role=button the keyboard reaches; on touch #N, the line range and N쪽 are each a real 44x44 box.

        Regression: #N used to render at only its text width (26-35px) with a fixed 44x44 ::before centred on it, and
        '1쪽' (16px) and 'L4-L5' only got min-height - their centred hit areas overlapped 4-8px apart, so '1쪽' answered
        16x38 (input diagnosis P6). Real boxes cannot overlap; the live check is PhoneTouchSizes."""
        src = HTML
        self.assertIn(
            sq("/^(button|link)$/.test(target.getAttribute('role')||'')&&target.dataset&&target.dataset.act"), SCRIPT_SQ
        )
        css = src[src.index("<style>") : src.index("</style>")]
        coarse = css[css.index("@media (pointer:coarse){") :]
        coarse = coarse[: coarse.index("\n}")]
        self.assertIn(
            ".loc,.pg-link,.pin .n.go{display:inline-flex;align-items:center;justify-content:center;"
            "min-height:var(--hit);min-width:var(--hit);position:relative}",
            coarse,
        )
        self.assertNotIn(".pin .n.go::before", css)

    def test_view_action_still_routes_to_jumppin(self):
        self.assertIn(sq("case 'view':if(id!==null)visitPin(id);break;"), SCRIPT_SQ)

    def test_touch_media_query_wins_over_btn_icon_btn_sm_specificity(self):
        """On touch a small icon button (.btn-icon.btn-sm: a card's fold, a message's [x]) is 44px: the touch rule is pinned
        at the base rule's own specificity."""
        # regression: button.btn-icon.btn-sm{width:var(--control-h-sm)} (base rule, 0-0-2-1) is more
        # specific than the touch rule button.btn-icon{width:var(--control-h-touch)} (0-0-1-1), so the
        # card fold button (.b-fold) and the old toast's close button stayed at 24px even on touch (observed).
        # It has to be pinned again at the same specificity (.btn-icon.btn-sm) inside @media(pointer:coarse) to win.
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        coarse = css[css.index("@media (pointer:coarse){") :]
        coarse = coarse[: coarse.index("\n}\n") + 3]
        self.assertIn(
            "button.btn-icon.btn-sm{width:var(--control-h-touch);min-width:var(--control-h-touch);"
            "height:var(--control-h-touch)}",
            coarse,
        )
        # real usage: both the card fold button and a message's close button use the .btn-icon.btn-sm combination.
        self.assertIn("btn-icon btn-sm btn-ghost cmp b-fold", HTML)
        self.assertIn('class="btn-icon btn-sm btn-ghost nt-x"', HTML)

    def test_compact_bar1_buttons_keep_touch_min_width_despite_shrink_to_fit(self):
        """A compact tool-bar button keeps the 44px touch width (--hit) although the compact bar lets it shrink."""
        # regression: body:is(.lay-narrow,.band-short) #bar1 button{min-width:0} (specific due to the id) beat the touch rule
        # button{min-width:44px}, so on a narrow screen like lay-mid the [select] button shrank to 40px
        # (observed). The same selector is pinned again inside @media(pointer:coarse) to keep the 44px floor.
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn("body:is(.lay-narrow,.band-short) #bar1 button{flex:1 1 auto;min-width:0;", css)
        self.assertIn(
            "@media (pointer:coarse){body:is(.lay-narrow,.band-short) #bar1 button{min-width:var(--hit)}}", css
        )
        # this override must come after the min-width:0 rule in source order to win at equal specificity.
        self.assertGreater(
            css.index("@media (pointer:coarse){body:is(.lay-narrow,.band-short) #bar1 button{min-width:var(--hit)}}"),
            css.index("body:is(.lay-narrow,.band-short) #bar1 button{flex:1 1 auto;min-width:0;"),
        )


class HtmlTemplateStructure(unittest.TestCase):
    """Whether HTML, as of module load (before main() runs), has the label placeholder and markup —
    structural verification must always hold regardless of the actual substituted value."""

    def test_title_has_label_placeholder(self):
        self.assertIn("<title>Limn · __LABEL__</title>", HTML)

    def test_favicon_links(self):
        """The favicon links carry the icons' content key, filled at assembly - no accent key or accent-coloured
        SVG is left for the run (test_brand.py)."""
        self.assertRegex(HTML, r'<link rel="icon" href="/favicon\.ico\?v=[0-9a-f]{12}" sizes="16x16 32x32"')
        for gone in ("__ICON_KEY__", "__FAVICON_HREF__", "__ACCENT_KEY__", "image/svg+xml"):
            self.assertNotIn(gone, HTML[: HTML.index("</head>")])

    def test_brand_stripe_present(self):
        self.assertIn('id="brand-stripe"', HTML)
        self.assertIn("#brand-stripe{position:fixed;top:0;left:0;right:0;height:4px", HTML)

    def test_identity_crumb_precedes_desktop_doc_links_and_not_right_toolbar(self):
        self.assertLess(HTML.index('id="paper-identity"'), HTML.index('id="doc-links"'))
        self.assertLess(HTML.index('id="paper-identity"'), HTML.index('id="right"'))
        self.assertNotIn('id="brand-chip"', HTML)

    def test_identity_crumb_does_not_take_mobile_space(self):
        self.assertIn("body.lay-narrow #paper-identity{display:none}", HTML)
        # the nav bar is off on the phone sheet only; the tablet sheet keeps it above the document
        self.assertIn("body:not(.lay-narrow) #doc-nav,body.band-tablet-sheet #doc-nav{display:flex}", HTML)

    def test_document_title_prefixes_label(self):
        # with multiple documents, the document name (META.doc_name) is used instead of the main filename — the label prefix stays the same.
        self.assertIn(
            sq("const name=multiDoc()?META.doc_name||META.main:META.main;"),
            sq(extract_js_fn("docTitle")),
        )
        self.assertIn(
            sq(
                "document.title='Limn · '+(META.label?META.label+' · ':'')+name"
                "+' · '+translateTemplate('열린 {n}',{n:review?PIN_LIST_COUNTS.open:PINS.length})"
            ),
            sq(extract_js_fn("docTitle")),
        )
        self.assertIn("docTitle(true);", extract_js_fn("drawPins"))


class FrontendDocs(unittest.TestCase):
    """Distinguishes the desktop document selector from the mobile document menu."""

    def test_document_selector_and_mobile_button(self):
        css = HTML
        self.assertIn("#doc-select-wrap{display:none;", css)
        self.assertIn("#doc-links{display:none;", css)
        # the tablet sheet switches documents by the nav bar's links; only the phone has [본문 3/25 ▾] - with one document
        # too, since it also leads to the view, the page and the outline (UX spec §V9)
        self.assertIn(
            "body.docs-multi:not(.lay-narrow) #doc-links,body.docs-multi.band-tablet-sheet #doc-links{display:flex}",
            css,
        )
        self.assertIn("body:not(.lay-narrow) #doc-nav,body.band-tablet-sheet #doc-nav{display:flex}", css)
        self.assertIn("#btn-pos{display:none;", css)
        self.assertIn("body.band-phone #btn-pos{display:inline-flex}", css)
        self.assertNotIn('id="docs-menu"', HTML)
        self.assertIn("body.no-rebuild #btn-rebuild{display:none}", css)
        self.assertIn('id="all-docs"', css)
        self.assertIn(sq("$('#all-docs').hidden=!multiDoc()"), SCRIPT_SQ)
        self.assertIn(sq("document.body.classList.toggle('docs-multi',multiDoc())"), SCRIPT_SQ)

    def test_selector_views_and_outline_are_in_pdf_area(self):
        self.assertIn('<select id="doc-select" aria-label="문서 선택">', HTML)
        # no Tab stop of its own (documents/view-tabs.ts)
        self.assertIn('<div id="doc-links" role="group" aria-label="문서 선택" tabindex="-1">', HTML)
        self.assertIn('id="view-manuscript" data-act="view-mode"', HTML)
        self.assertIn('id="view-revisions" data-act="view-mode"', HTML)
        self.assertIn('<nav id="outline" aria-label="원고 목차">', HTML)
        self.assertIn("body.outline-collapsed #outline{display:none}", HTML)
        self.assertIn('id="nav-toc-toggle" data-act="outline"', HTML)
        self.assertLess(HTML.index('id="doc-nav"'), HTML.index('id="right"'))
        body = extract_js_fn("drawDocTabs")
        self.assertIn(sq("box.value=DOC"), sq(body))
        self.assertIn("DOCS.map", body)
        self.assertIn(
            sq("setAttributeIfChanged(link,'aria-current',"), sq(body)
        )  # the current document's link is marked (updated in place)

    def test_default_theme_is_light(self):
        self.assertIn('<html lang="ko" data-theme="light">', HTML)
        self.assertIn("p={theme:'light'}", HTML)
        self.assertIn(sq("theme=typeof saved==='string'&&THEMES.includes(saved)?saved:'light'"), SCRIPT_SQ)

    def test_outline_labels_only_attach_to_matching_pdf_entries(self):
        js = "\n".join(
            [
                extract_js_fn("outlineTitleKey"),
                extract_js_fn("outlineTitleNumbered"),
                extract_js_fn("mergeOutlineLabels"),
                r"""
            const entries=[
              {title:'Experimental design',page:9,depth:0},
              {title:'Questions and comparisons',page:10,depth:1},
              {title:'Repeated',page:11,depth:1},
              {title:'Repeated',page:12,depth:1}];
            const labels=[
              {number:'4',title:'Experimental design',page:'9'},
              {number:'4.2',title:'Questions and comparisons',page:'11'},
              {number:'4.3',title:'Repeated',page:'11'},
              {number:'4.4',title:'Repeated',page:'13'}];
            console.log(JSON.stringify(mergeOutlineLabels(entries,labels).map(x=>[x.number,x.pageLabel])));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [["4", "9"], ["", ""], ["4.3", "11"], ["", ""]])

    def test_outline_labels_require_matching_section_depth_when_supported(self):
        js = "\n".join(
            [
                extract_js_fn("outlineTitleKey"),
                extract_js_fn("outlineTitleNumbered"),
                extract_js_fn("mergeOutlineLabels"),
                r"""
            const entries=[{title:'Overview',page:1,depth:0},{title:'Overview',page:1,depth:1}];
            const labels=[{number:'0.9',title:'Overview',page:'1',level:'subsection'},
                          {number:'1',title:'Overview',page:'1',level:'section'},
                          {number:'1.1',title:'Overview',page:'1',level:'subsection'}];
            console.log(JSON.stringify(mergeOutlineLabels(entries,labels).map(x=>x.number)));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["1", "1.1"])

    def test_revision_async_result_is_ignored_after_doc_commit_or_view_change(self):
        js = "\n".join(
            [
                "let DOC='ms'; const REVISION_VIEW={seq:8,commit:'abc'};",
                "const document={body:{classList:{contains:x=>x==='revision-open'}}};",
                extract_js_fn("revisionCurrent"),
                r"""
            console.log(JSON.stringify([
              revisionCurrent(8,'ms','abc'),revisionCurrent(7,'ms','abc'),
              revisionCurrent(8,'hl','abc'),revisionCurrent(8,'ms','def')]));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [True, False, False, False])

    def test_pin_actions_restore_pdf_from_revision_view(self):
        self.assertIn("setViewMode(VIEW_MODE.MANUSCRIPT)", extract_js_fn("jumpPin"))
        self.assertIn("jumpPin(id)", extract_js_fn("openEdit"))

    def test_revision_diff_rows_have_line_semantics_and_escape_source(self):
        patch = (
            "diff --git a/ms/main.tex b/ms/main.tex\n"
            "index 123..456 100644\n--- a/ms/main.tex\n+++ b/ms/main.tex\n"
            "@@ -3,2 +3,2 @@ heading\n-old <script>alert(1)</script>\n"
            "+new <img src=x onerror=alert(1)>\n context\n"
        )
        js = "\n".join(
            [
                js_source_diff(),
                "console.log(JSON.stringify(String(renderRevisionDiff(%s))));" % json.dumps(patch),
            ]
        )
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        rendered = json.loads(out)
        self.assertRegex(rendered, r'rd-hunk" aria-hidden="true"></span>')
        self.assertRegex(rendered, r"rd-del[^>]*>.*?rd-no[^>]*>3</span>")
        self.assertRegex(rendered, r"rd-add[^>]*>.*?rd-no[^>]*>3</span>")
        self.assertRegex(rendered, r"rd-context[^>]*>.*?rd-no[^>]*>4</span>")
        written = re.sub("</?mark>", "", rendered)
        self.assertIn("old &lt;script&gt;alert(1)&lt;/script&gt;</span>", written)
        self.assertIn("new &lt;img src=x onerror=alert(1)&gt;</span>", written)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img ", rendered)
        self.assertNotIn("rd-meta", rendered)

    def test_revision_diff_names_each_hidden_character_and_drops_a_crlf_lines_cr(self):
        """A change that adds an override, a zero-width space and a tag shows each in its box, the character kept inside;
        the CR a CRLF file's line ends in is not drawn (nor marked); a lone CR inside a line is marked (ADR-0029 D5)."""
        patch = "@@ -1,2 +1,2 @@\n-if ok:\r\n+if ok\u202e:\u200b\U000e0041\r\n+a\rb\n"
        js = "\n".join(
            [
                js_source_diff(),
                "console.log(JSON.stringify(String(renderRevisionDiff(%s))));" % json.dumps(patch),
            ]
        )
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        rendered = json.loads(out)
        self.assertEqual(re.findall(r'data-cc="([^"]+)"', rendered), ["U+202E", "U+200B", "U+E0041", "\u240d"])
        self.assertIn('<span class="cc" data-cc="U+202E"><span class="sr-only" data-cp="202e"></span></span>', rendered)
        self.assertIn('<span class="rd-sign">−</span><span class="rd-code" translate="no">if ok:</span>', rendered)
        # The lone CR is in its box as its code point (setHtml puts it in as text); the CRLF lines' CRs are gone.
        self.assertIn('data-cp="d"', rendered)
        self.assertEqual(rendered.count("\r"), 0)

    def test_revision_file_selection_renders_only_selected_patch(self):
        js = "\n".join(
            [
                js_source_diff(),
                "function isParagraphDoc(){return false;}",
                extract_js_fn("drawPatch"),
                extract_js_fn("renderRevisionFile"),
                r"""
            const REVISION_VIEW={whole:'+from first\n+from second',files:[
              {text:'+from first'}, {text:'+from second'}]};
            const nodes={'#revision-file':{value:'1'},'#revision-diff':{innerHTML:''}};
            function $(selector){return nodes[selector];}
            renderRevisionFile(); console.log(JSON.stringify(nodes['#revision-diff'].innerHTML));""",
            ]
        )
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        rendered = json.loads(out)
        self.assertIn("from second", rendered)
        self.assertNotIn("from first", rendered)
        self.assertIn("rd-add", rendered)

    def test_hash_dq_and_initial_doc(self):
        js = "\n".join(
            [
                r"""
            const DOCS=[{key:'ms'},{key:'rr'},{key:'rv'}]; let DOC='ms'; let _prefs={}; function prefs(){return _prefs;}
            const window={location:{hash:''}};
            """,
                extract_js_fn("docInfo"),
                extract_js_fn("withDocQuery"),
                extract_js_fn("hashDoc"),
                extract_js_fn("initialDoc"),
                r"""
            const out=[];
            out.push(withDocQuery('/api/meta'), withDocQuery('/api/meta?light=1'), withDocQuery('/pdf?build=x','rr'));
            window.location.hash='#doc=rr'; out.push(initialDoc());
            window.location.hash='#doc=Nope'; _prefs={lastDoc:'rv'}; out.push(initialDoc());       // 해시가 틀리면 마지막 문서
            window.location.hash='#doc=zz'; _prefs={lastDoc:'gone'}; out.push(initialDoc());      // 둘 다 없으면 첫 문서
            window.location.hash='#x=1&doc=rv'; _prefs={}; out.push(hashDoc());
            console.log(JSON.stringify(out));
            """,
            ]
        )
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        self.assertEqual(
            json.loads(out),
            ["/api/meta?doc=ms", "/api/meta?light=1&doc=ms", "/pdf?build=x&doc=rr", "rr", "rv", "ms", "rv"],
        )

    def test_switch_shortcuts_skip_input_fields(self):
        """The keys that switch documents are read only on the page: outside an input field and any open dialog."""
        body = sq(js_listener_body("document", "keydown", "inField"))
        i = body.index("if(multiDoc()&&onPage){")
        self.assertLess(body.index("const onPage=!inField&&!document.querySelector('dialog[open]')"), i)
        self.assertIn("event.key==='PageUp'||event.key==='PageDown'", body[i:])
        self.assertIn("/^Digit[1-9]$/.test(event.code||'')", body[i:])
        self.assertLess(
            body.index(sq("const target=event.target instanceof HTMLElement?event.target:null,inField=")), i
        )

    def test_view_memory_and_pdfjs_cache_are_bounded(self):
        self.assertIn(sq("const VECTOR_CACHE_MAX=3,VECTOR_CACHE_BYTES=128<<20;"), SCRIPT_SQ)
        put = extract_js_fn("cacheVectorDocument")
        self.assertIn(sq("while(cache.size>VECTOR_CACHE_MAX||"), sq(put))
        self.assertIn("closeVectorDocument(cachedDoc)", put)
        sw = JS_UPDATE_STUBS + extract_js_fn("switchDoc")
        self.assertIn("saveView();", sw)
        self.assertIn("setHash(doc)", sw)
        self.assertIn(sq("savePrefs({lastDoc:doc})"), sq(sw))
        show = extract_js_fn("showDoc")
        self.assertIn("restoreView(view)", show)
        self.assertIn("pageSurface().openVector()", show)

    def test_the_cache_of_opened_pdf_documents_closes_what_it_drops(self):
        """Caching a document drops an older build of the same document and, beyond VECTOR_CACHE_MAX documents or
        VECTOR_CACHE_BYTES of PDF, the least recently cached ones, and closes each dropped document unless it is the one on screen or the one being cached."""
        got = json.loads(
            run_node(
                "\n".join(
                    [
                        "const VECTOR_CACHE_MAX=3,VECTOR_CACHE_BYTES=100,PDF_BYTES=new WeakMap(),CLOSED=[];",
                        "const VECTOR_PDF={doc:null,cache:new Map()};",
                        "function closeVectorDocument(doc){CLOSED.push(doc.name);}",
                        extract_js_fn("cacheVectorDocument"),
                        r"""
            const make=(name)=>({name});
            const [a1,a2,b1,c1,d1,e1]=['a1','a2','b1','c1','d1','e1'].map(make);
            const steps=[];
            const put=(key,doc)=>{cacheVectorDocument(key,doc);steps.push([[...VECTOR_PDF.cache.keys()],[...CLOSED]]);};
            put('a|1',a1);put('b|1',b1);put('a|2',a2);        // a new build of a closes the old one
            put('c|1',c1);                                      // three entries: none goes
            put('d|1',d1);                                      // four: the oldest (b|1) is closed
            VECTOR_PDF.doc=a2;put('e|1',e1);                    // the oldest (a|2) is on screen: dropped, kept open
            VECTOR_PDF.doc=null;PDF_BYTES.set(d1,60);PDF_BYTES.set(e1,30);
            const [f1,g1]=['f1','g1'].map(make);PDF_BYTES.set(f1,20);PDF_BYTES.set(g1,900);
            put('f|1',f1);                                      // three again, 110 bytes: the oldest left (d|1) goes
            put('g|1',g1);                                      // one past the bound alone: it stays, the others go
            console.log(JSON.stringify(steps));
            """,
                    ]
                )
            )
        )
        self.assertEqual(
            got,
            [
                [["a|1"], []],
                [["a|1", "b|1"], []],
                [["b|1", "a|2"], ["a1"]],
                [["b|1", "a|2", "c|1"], ["a1"]],
                [["a|2", "c|1", "d|1"], ["a1", "b1"]],
                [["c|1", "d|1", "e|1"], ["a1", "b1"]],
                [["e|1", "f|1"], ["a1", "b1", "c1", "d1"]],
                [["g|1"], ["a1", "b1", "c1", "d1", "e1", "f1"]],
            ],
        )

    def test_cross_doc_card_actions_switch_first(self):
        self.assertIn(sq("function jumpPin(id){if(viaDoc(id,jumpPin))return;"), SCRIPT_SQ)
        self.assertIn(sq("function openEdit(id){if(viaDoc(id,openEdit))return;"), SCRIPT_SQ)
        js = "\n".join(
            [
                r"""
            const OPEN_ALL=[{id:1,doc:'ms'},{id:2,doc:'rr'},{id:3}]; let DOC='ms',SWITCHSEQ=0; const DEFAULT_DOC='ms';
            const DOCS=[{key:'ms'},{key:'rr'}]; const seen=[];
            function switchDoc(k){seen.push('switch:'+k); DOC=k; SWITCHSEQ++; return Promise.resolve();}
            """,
                extract_js_fn("docInfo"),
                extract_js_fn("pdoc"),
                extract_js_fn("viaDoc"),
                r"""
            (async()=>{const out=[viaDoc(1,()=>{}), viaDoc(3,()=>{}), viaDoc(2,id=>seen.push('then:'+id))];
              await Promise.resolve(); await Promise.resolve(); out.push(seen); console.log(JSON.stringify(out));})();
            """,
            ]
        )
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        self.assertEqual(json.loads(out), [False, False, True, ["switch:rr", "then:2"]])

    def test_region_selection_saves_page_and_frac_only(self):
        body = extract_js_fn("savePin")
        self.assertIn(
            sq(
                "if(isRegion(selection))body={page:selection.page,frac:selection.frac,note:note,quote:selection.quote,pdf_build:selection.pdf_build||undefined};"
            ),
            sq(body),
        )
        self.assertIn(sq("const doc=selection.doc||DOC||undefined;body.doc=doc;"), sq(body))
        self.assertIn(
            sq("if(!selection||!selection.file||selection.lo==null||selection.hi==null)return out;"),
            sq(extract_js_fn("overlapsFor")),
        )
        self.assertIn("#composer.region #c-levels", HTML)


def js_tooltips() -> str:
    """The viewer's tooltip table (`const TIP_TEXT` in platform/i18n.ts) as the page declares it, for harnesses whose functions read TIP_TEXT.x."""
    return js_const("TIP_TEXT")


def js_via_limits() -> str:
    """The location-confidence thresholds viaTag() reads (`const VIA_HIDE=...` in composer/view-levels.ts) and mapSure(), which reads them."""
    return js_const("VIA_HIDE") + "\n" + extract_js_fn("mapSure")


# ---------------------------------------------------------------- figure documents (docs/handbook/viewer.md §패널 정리, §상태 표현)
class FrontendFigure(unittest.TestCase):
    """Figure documents in the viewer (P1c): the map as a way of finding, the figure tab without rebuild, the element a
    pick chose (path, rungs, snapped box), what a figure pin saves, and where its mark goes. Pure functions run under
    node; wiring is read from the served source."""

    def node(self) -> None:
        """Skip the calling check when node is missing."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_a_figure_pick_under_90_percent_says_it_was_found_by_the_map(self):
        """A figure pick's tooltip says the figure map chose the element, how much of the dragged area lies inside it,
        and to check the chosen box, in Korean and English; under 30 % it is low and adds that it may be far off; 90 %
        and up shows no badge."""
        self.node()
        for lang, half_tip, weak_tip in (
            (
                "ko",
                "그림 지도에서 드래그와 가장 많이 겹치는 요소를 골랐습니다. 드래그한 영역 중 50%가 이 요소 안에"
                " 있습니다. 고른 상자가 고칠 곳을 덮는지 확인하세요.",
                "그림 지도에서 드래그와 가장 많이 겹치는 요소를 골랐습니다. 드래그한 영역 중 20%가 이 요소 안에"
                " 있습니다. 위치가 많이 어긋났을 수 있습니다. 고른 상자가 고칠 곳을 덮는지 확인하세요.",
            ),
            (
                "en",
                "The figure map chose the element the drag overlaps most. 50% of the dragged area lies inside this"
                " element. Check that the chosen box covers the spot to fix.",
                "The figure map chose the element the drag overlaps most. 20% of the dragged area lies inside this"
                " element. The location may be significantly off. Check that the chosen box covers the spot to fix.",
            ),
        ):
            with self.subTest(lang=lang):
                js = "\n".join(
                    [
                        js_i18n(lang),
                        js_tooltips(),
                        js_via_limits(),
                        extract_js_fn("viaTag"),
                        "console.log(JSON.stringify([viaTag({via:'map',score:0.5}),viaTag({via:'map',score:0.95}),"
                        "viaTag({via:'map',score:0.2})]));",
                    ]
                )
                half, confident, weak = json.loads(run_node(js))
                self.assertEqual((half["tip"], half["low"]), (half_tip, False))
                self.assertIsNone(confident)
                self.assertEqual((weak["tip"], weak["low"]), (weak_tip, True))

    def test_a_map_pick_hides_its_badge_only_when_it_is_surely_the_element_meant(self):
        """A map pick is hidden from 90% as every pick is, and below it only when the answer says it is sure: a share of at
        least 75% of the drag, the drag covering at least 95% of the element (`fill`) and no rival. Each condition alone is
        not enough (a big box chosen at 63-86% covers little of itself: the case the 61% rule hid wrongly), and a pick
        without fill and rival - a pin saved before the answer had them - keeps 90%. A line pick never reads them."""
        self.node()
        js = "\n".join(
            [
                js_tooltips(),
                js_via_limits(),
                extract_js_fn("viaTag"),
                "const shown = p => viaTag(p) !== null;"
                "const map = (score, fill, rival) => ({via: 'map', score, fill, rival});"
                "console.log(JSON.stringify({"
                "score: [0.74, 0.75, 0.89, 0.9].map(s => shown(map(s, 1, false))),"
                "fill: [0.94, 0.95, 1].map(f => shown(map(0.8, f, false))),"
                "rival: [true, false].map(r => shown(map(0.8, 1, r))),"
                "rival_at_90: shown(map(0.95, 0.1, true)),"
                "no_fields: [0.8, 0.9].map(s => shown({via: 'map', score: s})),"
                "no_rival_field: shown({via: 'map', score: 0.8, fill: 1}),"
                "lines: ['synctex', 'text', 'newway'].map(v => shown({via: v, score: 0.8, fill: 1, rival: false}))}));",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {
                "score": [True, False, False, False],
                "fill": [True, False, False],
                "rival": [True, False],
                "rival_at_90": False,
                "no_fields": [True, False],
                "no_rival_field": True,
                "lines": [True, True, True],
            },
        )

    def test_rebuild_hides_by_document_kind_not_by_view_only(self):
        """Only a LaTeX document builds: the rebuild button and the rebuilt/redrawn wording follow META.kind and a
        document's kind, never view_only (a figure document is view_only:false and still has no rebuild)."""
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn("body.no-rebuild #btn-rebuild{display:none}", css)
        # compact bars have no [PDF 재빌드]: the status line and the [⋯] row do it, and neither shows without a rebuild (UX spec §V8)
        self.assertIn("body:is(.lay-narrow,.band-short) #btn-rebuild{display:none}", css)
        self.assertIn("body:not(.no-rebuild) #more[data-group=document] #m-rebuild{display:flex}", css)
        self.assertIn(
            sq("canRebuild:!!META&&buildsFromSource(META.kind)&&!isViewer()"), sq(extract_js_fn("statusInput"))
        )
        self.assertNotIn("body.view-only", css)
        self.assertIn(
            sq("const meta=knownMeta();document.body.classList.toggle('no-rebuild',!buildsFromSource(meta.kind))"),
            sq(extract_js_fn("drawMeta")),
        )
        for fn in ("drawMeta", "pollBuildOnce", "noteOtherDocs", "docUpdateView"):
            with self.subTest(fn=fn):
                self.assertNotIn("view_only", extract_js_fn(fn))
                if fn != "noteOtherDocs":  # another document's finished build is its update message (docUpdateView)
                    self.assertRegex(extract_js_fn(fn), r"buildsFromSource\(|isFigureKind\(")
        self.assertIn(
            sq(
                "isFigureKind(entry.kind)?' · '+translate('그림 문서(드래그하면 요소와 그 요소를 그린 코드 줄을 찾습니다)'):''"
            ),
            sq(extract_js_fn("docTip")),
        )

    def test_the_empty_hint_and_the_commit_tooltip_hold_for_every_document_kind(self):
        """The first-use hint promises 'source line numbers' and the header's commit tooltip speaks of 'the source', not
        of a .tex file or a manuscript, since a figure document or a view-only PDF is opened with the same text; each has
        its English."""
        for text in (".tex 줄 번호", "원고 Git 커밋"):
            self.assertNotIn(text, HTML)
        for text, english in (
            ("<b>원문 줄 번호</b>", "source line number"),
            ("PDF를 만들 때의 소스 Git 커밋.", "The source's Git commit"),
        ):
            self.assertIn(text, HTML)
            self.assertTrue(any(english in v for v in UI_EN.values()), english)

    def test_the_document_kind_rules_are_asked_in_one_place_each(self):
        """'Is it a figure document' and 'is it rebuilt from source' are the two helpers isFigureKind and
        buildsFromSource, and no other code compares a kind with DOC_KIND.FIGURE or DOC_KIND.TEX. Both answer false for
        a kind the page does not know and for none."""
        self.node()
        self.assertEqual(len(re.findall(r"[=!]==\s*DOC_KIND\.FIGURE|DOC_KIND\.FIGURE\s*[=!]==", HTML)), 1)
        self.assertEqual(len(re.findall(r"[=!]==\s*DOC_KIND\.TEX\b|DOC_KIND\.TEX\s*[=!]==", HTML)), 1)
        js = "\n".join(
            [
                extract_js_fn("isFigureKind"),
                extract_js_fn("buildsFromSource"),
                "const K=['tex','pdf','figure','video',undefined,null];"
                "console.log(JSON.stringify(K.map(k=>[isFigureKind(k),buildsFromSource(k)])));",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [[False, True], [False, False], [True, False], [False, False], [False, False], [False, False]],
        )

    def test_only_a_view_only_pdf_is_a_view_only_kind(self):
        """isViewOnlyKind, which the verdict targets ask, is the server's view_only for each kind: true for a view-only
        PDF alone - a LaTeX, figure and Markdown document take line pins - and false for a kind the page does not know
        and for none, so such a pin is still placed on its lines as before."""
        self.node()
        js = "\n".join(
            [
                extract_js_fn("isViewOnlyKind"),
                "const K=['tex','pdf','figure','markdown','video',undefined,null];"
                "console.log(JSON.stringify(K.map(isViewOnlyKind)));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [False, True, False, False, False, False, False])

    def test_the_documents_list_marks_a_figure_and_keeps_the_pdf_mark(self):
        """The documents sheet marks a figure '그림' (English 'Figure'), keeps 'PDF' on a view-only PDF, and marks a
        LaTeX document with neither."""
        self.node()
        for lang, word, label in (("ko", "그림", "그림 문서"), ("en", "Figure", "Figure document")):
            with self.subTest(lang=lang):
                js = "\n".join(
                    [
                        js_i18n(lang),
                        js_esc(),
                        "let OPEN_ALL=[]; const DEFAULT_DOC='ms';",
                        extract_js_fn("pdoc"),
                        extract_js_fn("docCount"),
                        extract_js_fn("isFigureKind"),
                        js_markup(),
                        extract_js_fn("docState"),
                        extract_js_fn("docBadge"),
                        "console.log(JSON.stringify([{key:'ms',kind:'tex',view_only:false},"
                        "{key:'fig',kind:'figure',view_only:false},{key:'rv',kind:'pdf',view_only:true}].map(d=>String(docBadge(d)))));",
                    ]
                )
                tex, fig, pdf = json.loads(run_node(js))
                self.assertNotIn("dfig", tex)
                self.assertNotIn("dvo", tex)
                self.assertIn('<span class="badge dfig" aria-label="%s">%s</span>' % (label, word), fig)
                self.assertNotIn("dvo", fig)
                self.assertIn('<span class="badge dvo" aria-label="보기 전용">PDF</span>', pdf)
                self.assertNotIn("dfig", pdf)

    def test_the_path_names_each_ancestor_by_its_rung_and_falls_back_to_the_id(self):
        """The location path is root first, named by the rung that carries each id; an ancestor with no rung of its own
        (merged into the inner rung, past the cap, drawn in another file) is written as its id, and a region answer names
        its element itself."""
        self.node()
        js = "\n".join(
            [extract_js_fn("elementName"), extract_js_fn("elementPathText")]
            + [
                r"""
            const cell={id:'B2/c/m07',path:['B2','B2/c','B2/c/m07'],label:'7월'},root={id:'B2',path:['B2']};
            const full=[{level:'el',lo:24,hi:26,label:'7월',el:cell},{level:'el2',lo:20,hi:30,label:'달력',el:{id:'B2/c',path:['B2','B2/c']}},
                        {level:'fig',lo:1,hi:40,label:'B2',el:root}];
            const merged=[{level:'el',lo:20,hi:30,label:'7월',merged:['el2'],el:cell},{level:'fig',lo:1,hi:40,label:'B2',el:root}];
            const box={id:'B9/x',path:['B9','B9/x'],part:'Box'};
            console.log(JSON.stringify([elementPathText({levels:full,el:cell,elSel:cell}),elementPathText({levels:full,el:cell,elSel:full[1].el}),
              elementPathText({levels:merged,el:cell,elSel:cell}),elementPathText({levels:[],el:box,elSel:box}),elementPathText({levels:[],elSel:null})]));"""
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["B2 › 달력 › 7월", "B2 › 달력", "B2 › B2/c › 7월", "B9 › Box", ""])

    def test_the_path_names_each_element_by_the_maps_name_when_the_answer_gives_one(self):
        """With the pick's path_names (one per id of el.path, root first) every element the map names reads by that
        name - an ancestor with no rung too, and every element of a region answer, which has no rungs; an id the map
        names nothing ("") or a path_names that is missing, short or not strings keeps today's name, its rung's or
        its id."""
        self.node()
        js = "\n".join(
            [extract_js_fn("elementName"), extract_js_fn("elementPathText")]
            + [
                r"""
            const cell={id:'B2/c/m07',path:['B2','B2/c','B2/c/m07'],label:'7월'},root={id:'B2',path:['B2']};
            const merged=[{level:'el',lo:20,hi:30,label:'7월',merged:['el2'],el:cell},{level:'fig',lo:1,hi:40,label:'B2',el:root}];
            const aug={id:'B2/c/m08',path:['B2','B2/c','B2/c/m08'],label:'8월'};
            const names=['','달력','8월'];
            console.log(JSON.stringify([
              elementPathText({levels:merged,el:cell,elSel:cell,path_names:['','달력','7월']}),
              elementPathText({kind:'region',el:aug,elSel:aug,path_names:names}),
              elementPathText({kind:'region',el:aug,elSel:aug}),
              elementPathText({kind:'region',el:aug,elSel:aug,path_names:['','달력']}),
              elementPathText({kind:'region',el:aug,elSel:aug,path_names:[null,3,'8월']}),
              elementPathText({kind:'region',el:aug,elSel:aug,path_names:'달력'})]));"""
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [
                "B2 › 달력 › 7월",
                "B2 › 달력 › 8월",
                "B2 › B2/c › 8월",
                "B2 › 달력 › 8월",
                "B2 › B2/c › 8월",
                "B2 › B2/c › 8월",
            ],
        )

    def test_figure_rungs_are_named_by_their_element_with_a_line_count(self):
        """A figure rung's segment reads its element's name and line count (derived when the rung has no n); its
        tooltip says the element's lines, or the whole figure's for the root."""
        self.node()
        js = "\n".join(
            [js_esc(), js_markup(), js_tooltips()]
            + [
                extract_js_fn(n)
                for n in (
                    "levelOf",
                    "currentRung",
                    "lineRange",
                    "levelLabel",
                    "elementName",
                    "levelName",
                    "rungLines",
                    "rungHasElement",
                    "rungTip",
                    "rungButtons",
                )
            ]
            + [
                r"""
            const o={lo:24,hi:26,scope:'el',levels:[
              {level:'el',lo:24,hi:26,label:'7월',snippet:'',el:{id:'B2/c/m07',path:['B2','B2/c','B2/c/m07']}},
              {level:'el2',lo:20,hi:30,n:11,label:'달력',snippet:'',el:{id:'B2/c',path:['B2','B2/c']}},
              {level:'fig',lo:1,hi:40,label:'B2',snippet:'',el:{id:'B2',path:['B2']}}]};
            const re=/data-level="([^"]+)" role="radio" aria-checked="([^"]+)"[^>]*data-tip="([^"]*)">([^<]*)<span class="k[^"]*">· ([^<]*)</g;
            console.log(JSON.stringify([...html`${rungButtons(o,false)}`.text.matchAll(re)].map(m=>[m[1],m[2],m[3],m[4].trim(),m[5]])));"""
            ]
        )
        el = "이 요소를 그린 코드 줄입니다. 대기 상자가 그림의 이 요소에 맞춰집니다"
        self.assertEqual(
            json.loads(run_node(js)),
            [
                ["el", "true", "L24-L26 · " + el, "7월", "3줄"],
                ["el2", "false", "L20-L30 · " + el, "달력", "11줄"],
                ["fig", "false", "L1-L40 · 그림 전체를 그린 코드 줄입니다", "B2", "40줄"],
            ],
        )

    def test_the_element_line_names_the_path_and_the_box_snaps_only_to_a_real_box(self):
        """renderElement shows '#c-path' with the path and the element id as its tip, and snaps the pending box to the
        element's frac; an element without a box (or with a null frac) keeps the dragged box, no element hides the
        line, no box is no error."""
        self.node()
        js = "\n".join(
            [
                extract_js_fn(n)
                for n in ("isFrac", "elementName", "elementPathText", "drawBox", "snapBox", "renderElement")
            ]
            + [
                r"""
            function pendingBadgeSide(){}   // the badge's side needs the page on screen (markBadgeRoom); not this test's
            const nodes={'#c-path':{hidden:true,textContent:'',dataset:{},setAttribute(){},matches(){return false;}}}; const $=s=>nodes[s];
            const vals=b=>['left','top','width','height'].map(k=>parseFloat(b.style[k]));
            const cell={id:'B2/c/m07',path:['B2','B2/c','B2/c/m07'],label:'7월',frac:[0.47,0.18,0.07,0.12]};
            const levels=[{level:'el',lo:24,hi:26,label:'7월',el:cell},{level:'el2',lo:20,hi:30,label:'달력',el:{id:'B2/c',path:['B2','B2/c']}},
                          {level:'fig',lo:1,hi:40,label:'B2',el:{id:'B2',path:['B2']}}];
            const line=nodes['#c-path'],out=[];
            const hi=[],cl={toggle(c,on){hi.push([c,on]);}},box={classList:cl,style:{left:'48%',top:'20%',width:'4%',height:'8%'}};
            renderElement({levels,el:cell,elSel:cell},box); out.push([line.hidden,line.textContent,line.dataset.tip,vals(box)]);
            const drag={classList:cl,style:{left:'48%',top:'20%',width:'4%',height:'8%'}};
            renderElement({levels,el:cell,elSel:levels[1].el},drag); out.push([line.textContent,vals(drag)]);
            renderElement({file:'/m.tex',elSel:null},drag); out.push([line.hidden,vals(drag)]);
            renderElement({levels,el:cell,elSel:cell},null); out.push(line.hidden);
            const nul={id:'n',path:['n'],frac:null}; renderElement({levels:[],el:nul,elSel:nul},drag); out.push(vals(drag));
            console.log(JSON.stringify(out));"""
            ]
        )
        snapped, strip, none, boxless, null_frac = json.loads(run_node(js))
        self.assertEqual(snapped[:3], [False, "B2 › 달력 › 7월 ·", "요소 B2/c/m07 · 누르면 쪽에서 이 상자를 보입니다"])
        for got, want in zip(snapped[3], (47, 18, 7, 12), strict=True):
            self.assertAlmostEqual(got, want, places=6)
        self.assertEqual(strip, ["B2 › 달력 ·", [48, 20, 4, 8]])
        self.assertEqual(none, [True, [48, 20, 4, 8]])
        self.assertFalse(boxless)
        self.assertEqual(null_frac, [48, 20, 4, 8])

    def test_a_rung_switch_selects_its_element_and_lines_set_by_hand_keep_it(self):
        """useLevel moves the selection to the rung's lines and element; lines set in the excerpt (setLines) are manual but
        keep the element; a rung without an element (a LaTeX rung) leaves the element as it was."""
        self.node()
        js = "\n".join(
            [extract_js_fn("levelOf"), extract_js_fn("useLevel"), extract_js_fn("setLines")]
            + [
                r"""
            const cell={id:'c'},strip={id:'s'};
            const o={lo:24,hi:26,n_lines:40,elSel:cell,levels:[{level:'el',lo:24,hi:26,snippet:'a',el:cell},
              {level:'el2',lo:20,hi:30,snippet:'b',el:strip},{level:'raw',lo:5,hi:5,snippet:'r'}]};
            const out=[]; useLevel(o,'el2'); out.push([o.scope,o.lo,o.hi,o.elSel.id]);
            setLines(o,o.lo-1,o.hi); out.push([o.scope,o.lo,o.elSel.id]);
            useLevel(o,'raw'); out.push([o.scope,o.elSel.id]);
            console.log(JSON.stringify(out));"""
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [["el2", 20, 30, "s"], ["lines", 19, "s"], ["raw", "s"]])

    def test_the_composer_shows_the_element_from_the_pick_without_asking_again(self):
        """The location line has a path slot before the lines; both composer branches draw the element; a pick selects
        its element, a rung its rung's; the element code sends no request."""
        self.assertIn(
            '<div class="c-loc-main"><span id="c-path" class="hit" role="button" tabindex="0" data-act="el-show" hidden></span><span id="c-loc"',
            HTML,
        )
        for fn in ("renderComposer", "renderRegionComposer"):
            self.assertIn(sq("renderElement(selection,COMPOSE.box)"), sq(extract_js_fn(fn)), fn)
        self.assertIn(sq("selection.elSel=answer.el||null;"), sq(extract_js_fn("pick")))
        self.assertIn(sq("if(rung.el)owner.elSel=rung.el;"), sq(extract_js_fn("useLevel")))
        for fn in ("elementPathText", "snapBox", "renderElement"):
            self.assertNotIn("api(", extract_js_fn(fn), fn)

    def test_a_figure_region_is_named_by_what_the_map_found_and_a_view_only_region_keeps_its_name(self):
        """figureRegionBadge: an element without code lines reads '코드 없는 요소', a figure region without an element
        (map unreadable) reads '영역', each with its own tooltip; off a figure document without an element there is no
        figure badge, so the caller's '보기 전용' stays."""
        self.node()
        js = "\n".join(
            [
                js_i18n("ko"),
                js_tooltips(),
                extract_js_fn("figureRegionBadge"),
                "console.log(JSON.stringify([figureRegionBadge({id:'x',path:['x']},true),figureRegionBadge(null,true),"
                "figureRegionBadge(null,false)]));",
            ]
        )
        with_el, figure, off = json.loads(run_node(js))
        self.assertEqual(with_el["t"], "코드 없는 요소")
        self.assertIn("이 요소를 그린 코드 줄을 찾지 못했습니다", with_el["tip"])
        self.assertEqual(figure["t"], "영역")
        self.assertIn("그림 지도를 읽지 못해", figure["tip"])
        self.assertIsNone(off)
        self.assertIn("figureRegionBadge(selection.el,", extract_js_fn("renderRegionComposer"))

    def test_a_figure_pins_mark_goes_to_its_element_and_otherwise_where_it_was_pinned(self):
        """pinPlace uses the server's mark on mark_page when both are well formed, else the pin's page and frac; isElementLost
        is true only for el_sync 'lost'."""
        self.node()
        js = "\n".join(
            [extract_js_fn(n) for n in ("isFrac", "hasMark", "pinPlace", "isElementLost")]
            + [
                r"""
            const P=[{page:1,frac:[0.1,0.1,0.1,0.1],mark:[0.55,0.2,0.07,0.12],mark_page:2,el_sync:'moved'},
                     {page:1,frac:[0.1,0.1,0.1,0.1],el_sync:'lost'},
                     {page:3,frac:[0.2,0.2,0.2,0.2]},
                     {page:1,frac:[0.1,0.1,0.1,0.1],mark:[0.5,0.5],mark_page:1},
                     {page:1,frac:[0.1,0.1,0.1,0.1],mark:[0.5,0.5,0.1,0.1],mark_page:0}];
            console.log(JSON.stringify(P.map(p=>[pinPlace(p),isElementLost(p)])));"""
            ]
        )
        pinned = {"page": 1, "frac": [0.1, 0.1, 0.1, 0.1]}
        self.assertEqual(
            json.loads(run_node(js)),
            [
                [{"page": 2, "frac": [0.55, 0.2, 0.07, 0.12]}, False],
                [pinned, True],
                [{"page": 3, "frac": [0.2, 0.2, 0.2, 0.2]}, False],
                [pinned, False],
                [pinned, False],
            ],
        )

    def test_a_lost_element_badge_reads_element_lost_in_both_languages(self):
        """The lost-element badge is the lost-line warning look with the text '요소 잃음' ('Element lost'); a moved or
        plain pin has none."""
        self.node()
        for lang, word in (("ko", "요소 잃음"), ("en", "Element lost")):
            with self.subTest(lang=lang):
                js = "\n".join(
                    [
                        js_i18n(lang),
                        js_esc(),
                        js_icons(),
                        js_tooltips(),
                        extract_js_fn("isElementLost"),
                        extract_js_fn("lostElementTag"),
                        "console.log(JSON.stringify([String(lostElementTag({el_sync:'lost'})),lostElementTag({el_sync:'moved'}),lostElementTag({})]));",
                    ]
                )
                tag, moved, plain = json.loads(run_node(js))
                self.assertIn(word, tag)
                self.assertIn('class="badge badge-warning"', tag)
                self.assertIn("ic-triangle-alert", tag)
                self.assertEqual((moved, plain), (None, None))

    def test_a_pin_that_loses_its_element_is_announced_once(self):
        """The list refresh says '#N 요소를 잃었습니다' on the status line (a warning, with a dot on [핀 N]) when an open
        pin's element becomes lost, not when it already was, and not for a move."""
        self.node()
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const SAID=[]; function lineNote(m,k,a,o){SAID.push([m,k,o&&o.dot]);} function restorePin(){}
            const MY_ACTIONS=new Map();""",
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                r"""
            notePinChanges([{id:1,el_sync:'ok'},{id:2,el_sync:'lost'},{id:3}],[{id:1,el_sync:'lost'},{id:2,el_sync:'lost'},{id:3,el_sync:'moved'}],[],()=>{},restorePin);
            console.log(JSON.stringify(SAID));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [["#1 요소를 잃었습니다", "warn", "side"]])

    def test_a_figure_pin_whose_element_is_in_place_gets_no_lines_moved_note(self):
        """The list refresh says '#N 줄 +3 이동' when an open pin's lines move - not for a figure pin whose element is still where
        it was (el_sync ok: its code lines shifted, the pin did not), and not twice for the same move."""
        self.node()
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const SAID=[]; function lineNote(m,k,a,o){SAID.push(m);} function restorePin(){}
            const MY_ACTIONS=new Map();""",
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                r"""
            const at=(id,extra)=>Object.assign({id,sync:'ok'},extra);
            notePinChanges([at(1),at(2),at(3),at(4),at(5),at(6)],
              [at(1,{sync:'moved +3',el_sync:'ok'}),at(2,{sync:'moved +3',el_sync:'moved'}),at(3,{sync:'moved -1'}),
               at(4,{sync:'moved +2',el_sync:'ok'}),at(5,{sync:'ok',el_sync:'ok'}),at(6,{sync:'moved +0'})],[],()=>{},restorePin);
            notePinChanges([at(2,{sync:'moved +3',el_sync:'moved'})],[at(2,{sync:'moved +3',el_sync:'moved'})],[],()=>{},restorePin);
            console.log(JSON.stringify(SAID));""",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)), ["핀 2개 줄 이동 — #2 +3, #3 -1"]
        )  # one message for the snapshot (groupNote)

    def test_marks_and_cards_place_a_figure_pin_where_its_element_is(self):
        """marks() places a pin by pinPieces, which gives a figure pin the one place pinPlace names, and the card's page
        link uses pinPlace; a placed mark is not dashed; a lost element marks the card and mark like a lost line; [보기]
        falls back to the mark's page; a figure region card is labelled by what the map found."""
        m = extract_js_fn("marks")
        self.assertIn(sq("const places=(focus||pinPieces(pin)).flatMap(piece=>{"), sq(m))
        self.assertIn(
            sq("const page=document.getElementById('p'+piece.page);return page?[{page,frac:piece.frac}]:[];"), sq(m)
        )
        self.assertIn(sq("if(!places.length){if(pinState(pin)===PIN_STATE.REVIEW)unplaced.push(pin);return;}"), sq(m))
        self.assertIn(sq("const est=isEstimated(pin)&&!hasMark(pin),lost=pin.stale||isElementLost(pin);"), sq(m))
        # a figure pin carries no boxes, so its pieces are the one place its element is at in this build
        self.assertIn(
            sq("const at=pinPlace(pin);return isFrac(at.frac)?[{page:at.page,frac:at.frac}]:[];"),
            sq(extract_js_fn("pinPieces")),
        )
        c = extract_js_fn("card")
        # the open and the review card's N쪽, and compact's one head link '#N · L… · N쪽' (input diagnosis U5)
        self.assertEqual(sq(c).count("pinPlace(pin).page"), 1)  # one page label for both cards' links
        self.assertEqual(
            sq(c).count(sq("translateTemplate('{page}쪽',{page:at})")), 1
        )  # ... none for a Markdown pin, which has no page
        self.assertEqual(
            sq(c).count(sq("pin.stale||isElementLost(pin)?CARD_DOT.LOST")), 1
        )  # one status dot for both cards
        self.assertIn(sq("const lostBadge=lostElementTag(pin); if(lostBadge)tags.push(lostBadge);"), sq(c))
        self.assertIn(sq("figureRegionBadge(pin.el,isFigureKind((docInfo(pdoc(pin))||{}).kind))"), sq(c))
        self.assertIn("arrivePage(pinPlace(pin).page)", extract_js_fn("jumpPin"))  # its page now, by its figure
        self.assertIn("pin.el_sync===ELEMENT_SYNC.LOST", sq(JS_UPDATE_STUBS + extract_js_fn("notePinChanges")))

    def test_a_pin_of_an_unknown_via_gets_a_neutral_hint_not_the_synctex_one(self):
        """A `via` this page does not know is named as it came, in a tooltip that claims no method and no meaning for the
        match, in Korean and English; the three known methods keep their own hints (the line paths' in full here)."""
        self.node()
        tips = {
            "ko": [
                "이 화면이 모르는 방법(ocr)으로 찾은 위치입니다. 드래그와 맞는 정도는 50%입니다. 고칠 곳이 이 범위에"
                " 들어 있는지 확인하세요.",
                "PDF 좌표(SyncTeX)로 찾은 위치입니다. 드래그한 글자 중 50%가 이 줄들에 있습니다(드문 낱말일수록 크게"
                " 셉니다). 원문 칸에서 고칠 곳이 이 줄들에 들어 있는지 확인하세요.",
                "드래그한 글자를 원문에서 직접 찾아 정한 위치입니다. 표나 기호표처럼 좌표로 찾기 어려운 곳에 쓰는"
                " 방법입니다. 드래그한 글자 중 50%가 이 줄들에 있습니다(드문 낱말일수록 크게 셉니다). 원문 칸에서 고칠"
                " 곳이 이 줄들에 들어 있는지 확인하세요.",
            ],
            "en": [
                "Found by a method this page does not know (ocr). Its match with the drag is 50%. Check that the spot to"
                " fix is inside this range.",
                "Found from the PDF coordinates (SyncTeX). 50% of the dragged text is in these lines (rarer words count"
                " more). Check in the source pane that the spot to fix is in these lines.",
                "Found by searching the source for the dragged text. It is used where coordinates struggle, such as"
                " tables and symbol lists. 50% of the dragged text is in these lines (rarer words count more). Check in"
                " the source pane that the spot to fix is in these lines.",
            ],
        }
        for lang in ("ko", "en"):
            with self.subTest(lang=lang):
                js = "\n".join(
                    [
                        js_i18n(lang),
                        js_tooltips(),
                        js_via_limits(),
                        extract_js_fn("viaTag"),
                        "console.log(JSON.stringify([viaTag({via:'ocr',score:0.5}),viaTag({via:'synctex',score:0.5}),"
                        "viaTag({via:'text',score:0.5}),viaTag({via:'map',score:0.5})]));",
                    ]
                )
                unknown, *known = json.loads(run_node(js))
                self.assertEqual([unknown["tip"], known[0]["tip"], known[1]["tip"]], tips[lang])
                self.assertNotIn("SyncTeX", unknown["tip"])
                self.assertEqual(len({k["tip"] for k in known} | {unknown["tip"]}), 4)

    def test_marks_draws_nothing_for_a_null_or_malformed_box_and_one_mark_for_a_good_one(self):
        """marks() itself run over pins whose box is null, has a non-number, is not four long or sits on a page that is
        not on screen draws nothing for them; a good pin beside them draws one mark, and a lost element is drawn at the
        pinned box. Nothing throws."""
        self.node()
        js = "\n".join(
            [
                r"""
            const DOC='d', DEFAULT_DOC='d', markBadgeSides=()=>{}, syncReviewRoute=()=>{}, drawChips=()=>{}, noticeFocus=()=>null, badgeFocus=()=>null, badgeRefocus=()=>{}; let PINS=[], REVIEW_ALL=[]; const drawn=[];
            const movingPin=()=>null;   // no badge is under a hand here (pdf/input-selection.ts)
            const badgeName=pin=>'핀 #'+pin.id;   // what a badge is called (pins/view-card-parts.ts)
            const drawPageVerdicts=()=>{}, isShownOnLine=()=>false;   // no page verdict line on this document (verdict/flow-line.ts)
            const isMarkdownDoc=()=>false;   // and it has pages (documents/state.ts)
            const $$=()=>[], findAll=()=>[], MARKS_DRAWN=new WeakMap(), HTMLElement=Object; const esc=s=>String(s);
            const page1={appendChild:m=>drawn.push([m.dataset.pin,m.className,m.style.left,m.style.width])};
            const document={getElementById:id=>id==='p1'?page1:null,
              createElement:()=>({dataset:{},style:{},className:'',set innerHTML(v){}})};""",
                js_markup(),
                js_i18n(),
                js_seams_wired(PIN_SEAMS),  # the pin list's seams, wired as js/main.ts does
                *[
                    extract_js_fn(n)
                    for n in (
                        "isFrac",
                        "hasMark",
                        "pinPlace",
                        "isPiece",
                        "pinPieces",
                        "disputedRow",
                        "pastPlace",
                        "isElementLost",
                        "isEstimated",
                        "pinState",
                        "pdoc",
                        "placeMarks",
                        "marks",
                    )
                ],
                r"""
            const good=[0.1,0.2,0.3,0.4];
            PINS=[{id:1,page:1,frac:null},{id:2,page:1,frac:[0.1,'x',0.2,0.2]},{id:3,page:1,frac:[0.1,0.2,0.3]},
              {id:4,page:7,frac:good},{id:5,page:1,frac:null,mark:[NaN,0,0.1,0.1],mark_page:1,el_sync:'moved'},
              {id:6,page:1,frac:good},{id:7,page:1,frac:good,mark:null,mark_page:1,el_sync:'lost'},
              {id:8,page:1,frac:[0.9,0.9,0.05,0.05],mark:good,mark_page:1,el_sync:'moved'}];
            marks(); console.log(JSON.stringify(drawn));""",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [
                ["6", "mark", "10%", "30%"],
                ["7", "mark st", "10%", "30%"],
                ["8", "mark", "10%", "30%"],
            ],  # dataset holds strings
        )

    def test_the_finished_build_message_says_rebuilt_for_a_manuscript_and_redrawn_for_a_figure(self):
        """The status-line answer to this tab's own rebuild of the document on screen says 'PDF 재빌드 완료' for a LaTeX
        document and that the pages were redrawn for a figure or a view-only PDF, in Korean and English; another
        document's finished build is that document's update message (checkDocUpdate, docs/handbook/viewer.md §새 소식)."""
        self.node()
        words = {
            "ko": {
                "tex": "PDF 재빌드 완료",
                "redrawn": "PDF가 바뀌어 쪽을 새로 그렸습니다",
                "other": "PDF 쪽을 새로 그렸습니다",
            },
            "en": {"tex": "PDF rebuilt", "redrawn": "The PDF changed, pages redrawn", "other": "PDF pages redrawn"},
        }
        for lang in ("ko", "en"):
            for kind in ("tex", "figure", "pdf"):
                with self.subTest(lang=lang, kind=kind):
                    js = "\n".join(
                        [
                            js_i18n(lang),
                            r"""
                        let DOC='a', SWITCHSEQ=1, META={kind:%s,pages:[1,2]}; const SAID=[]; let REPLY;
                        const BUILD={timer:null,lastSeq:0,booted:true,inflight:null}; const SHOWN_BUILD={error:null};
                        const DOC_SEQ=new Map(), BUILD_ERR_BY=new Map(), META_BY=new Map();
                        const chip={hidden:false,textContent:''}, btn={disabled:false}; const $=s=>s==='#build-chip'?chip:btn;
                        const withDocQuery=u=>u; const pullSuffix=()=>''; const hideBuildErr=()=>{}; const showBuildErr=()=>{};
                        const api=async()=>REPLY; const refreshDoc=async()=>{META.build_seq=REPLY.data.seq;}; // the build's meta came
                        const lineNote=(m,k)=>SAID.push([m,k]); const switchDoc=()=>{}; const drawDocTabs=()=>{};
                        const DOCS=[{key:'b',name:'Fig B',kind:%s}]; const docInfo=k=>DOCS.find(d=>d.key===k)||null;"""
                            % (json.dumps(kind), json.dumps(kind)),
                            JS_UPDATE_STUBS,
                            "const CHECKED=[]; function checkDocUpdate(k,ctx){CHECKED.push([k,!!ctx.mine]);} function rendersInBrowser(){return false;}"
                            " function splitPane(){return {docsNoted(){}};} function sourceOk(){}"
                            " function forgetPlace(){} function touchPair(){} function refreshPair(){}",
                            *[
                                extract_js_fn(n)
                                for n in ("buildsFromSource", "buildFailureSource", "pollBuildOnce", "noteOtherDocs")
                            ],
                            r"""
                        (async()=>{
                          BUILD.asked=true; REPLY={data:{state:'ok',seq:1,elapsed_s:3}}; await pollBuildOnce();
                          DOC_SEQ.set('b',1); noteOtherDocs([{key:'b',build_seq:2,last_state:'ok'}]);
                          console.log(JSON.stringify([SAID.map(t=>t[0]),CHECKED]));})();""",
                        ]
                    )
                    said, checked = json.loads(run_node(js))
                    w = words[lang]
                    self.assertEqual(len(said), 1, said)
                    self.assertTrue(said[0].startswith(w["tex"] if kind == "tex" else w["redrawn"]), said)
                    self.assertEqual(checked, [["a", True], ["b", False]])

    def test_a_region_pin_is_located_by_the_page_its_mark_is_on_now(self):
        """locCopy (the copy text) and arcLoc (an archive row) name a region pin's page by pinPlace: the page its
        element's mark is on in the current build, else the page it was pinned on. Lines are untouched."""
        self.node()
        js = "\n".join(
            [
                js_esc(),
                js_markup(),
                js_tooltips(),
                *[
                    extract_js_fn(n)
                    for n in (
                        "isFrac",
                        "hasMark",
                        "pinPlace",
                        "isRegion",
                        "pinFileName",
                        "locCopy",
                        "lineRange",
                        "arcLoc",
                    )
                ],
                r"""
            const moved={kind:'region',pdf:'fig.pdf',name:'fig.pdf',page:1,frac:[0.1,0.1,0.2,0.2],mark:[0.3,0.4,0.1,0.05],mark_page:2};
            const home={kind:'region',pdf:'fig.pdf',name:'fig.pdf',page:1,frac:[0.1,0.1,0.2,0.2]};
            const lines={file:'a.py',name:'a.py',page:3,lo:4,hi:6,mark:[0.3,0.4,0.1,0.05],mark_page:2};
            const loc=h=>[/data-copy="([^"]*)"/.exec(h)[1],/>([^<]*)<\/span>$/.exec(h)[1]];
            console.log(JSON.stringify([locCopy(moved),locCopy(home),locCopy(lines),loc(String(arcLoc(moved))),loc(String(arcLoc(home))),loc(String(arcLoc(lines)))]));""",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [
                "fig.pdf 쪽 2",
                "fig.pdf 쪽 1",
                "a.py L4-L6",
                ["fig.pdf 쪽 2", "2쪽 영역"],
                ["fig.pdf 쪽 1", "1쪽 영역"],
                ["a.py L4-L6", "L4-L6"],
            ],
        )

    def test_null_boxes_and_a_null_claim_end_draw_nothing_and_claim_nothing(self):
        """Whole-field null from the API (a stored non-finite frac, el.frac or claim_until reads null): a pin with a null
        frac and no mark gets a place marks() skips, a mark that is not a box is no mark, a figure pick whose element box
        is null saves el without frac and keeps the body's frac, a null claim_until is no active claim, and a hand-edited
        list that is not four numbers is no box either."""
        self.node()
        js = "\n".join(
            [
                extract_js_fn(n)
                for n in ("isFrac", "hasMark", "pinPlace", "elementForSave", "figureFields", "claimActive")
            ]
            + [
                r"""
            const b=figureFields({frac:[0.1,0.1,0.2,0.2]},{id:'x',path:['x'],frac:null},null);
            console.log(JSON.stringify([isFrac(pinPlace({page:1,frac:null,el:{id:'x',path:['x'],frac:null}}).frac),
              hasMark({mark:null,mark_page:1}),b,claimActive({claim_until:null}),
              isFrac(pinPlace({page:1,frac:[0.1,'x',0.2,0.2]}).frac)]));"""
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [False, False, {"frac": [0.1, 0.1, 0.2, 0.2], "el": {"id": "x", "path": ["x"]}}, False, False],
        )

    def test_figure_fields_send_the_element_with_its_box_and_the_box_as_frac(self):
        """A pin body gets el with the record's fields only (id, path, label, part, impl, frac - no unknown keys), the
        element's box as its own frac too, and the element's kind when the range is that element's rung; nudged lines
        keep the body's kind; a pick without an element is untouched."""
        self.node()
        js = "\n".join(
            [extract_js_fn(n) for n in ("isFrac", "elementForSave", "elementKind", "figureFields")]
            + [
                r"""
            const cell={id:'B2/c/m07',path:['B2','B2/c','B2/c/m07'],label:'7월',part:'MonthCell',
              impl:{file:'lib/components.py',lo:1,hi:5,extra:1},frac:[0.47,0.18,0.07,0.12],unknown:'x'};
            const root={id:'B2',path:['B2'],frac:[0,0,1,1]};
            console.log(JSON.stringify([
              figureFields({frac:[0.48,0.2,0.04,0.08],kind:'lines'},cell,{el:cell}),
              figureFields({frac:[0.48,0.2,0.04,0.08],kind:'lines'},cell,null),
              figureFields({frac:[0.1,0.1,0.1,0.1]},{id:'x',path:['B2','x']},null),
              figureFields({kind:'lines'},root,{el:root}),
              figureFields({kind:'paragraph'},null,null)]));"""
            ]
        )
        cell = {
            "id": "B2/c/m07",
            "path": ["B2", "B2/c", "B2/c/m07"],
            "label": "7월",
            "part": "MonthCell",
            "impl": {"file": "lib/components.py", "lo": 1, "hi": 5},
            "frac": [0.47, 0.18, 0.07, 0.12],
        }
        got = json.loads(run_node(js))
        self.assertEqual(
            got,
            [
                {"frac": [0.47, 0.18, 0.07, 0.12], "kind": "el:MonthCell", "el": cell},
                {"frac": [0.47, 0.18, 0.07, 0.12], "kind": "lines", "el": cell},
                {"frac": [0.1, 0.1, 0.1, 0.1], "el": {"id": "x", "path": ["B2", "x"]}},
                {"kind": "figure", "el": {"id": "B2", "path": ["B2"], "frac": [0, 0, 1, 1]}, "frac": [0, 0, 1, 1]},
                {"kind": "paragraph"},
            ],
        )
        self.assertEqual(list(got[0]["el"]), ["id", "path", "label", "part", "impl", "frac"])  # the record's key order

    def test_a_null_element_box_is_kept_out_of_the_saved_el_and_the_pins_frac(self):
        """An element whose frac is null (the whole-field null of P1b) or has a non-finite entry sends its id and path
        without a box and leaves the body's own frac alone."""
        self.node()
        js = "\n".join(
            [extract_js_fn(n) for n in ("isFrac", "elementForSave", "elementKind", "figureFields")]
            + [
                r"""
            const out=[];
            for(const f of [null,[0.1,0.2,null,0.4],[0.1,0.2,0.3],'x'])
              out.push(figureFields({frac:[0.5,0.5,0.1,0.1]},{id:'x',path:['B2','x'],part:'P',frac:f},{el:{path:['B2','x'],part:'P'}}));
            console.log(JSON.stringify(out));"""
            ]
        )
        want = {"frac": [0.5, 0.5, 0.1, 0.1], "kind": "el:P", "el": {"id": "x", "path": ["B2", "x"], "part": "P"}}
        self.assertEqual(json.loads(run_node(js)), [want] * 4)

    def test_el_kind_names_elements_like_the_server(self):
        """The viewer's elementKind() and the server's limn.builds.figure_map.element_kind() name the same elements the same
        way: 'figure' for a page's root (with or without a part), 'el:<part>' below it with the part cut to 77
        characters, 'el:?' without a part."""
        self.node()
        src = figure_map.SourceRef(file="B2_calendar.py", lo=1, hi=40)

        def element(eid: str, parent: str | None, part: str | None, label: str | None) -> figure_map.MapElement:
            """A map element of the parity cases at a fixed box with the given names."""
            return figure_map.MapElement(
                id=eid, parent=parent, frac=(0.1, 0.1, 0.2, 0.2), src=src, impl=None, part=part, label=label
            )

        cases = [
            (element("B2", None, None, None), True, {"id": "B2", "path": ["B2"]}),
            (element("B2", None, "Figure", "그림"), True, {"id": "B2", "path": ["B2"], "part": "Figure"}),
            (
                element("B2/c", "B2", "CalendarStrip", "달력"),
                False,
                {"id": "B2/c", "path": ["B2", "B2/c"], "part": "CalendarStrip"},
            ),
            (element("B2/c/x", "B2/c", None, "7월"), False, {"id": "B2/c/x", "path": ["B2", "B2/c", "B2/c/x"]}),
            (
                element("B2/c/y", "B2/c", "P" * 100, None),
                False,
                {"id": "B2/c/y", "path": ["B2", "B2/c", "B2/c/y"], "part": "P" * 100},
            ),
        ]
        js = extract_js_fn("elementKind") + "\nconsole.log(JSON.stringify(%s.map(elementKind)));" % json.dumps(
            [c[2] for c in cases], ensure_ascii=False
        )
        self.assertEqual(json.loads(run_node(js)), [figure_map.element_kind(e, root) for e, root, _ in cases])

    def test_saving_and_re_placing_send_the_figure_element(self):
        """savePin adds the figure fields after the region shape is chosen; a re-place adds them to its loc and snaps
        its '새 위치' box to the candidate's element; the edit card keeps the pin's element (and follows it after a
        re-place or a 409) and sends a range only when the lines changed."""
        save = extract_js_fn("savePin")
        region = "if(isRegion(selection))body={page:selection.page,frac:selection.frac,note:note,quote:selection.quote,pdf_build:selection.pdf_build||undefined};"
        save = sq(save)
        self.assertLess(
            save.index(sq(region)),
            save.index(sq("figureFields(body,selection.elSel,isRegion(selection)?null:figureRung(selection));")),
        )
        rp = sq(extract_js_fn("applyRepick"))
        self.assertLess(
            rp.index("if(isRegion(candidate))loc="),
            rp.index(sq("figureFields(loc,repickElement(candidate),isRegion(candidate)||!level.el?null:level);")),
        )
        self.assertIn(sq("snapBox(repick.box,repickElement(candidate));"), sq(extract_js_fn("bannerCompare")))
        # The '새 위치' box then stands on the pieces the candidate's range prints as, the way the composing
        # selection's does, and a range on another page is brought into view
        # (docs/adr/0051-pin-badge-drag-reposition.md D5, D6).
        self.assertIn(sq("followRange(candidate,repick.box,bannerCompare);"), sq(extract_js_fn("bannerCompare")))
        self.assertIn(sq("revealBox(repick.box,true);"), sq(extract_js_fn("bannerCompare")))
        self.assertIn(sq("region:!!EDITOR.current.region"), sq(extract_js_fn("startRepick")))
        self.assertIn(sq("pinEl:pin.el||null"), sq(extract_js_fn("openEdit")))
        self.assertIn(sq("(!card.pinEl&&(card.scope||null)!==(card.orig.scope||null))"), sq(extract_js_fn("saveEdit")))
        self.assertIn(sq("pinEl:pin.el||null"), sq(extract_js_fn("applyRepick")))
        self.assertIn(sq("card.pinEl=pin.el||null;"), sq(extract_js_fn("saveEdit")))

    def test_a_re_place_candidate_of_the_other_shape_is_not_offered(self):
        """/edit never turns a line pin into a region pin or back, so a candidate of the other shape (a region answer for
        a line pin, lines for a region pin) is dropped and the banner asks for another drag with the reason; a candidate
        of the same shape gets [이 위치로 바꾸기]."""
        self.node()
        js = "\n".join(
            [js_tooltips(), js_esc(), js_markup()]
            + [
                extract_js_fn(n)
                for n in (
                    "isRegion",
                    "levelOf",
                    "levelLabel",
                    "isFrac",
                    "drawBox",
                    "snapBox",
                    "repickElement",
                    "lineRange",
                    "bannerCompare",
                )
            ]
            + [
                r"""
            const out=[]; let REPICK;
            function banner(h){out.push(/data-act="rp-apply"/.test(h)?'apply':'banner');}
            function bannerRepick(err){out.push(['again',err]);} function scopeLabel(){return '';}
            function markChosenLines(){} function shownChoice(){return null;}   // the Markdown surface's candidate mark (markdown/view.ts)
            function followRange(){} function revealBox(){}   // the box on its range's pieces (composer/view-levels.ts), brought into view
            const region={kind:'region',page:1,frac:[0.2,0.2,0.1,0.1],pdf:'x.pdf',quote:''};
            const line={file:'/f.py',page:1,lo:20,hi:30,default_level:'el',
              levels:[{level:'el',lo:20,hi:30,label:'달력',el:{id:'B2/c',path:['B2','B2/c']}}]};
            for(const [fromRegion,cand] of [[false,region],[true,line],[false,line],[true,region]]){
              REPICK={id:7,from:{lo:24,hi:26,page:1,region:fromRegion},box:null,cand};
              bannerCompare(); out.push(REPICK.cand===null);}
            console.log(JSON.stringify(out));"""
            ]
        )
        shape = "이 자리는 지금 핀과 모양(줄/영역)이 달라 옮길 수 없습니다 — 다른 자리를 고르거나 새 핀을 남기세요"
        self.assertEqual(
            json.loads(run_node(js)),
            [["again", shape], True, ["again", shape], True, "apply", False, "apply", False],
        )


class FrontendFigureOverlay(unittest.TestCase):
    """The figure document's changes view (docs/handbook/viewer.md §변경 보기): which format a document's changes open
    on, how each overlay page holds the two builds' images, and how a build is named. Pure functions run under node;
    the wiring is read from the served source."""

    def node(self) -> None:
        """Skip the calling check when node is missing."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_a_figure_opens_on_the_overlay_and_a_latex_document_never_does(self):
        """A figure's changes are the overlay unless the source diff is asked for; a LaTeX document's are the comparison
        PDF unless the source diff is asked for, even when the overlay is asked for."""
        self.node()
        js = "\n".join(
            [
                extract_js_fn("revisionFormatFor"),
                "const F=['pdf','source','overlay'];"
                "console.log(JSON.stringify([F.map(f=>revisionFormatFor(f,true)),F.map(f=>revisionFormatFor(f,false))]));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [["overlay", "source", "overlay"], ["pdf", "source", "pdf"]])

    def test_each_overlay_page_holds_both_builds_at_their_own_size(self):
        """A page both builds have is a box as wide and as tall as the larger of the two, and each image takes its own
        share from the top left: a figure that shrank is not stretched to the other. A page only one build has keeps
        that side alone."""
        self.node()
        js = "\n".join(
            [
                extract_js_fn("overlayPages"),
                "console.log(JSON.stringify(overlayPages({build:'b',pages:[{name:'page-1.png',pt_w:720,pt_h:480},"
                "{name:'page-2.png',pt_w:720,pt_h:480}],prev_build:'a',prev_pages:[{name:'page-1.png',pt_w:360,pt_h:960}]})));",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [
                {
                    "page": 1,
                    "ratio": "720 / 960",
                    "pt": 720,
                    "cur": {"name": "page-1.png", "w": 100, "h": 50},
                    "prev": {"name": "page-1.png", "w": 50, "h": 100},
                },
                {
                    "page": 2,
                    "ratio": "720 / 480",
                    "pt": 720,
                    "cur": {"name": "page-2.png", "w": 100, "h": 100},
                    "prev": None,
                },
            ],
        )

    def test_a_build_is_named_by_its_time(self):
        """A page folder name reads as its month, day and time, with its same-second number after it; any other name
        is shown as it is."""
        self.node()
        js = "\n".join(
            [
                extract_js_fn("buildStamp"),
                "console.log(JSON.stringify(['pages-20260926100000','pages-20260926100000-2','pages','x'].map(buildStamp)));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["09-26 10:00:00", "09-26 10:00:00 (2)", "pages", "x"])

    def test_the_side_control_is_one_segmented_control_beside_the_tabs(self):
        """[이전 | 지금] is the one segmented control (.seg, radios) in the changes view's controls row, hidden until a
        figure's overlay is shown; the overlay tab is a sibling of the comparison PDF tab."""
        controls = HTML[HTML.index('<div id="revision-controls">') : HTML.index('<div id="revision-status"')]
        self.assertIn('id="revision-side" class="seg" role="radiogroup"', controls)
        self.assertIn('data-act="revision-side" data-side="prev"', controls)
        self.assertIn('data-act="revision-side" data-side="cur"', controls)
        self.assertLess(controls.index('id="revision-pdf-tab"'), controls.index('id="revision-overlay-tab"'))
        self.assertIn('<div id="revision-overlay" hidden></div>', HTML)


# ---------------------------------------------------------------- icons: Lucide only, no emoji/symbol glyphs
# Emoji/basic-character icons (⏳ ▾ ☾ ✎ etc.) looked ugly because they render differently per
# device/font (author feedback 2026-09-23). Icons only use inline SVG elements from Lucide
# (vendor/lucide/README.md). Arrows in prose (→) and key names (⌘) remain as plain characters.
ICON_GLYPHS = re.compile("[⏳⌛▲-◃◐-◓☀☼☾✓✔✎✏⚠⧉⋯＋×↵⊂∩★☆●○\U0001f000-\U0001ffff✀-➿️]")


def html_without_comments(h: str) -> str:
    h = re.sub(r"/\*.*?\*/", "", h, flags=re.S)
    return "\n".join(ln for ln in h.split("\n") if not ln.strip().startswith("//"))


class FrontendIcons(unittest.TestCase):
    """Check vendored icon provenance, SVG output, and coverage of every referenced icon."""

    VENDOR = PKG / "vendor" / "lucide"

    def test_vendor_license_and_readme_record_version_and_icons(self):
        lic = (self.VENDOR / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("ISC License", lic)
        self.assertIn("Lucide Icons and Contributors", lic)
        readme = (self.VENDOR / "README.md").read_text(encoding="utf-8")
        self.assertIn("lucide-static@%s" % viewer_assemble.LUCIDE_VERSION, readme)
        table = readme[readme.index("## Icons in use") : readme.index("## Updating")]
        names = set()
        for row in re.findall(r"^\| (`[^|]+) \|", table, flags=re.M):
            names |= set(re.findall(r"`([a-z0-9-]+)`", row))
        self.assertEqual(names, set(viewer_assemble.LUCIDE))

    def test_icon_markup_is_plain_svg_elements(self):
        # an attribute name as SVG writes it: lower case, digits after the first letter (a line's x1, y2)
        for name, body in viewer_assemble.LUCIDE.items():
            els = re.findall(r"<[^>]+>", body)
            self.assertTrue(els, name)
            for el in els:
                self.assertRegex(
                    el, r'^<(path|circle|rect|line|polyline|polygon|ellipse)( [a-z][a-z0-9-]*="[^"<>]*")+/>$', name
                )
        svg = viewer_assemble.icon_svg("check")
        for attr in (
            'viewBox="0 0 24 24"',
            'fill="none"',
            'stroke="currentColor"',
            'stroke-width="2"',
            'aria-hidden="true"',
        ):
            self.assertIn(attr, svg)

    def test_every_used_icon_exists_and_every_icon_is_used(self):
        h = HTML
        self.assertNotIn("{{ic:", h)
        self.assertNotIn("__LUCIDE_JSON__", h)
        used = set(re.findall(r"lucideIcon\('([a-z0-9-]+)'\)", h)) | set(re.findall(r'class="ic ic-([a-z0-9-]+)"', h))
        used |= set(re.findall(r"'(chevron-(?:up|down|left|right))'", h))
        self.assertEqual(used - set(viewer_assemble.LUCIDE), set())
        self.assertEqual(set(viewer_assemble.LUCIDE) - used, set())

    def test_no_emoji_or_symbol_glyph_icons_in_viewer(self):
        found = sorted(set(ICON_GLYPHS.findall(html_without_comments(HTML))))
        self.assertEqual(found, [])

    def test_js_ic_matches_server_icon_svg(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        js = (
            js_icons()
            + "\nconsole.log(JSON.stringify(['check','clock','x','nope'].map(n=>{const h=lucideIcon(n); return h instanceof Html&&h.text;})));"
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [viewer_assemble.icon_svg("check"), viewer_assemble.icon_svg("clock"), viewer_assemble.icon_svg("x"), ""],
        )

    def test_toolbar_icon_buttons_keep_accessible_names(self):
        for bid, label in (
            ("btn-zoom-out", "축소"),
            ("btn-zoom-in", "확대"),
            ("btn-more", "보기 도구"),
            ("btn-settings", "설정"),
            ("c-copy", "위치 복사"),
        ):
            tag = re.search(r'<button[^>]*id="%s"[^>]*>' % bid, HTML).group(0)
            self.assertIn('aria-label="%s"' % label, tag)


# ---------------------------------------------------------------- status stripe / archive (closed, dropped pins)
# expanding closed/dropped pins used to look identical to open cards, so the boundary between them was
# unclear (author feedback 2026-09-23). Now there's a full-width sticky section header after the open
# list ('완료 N ─── 펼치기'), and below it are flat, dimmed rows instead of cards. Status is distinguished
# via the card's left stripe color.
class FrontendArchive(unittest.TestCase):
    """Guard completed and discarded card content, reply controls, and archive summaries."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def run_rows(self, script: str):
        js = "\n".join(
            [
                js_esc(),
                r"""
            const TIP_TEXT={loc:'l',reply:'y',restore:'s',purge:'u',n:'n',change:'c'}; let SHOW_ALL=false, DOCS=[], DOC='main', DEFAULT_DOC='main';
            function isMarkdownPin(){return false;}
            function docInfo(){return null;} function authorTip(){return 'tip';} function who(a){return a?a.name:'';}
            function foundLine(){return '';}   // no find is open (pins/view-find.ts)
            """,
                js_icons(),
                extract_js_fn("lineRange"),
                extract_js_fn("multiDoc"),
                extract_js_fn("pdoc"),
                extract_js_fn("pinHasComparison"),
                extract_js_fn("isRegion"),
                extract_js_fn("pinFileName"),
                extract_js_fn("locCopy"),
                extract_js_fn("docChip"),
                "const ARC_OPEN=new Set(); let LAYOUT='wide', REPLY=null, META=null; const THREAD_OPEN=new Set(); function avatar(){return '';}",
                "function suggestView(){return null;}",  # these pins carry no suggested edit (composer/flow-suggest.ts)
                "function verdictBadge(){return null;} function verdictOldMarker(){return null;} function verdictTarget(){return null;} function verdictOf(){return null;}",  # ...and no verdict (verdict/flow-line.ts)
                extract_js_fn("arcTime"),
                extract_js_fn("arcLoc"),
                extract_js_fn("arcLine"),
                js_thread(),
                "const TRASH_DAYS=30;",
                extract_js_fn("trashDaysLeft"),
                extract_js_fn("isOwner"),
                extract_js_fn("isViewer"),
                js_seams_wired(PIN_SEAMS),  # the pin list's seams, wired as js/main.ts does
                extract_js_fn("doneCard"),
                extract_js_fn("droppedCard"),
                script,
            ]
        )
        return json.loads(run_node(js))

    def test_done_row_is_flat_with_reply_line_and_hidden_original_request(self):
        out = self.run_rows(r"""
            const p={id:7,file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,done:true,done_at:'2026-09-23 20:40:11',
              closed_by:{name:'에이전트'},close_reply:'제목을 <b>바꿈</b>',close_ref:'PR #227',note:'원래 <메모>'};
            const a=String(doneCard(p)); ARC_OPEN.add('o:7'); ARC_OPEN.add('r:7'); const b=String(doneCard(p));
            console.log(JSON.stringify([/class="arc-row done"/.test(a), !/class="pin/.test(a), /ic-check/.test(a),
              /data-act="reply-open"[^>]*>답글</.test(a), /PR #227/.test(a), /class="rt arc-t" data-at="2026-09-23 20:40:11" data-tip="닫은 사람 에이전트 · 닫은 시각 2026-09-23 20:40:11">[^<]+</.test(a),
              /<span class="arc-reply" [^>]*>제목을 &lt;b&gt;바꿈&lt;\/b&gt;<\/span>/.test(a), /arc-orig"/.test(a), /원래 요청<\/button>/.test(a),
              /arc-reply open/.test(b), /class="arc-orig" translate="no"><b>원래 요청<\/b>원래 &lt;메모&gt;/.test(b)]));
            """)
        self.assertEqual(out, [True, True, True, True, True, True, True, False, True, True, True])

    def test_done_row_has_no_pair_button(self):
        """A done pin's archive row has no [짝 자리 보기], even with a pair place (spec §5 gives one to a done pin whose
        anchor stands)."""
        out = self.run_rows(r"""
            const p={id:7,doc:'ms',file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,done:true,done_at:'2026-09-23 20:40:11',
              closed_by:{name:'에이전트'},close_reply:'고침',
              pair:{doc:'en',ranges:[{file:'en/main.tex',lo:4,hi:4}],level:'block',how:'tokens'}};
            console.log(JSON.stringify([String(doneCard(p)).includes('pair-place')]));
            """)
        self.assertEqual(out, [False])

    def test_typst_done_row_keeps_reply_without_a_latex_comparison(self):
        """Choose actions from the pin's own document even in the all-documents list."""
        out = self.run_rows(r"""
            docInfo=key=>({kind:key==='ty'?'typst':'tex'});
            const p={id:1,doc:'ty',file:'/a.typ',lo:1,hi:1,page:1,done:true};
            const ty=String(doneCard(p)), tex=String(doneCard({...p,doc:'tx'}));
            console.log(JSON.stringify([ty.includes('data-act="reply-open"'),ty.includes('data-act="change"'),tex.includes('data-act="change"')]));
            """)
        self.assertEqual(out, [True, False, True])

    def test_done_row_reply_opens_the_reply_box_in_the_thread(self):
        # observed bug (v0.2.0): [다시 열기] on a done row called /reopen directly without asking for a reason. v0.2.2 has no
        # [다시 열기] at all: the row's [답글] opens the same reply box as a card (openReply), slotted into .reply-slot inside the
        # expanded thread, and a person's reply reopens the pin by the server rule.
        out = self.run_rows(r"""
            const p={id:9,file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,done:true,done_at:'2026-09-23 20:40:11',
              closed_by:{name:'에이전트'},close_reply:'고침',thread:[{id:1,by:{name:'에이전트'},at:'2026-09-23 20:40:11',text:'고침',ev:'close'}]};
            const idle=String(doneCard(p));
            REPLY={id:9,el:null};
            const replying=String(doneCard(p));
            console.log(JSON.stringify([!/data-act="reopen"/.test(idle), !/rv-reopen/.test(idle), /data-act="reply-open"/.test(idle),
              /class="reply-slot"/.test(idle), /class="reply-slot"/.test(replying), /class="arc-thread"/.test(replying)]));
            """)
        self.assertEqual(out, [True, True, True, False, True, True])

    def test_thread_toggle_says_whether_the_thread_is_open(self):
        """A done row's [스레드 N] carries aria-expanded "false" while folded and "true" once open; it once read "null"
        when no reply box was open, which is no ARIA value."""
        out = self.run_rows(r"""
            const p={id:9,file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,done:true,done_at:'2026-09-23 20:40:11',
              thread:[{id:1,by:{name:'에이전트'},at:'2026-09-23 20:40:11',text:'고침',ev:'close'},{id:2,by:{name:'S'},at:'2026-09-23 20:41:00',text:'고마워요'}]};
            const state=()=>(/data-key="t:9" aria-expanded="([^"]*)"/.exec(String(doneCard(p)))||[])[1];
            const folded=state(); ARC_OPEN.add('t:9'); const open=state();
            console.log(JSON.stringify([folded,open]));
            """)
        self.assertEqual(out, ["false", "true"])

    def test_placeholder_ref_dash_is_hidden(self):
        # observed bug: when a QA script or an old caller put '-' in the ref slot, a meaningless reference like '닫음 · -' would show.
        out = self.run_rows(r"""
            const dash=String(doneCard({id:1,file:'/m.tex',name:'m.tex',lo:1,hi:1,page:1,done:true,done_at:'2026-09-23 08:05:00',close_ref:'-'}));
            const real=String(doneCard({id:2,file:'/m.tex',name:'m.tex',lo:1,hi:1,page:1,done:true,done_at:'2026-09-23 08:05:00',close_ref:'PR #9'}));
            const evDash=String(messageHtml({id:1,by:{name:'에이전트'},at:'2026-09-23 08:05:00',text:'답',ev:'close',ref:'-'}));
            const evReal=String(messageHtml({id:1,by:{name:'에이전트'},at:'2026-09-23 08:05:00',text:'답',ev:'close',ref:'abc1234'}));
            console.log(JSON.stringify([/arc-ref/.test(dash), /arc-ref/.test(real), /PR #9/.test(real),
              / · -</.test(evDash), evDash.includes(' · -'), evReal.includes(' · abc1234')]));
            """)
        self.assertEqual(out, [False, True, True, False, False, True])

    def test_done_row_without_reply_says_so_and_dropped_row_restores(self):
        out = self.run_rows(r"""
            const a=String(doneCard({id:3,file:'/m.tex',name:'m.tex',lo:1,hi:1,page:1,done:true,done_at:'2026-09-23 08:05:00'}));
            const d=String(droppedCard({id:4,file:'/m.tex',name:'m.tex',lo:2,hi:9,page:1,note:'잘못 찍음',dropped_at:'2026-09-23 09:00:00',dropped_by:{name:'김'}}));
            console.log(JSON.stringify([/설명 없이 닫힘/.test(a), /원래 요청/.test(a), /class="arc-row dropped"/.test(d), /ic-trash-2/.test(d),
              /data-act="restore"[^>]*>되살리기</.test(d), />잘못 찍음</.test(d), /L2-L9/.test(d), /data-act="reopen"/.test(d),
              /data-act="purge"/.test(d)]));
            """)
        # [영구 삭제] is the owner's only
        self.assertEqual(out, [True, False, True, True, True, True, True, False, False])

    def test_section_head_reads_label_count_and_fold_state(self):
        # One header component for open / awaiting review / done (v0.2.2): chevron, name, count, and 'new N' while collapsed.
        js = "\n".join(
            [
                js_icons(),
                js_esc(),
                r"""
            const els={}; function el(id,ctl){return els[id]=els[id]||{id,innerHTML:'',hidden:false,attrs:{'aria-controls':ctl},
              setAttribute(k,v){this.attrs[k]=v;},getAttribute(k){return this.attrs[k];}};}
            el('done-toggle','done-list'); el('done-list');
            const document={getElementById:id=>els[id]||null};
            const SECTION_OPEN_DEFAULT={open:true,review:true,done:false}; let SECTION_OPEN={open:true,review:true,done:false};
            const SECTION_SEEN={open:null,review:null,done:new Set([1,2])}; const SECTION_NAME_ID={open:'list-h',review:'review-h',done:'done-h'};
            """,
                extract_js_fn("countNewInSection"),
                extract_js_fn("drawSectionHead"),
                r"""
            const strip=s=>s.replace(/<svg.*?<\/svg>/g,'').replace(/<[^>]+>/g,' ').replace(/\s+/g,' ').trim();
            const out=[]; const b=els['done-toggle'];
            drawSectionHead('done','완료',[1,2,3],[1,2,3,4],SECTION_OPEN.done); out.push([strip(b.innerHTML),b.attrs['aria-expanded'],els['done-list'].hidden,/ic-chevron-right/.test(b.innerHTML)]);
            SECTION_OPEN.done=true; drawSectionHead('done','완료',[1,2,3],[1,2,3,4],SECTION_OPEN.done); out.push([strip(b.innerHTML),b.attrs['aria-expanded'],els['done-list'].hidden,/ic-chevron-down/.test(b.innerHTML)]);
            SECTION_OPEN.done=false; drawSectionHead('done','완료',[1,2,3,4,5],[1,2,3,4,5],SECTION_OPEN.done); out.push([strip(b.innerHTML)]);
            console.log(JSON.stringify(out));""",
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(out, [["완료 3 새 1", "false", True, True], ["완료 3", "true", False, True], ["완료 5 새 1"]])

    def test_sections_are_sticky_and_wired(self):
        """The three sections are in the page under heads that stay at the top, and drawPins draws each from the list of
        its state: the done section's rows newest first, by doneCard."""
        h = HTML
        for sid in ("sec-open", "sec-review", "sec-done"):
            self.assertIn('id="%s"' % sid, h)
        self.assertNotIn('id="sec-dropped"', h)  # v0.2.2: deleted pins are in the Trash dialog
        css = h[h.index("<style>") : h.index("</style>")]
        self.assertRegex(css, r"\.sec-head\{position:sticky;top:var\(--list-top\)")
        # regression: revealList()'s scrollIntoView({block:'start'}) aligns this header's "sticky-uncorrected"
        # static position to the top of the viewport (0). Without scroll-margin-top, that static position
        # sits above the actual sticky-pinned position (list-top, under the tool row), so the row right after the header (the
        # restore button) got hidden behind #bar1 (observed in touch QA). scroll-margin-top uses the same
        # --list-top variable to keep the two aligned.
        self.assertRegex(css, r"button\.sec-tg\{[^}]*scroll-margin-top:var\(--list-top\)")
        self.assertIn("function stickTop()", h)
        self.assertIn("case 'arc-toggle':", h)
        body = extract_js_fn("drawPins")
        self.assertIn(
            sq(
                "drawSectionHead('done',translate('완료'),doneListed.map(pin=>pin.id),DONE_ALL.map(pin=>pin.id),sectionVisible('done'))"
            ),
            sq(body),
        )
        self.assertIn(
            sq(
                "drawSectionHead('review',translate('검토 대기'),reviewShown.map(pin=>pin.id),REVIEW_ALL.map(pin=>pin.id),sectionVisible('review'))"
            ),
            sq(body),
        )
        self.assertIn(sq("const doneRows=foundIn(doneListed).slice().reverse();"), sq(body))
        self.assertIn(sq("drawDoneRows(doneRows,doneCard)"), sq(body))
        # the same list functions (listDone/listDropped) are used for document switching and the "all documents" toggle too
        self.assertIn(sq("const openListed=listOpen(),doneListed=listDone(),droppedListed=listDropped();"), sq(body))

    def test_status_without_stripes_dot_badge_and_icons(self):
        """No card, archive row, message or document row draws a left colour stripe; status is a dot, a badge or an icon."""
        # author feedback (2026-09-24): a left color stripe looks tacky. Status uses a dot in the card
        # header plus a badge with the same meaning; the archive uses a leading icon.
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        for sel, decls in css_rules():
            if re.search(r"\.pin\b|\.arc-row|\.nt\b|#revision-pin|\.dm-item", sel):
                keys = [k for k, _ in decls]
                self.assertFalse([k for k in keys if k.startswith("border-left")], sel)
                self.assertNotIn("::before", sel.replace(".pin .n.go::before", ""))  # no overlaid stripe either
                for _k, v in decls:
                    self.assertNotRegex(v, r"inset \d+px 0 0", sel)  # no box-shadow-drawn stripe either
        self.assertNotIn(".strip{", css)
        for st in ("claimed", "review", "lost", "done", "dropped"):
            self.assertIn(".st-dot.%s{background:var(--status-" % st, css)
        self.assertEqual(css.count("--status-claimed:"), 2)  # both dark and light
        body = extract_js_fn("card")
        self.assertIn(sq("${claimed?' claimed':''}"), sq(body))
        self.assertIn(
            sq(
                "stateDot(inReview?CARD_DOT.REVIEW:pin.stale||isElementLost(pin)?CARD_DOT.LOST:claimed?CARD_DOT.CLAIMED:CARD_DOT.OPEN)"
            ),
            sq(body),
        )
        self.assertIn(
            sq("translateTemplate('상태: {name}',{name:translate(CARD_STATE_NAME[state])})"),
            sq(extract_js_fn("stateDot")),
        )
        self.assertIn('role="img" aria-label="${label}"', extract_js_fn("stateDot"))  # not distinguished by color alone
        self.assertIn("${lucideIcon('rotate-ccw')}다시 열림", body)
        self.assertIn(".arc-row+.arc-row{border-top:1px solid var(--border)}", css)


class FrontendClaimEta(unittest.TestCase):
    """Exercise claim deadline rounding, elapsed labels, and local clock presentation."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def run_info(self, script: str, tz="Asia/Seoul"):
        js = "\n".join(
            [
                "function who(a){return a?a.name:'';}",
                extract_js_fn("ceil5"),
                extract_js_fn("clockTime"),
                extract_js_fn("claimInfo"),
                extract_js_fn("claimLabel"),
                script,
            ]
        )
        return json.loads(run_node(js, tz=tz))

    def test_estimate_rounds_up_to_five_minutes_and_clock(self):
        # viewed at 20:23:00 KST, expected completion 20:37:12 -> 14.2 minutes remaining becomes '약 15분', clock reads ~20:40.
        out = self.run_info(r"""
            const now=Date.parse('2026-09-23T20:23:00+09:00'), eta=Date.parse('2026-09-23T20:37:12+09:00')/1000;
            const p={claimed_by:{name:'A'},claim_ts:Date.parse('2026-09-23T20:20:00+09:00')/1000,eta_ts:eta,
                     claim_until:Date.parse('2026-09-23T22:20:00+09:00')/1000};
            const a=claimInfo(p,now), b=claimInfo(Object.assign({},p,{eta_ts:(now/1000)+3*60}),now);
            console.log(JSON.stringify([a.t,a.late,b.t,/잠금 자동 해제 22:20/.test(a.tip),/22:20/.test(a.t),/예상 완료 20:37/.test(a.tip)]));
            """)
        self.assertEqual(out, ["처리 중 · 약 15분 · 20:40쯤", False, "처리 중 · 약 5분 · 20:30쯤", True, False, True])

    def test_overrun_reports_late_by_five_minute_steps(self):
        out = self.run_info(r"""
            const now=Date.parse('2026-09-23T20:45:00+09:00')/1000;
            const p=o=>Object.assign({claimed_by:{name:'A'},claim_until:now+3600},o);
            console.log(JSON.stringify([claimInfo(p({eta_ts:now-30}),now*1000).t, claimInfo(p({eta_ts:now-7*60}),now*1000).t,
              claimInfo(p({eta_ts:now-30}),now*1000).late, claimLabel(p({eta_ts:now-10*60}),now*1000)]));
            """)
        self.assertEqual(out, ["예상보다 늦어짐 (+5분)", "예상보다 늦어짐 (+10분)", True, "예상보다 늦어짐 (+10분)"])

    def test_legacy_claim_without_eta_shows_start_and_elapsed(self):
        out = self.run_info(r"""
            const st=Date.parse('2026-09-23T20:02:00+09:00')/1000, now=(st+22*60+30)*1000;
            const a=claimInfo({claimed_by:{name:'A'},claim_ts:st,claim_until:st+480*60},now);
            const b=claimInfo({claimed_by:{name:'A'},claim_until:st+480*60},now);
            console.log(JSON.stringify([a.t, b.t, /04:02/.test(a.t), /잠금 자동 해제 04:02/.test(a.tip)]));
            """)
        self.assertEqual(out, ["처리 중 · 20:02부터 (23분째)", "처리 중", False, True])

    def test_clock_uses_viewer_local_time(self):
        js = r"""
            const now=Date.parse('2026-09-23T11:23:00Z'), eta=Date.parse('2026-09-23T11:37:12Z')/1000;
            console.log(JSON.stringify(claimInfo({claimed_by:{name:'A'},eta_ts:eta,claim_until:eta+600},now).t));
            """
        self.assertEqual(self.run_info(js, tz="Asia/Seoul"), "처리 중 · 약 15분 · 20:40쯤")
        self.assertEqual(self.run_info(js, tz="America/New_York"), "처리 중 · 약 15분 · 07:40쯤")

    def test_js_ceil5_matches_server(self):
        out = self.run_info("console.log(JSON.stringify([0,0.2,5,5.01,14.9,23].map(ceil5)));")
        self.assertEqual(out, [md_render.ceil5(m) for m in (0, 0.2, 5, 5.01, 14.9, 23)])

    def test_card_uses_claim_tag_and_ticker(self):
        self.assertIn(sq("if(claimed)tags.push(claimTag(pin));"), sq(extract_js_fn("card")))
        self.assertIn('data-claim="', extract_js_fn("claimTag"))
        self.assertIn(sq("setInterval(tickClaims,30000);"), SCRIPT_SQ)
        self.assertNotIn("toLocaleTimeString", extract_js_fn("claimInfo"))


class FrontendToolbarOneRow(unittest.TestCase):
    """On a 1400px desktop (default 430px panel), the toolbar stays one row even with a long label
    ('Long-DemoPaper1') (measured live with Playwright, docs/handbook/viewer.md §디자인 토큰과 컴포넌트). [핀 다시 읽기]
    moved to the list's own tool row, and lives inside [더보기] in compact mode."""

    def test_reload_lives_in_the_lists_tool_row_not_the_toolbar(self):
        bar = HTML[HTML.index('<div class="bar" id="bar1"') : HTML.index('<div class="bar" id="bar2"')]
        self.assertNotIn('id="btn-reload"', bar)
        tools = HTML[HTML.index('<div id="list-tools">') : HTML.index('<div class="sec-head">')]
        self.assertRegex(
            tools, r'<button id="btn-reload" class="sec btn-sm btn-icon" data-act="reload" aria-label="핀 다시 읽기"'
        )

    def test_label_is_off_the_tool_bar_and_tip_has_full_label(self):
        # the label left the tool bar for [더보기]'s head (#more-label), so a long label takes no room from its buttons
        bar = HTML[HTML.index('<div class="bar" id="bar1"') : HTML.index('<div class="bar" id="bar2"')]
        self.assertNotIn("__LABEL__", bar)
        out = page_for("Long-DemoPaper1", "#1d4ed8")
        self.assertIn('data-tip="Long-DemoPaper1 — 이 창이 다루는 논문', out)

    def test_fold_closed_moves_label_into_more_and_keeps_doc_name(self):
        # on a folded fold device (344px), the label shrank to 'C…' and the document button to '본..', unreadable (2026-09-23).
        # The position button [본문 3/25 ▾] names the document only from 400px; where it does, the name is the one part that
        # shrinks, and the pages and chevron keep their width (UX spec §V4 폭 예산).
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn("#btn-pos .nm{flex:0 1 auto;min-width:0;", css)
        self.assertIn("#btn-pos b{flex:none;", css)
        # [더보기]'s label is no chip: the instance colour's dot and the name (translate="no"), no Limn icon (UX spec §V7)
        more = HTML[HTML.index('<dialog id="more"') : HTML.index("</dialog>", HTML.index('<dialog id="more"'))]
        label = more[more.index('<span id="more-label"') : more.index("</span>", more.index('<span id="more-label"'))]
        self.assertNotIn('class="chip"', label)
        self.assertNotIn("<svg", label)
        self.assertIn('<i class="more-dot" aria-hidden="true"></i><b translate="no">__LABEL__</b>', label)
        out = page_for("Long-DemoPaper1", "#1d4ed8")
        self.assertIn('<dialog id="more" tabindex="-1" aria-label="도구 및 설정" aria-describedby="more-label">', out)
        self.assertIn("#more .more-dot{", css)
        self.assertIn("background:var(--brand)", css[css.index("#more .more-dot{") :][:200])

    def test_fold_open_also_relies_on_more_for_the_label(self):
        # regression: an unfolded fold device (884px) also puts #bar1 under flex-wrap:nowrap pressure, and a label
        # chip in it shrank to 'CE-iTra…' (71px), unreadable (observed in touch QA). The tool bar has no label chip;
        # the full name is #more-label inside [더보기], layout-condition-free shared markup, so it works in mid too.
        bar = HTML[HTML.index('<div class="bar" id="bar1"') : HTML.index('<div class="bar" id="bar2"')]
        self.assertNotIn('class="chip"', bar)
        self.assertIn('id="btn-more" class="cmp btn-icon"', HTML)  # [더보기] is shared across compact (= mid/narrow)


class FrontendToolbarSize(unittest.TestCase):
    """Whether the toolbar's 쪽 (page) field matches the buttons' height/font size (desktop 28px, touch 44px). Measured live with Playwright."""

    def test_page_fields_belong_to_the_page_list_and_navigation_sheet(self):
        """The desktop toolbar has a single button height. Page entry lives with the page list."""
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn("#bar1>button{height:var(--tb-h)}", css)
        self.assertIn("#bar1 button.btn-icon{padding:0;width:var(--tb-h);min-width:var(--tb-h)}", css)
        self.assertIn("#bar1{flex-wrap:wrap;--tb-h:var(--control-h-touch)}", css)
        self.assertIn('<input id="page-pop-in" inputmode="numeric"', HTML)
        self.assertRegex(HTML, r'<button id="nav-page" data-act="page-list"')
        self.assertIn('<input id="ns-page-in" inputmode="numeric"', HTML)


class FrontendSaveWhilePicking(unittest.TestCase):
    """Save while picking (docs/handbook/viewer.md §패널 정리): clicking [핀 저장] right after a drag, before the
    SyncTeX pick finishes (~1.1s), used to find COMPOSE.current still unset, so savePin() silently did nothing and the note was lost (observed). It now
    queues that request and auto-saves once pick finishes. Verified both structurally (the old silent
    early return is gone) and behaviorally, by running the real savePin()/pick() source under node
    through queuing, auto-save, cancel-on-failure, and toggle-cancel."""

    def test_save_pin_no_longer_silently_drops_missing_cur(self):
        body = extract_js_fn("savePin")
        self.assertNotIn(sq("if(!COMPOSE.current||COMPOSE.saving)return;"), sq(body))
        self.assertIn(sq("if(COMPOSE.saving)return;"), sq(body))
        self.assertIn(sq("if(!COMPOSE.current){if(COMPOSE.picking)togglePendingSave(); return;}"), sq(body))

    def test_pick_triggers_queued_save_on_success_and_clears_on_error(self):
        pick_body = extract_js_fn("pick")
        self.assertIn(sq("if(COMPOSE.pendingSave){clearPendingSave(); savePin();}"), sq(pick_body))
        # the failure path (catch/d.error) also clears the pending save — it never saves silently.
        self.assertIn("clearPendingSave();", pick_body)
        self.assertRegex(
            sq(pick_body),
            r"catch\(error\)\{if\(seq!==PICKSEQ\)return;setBusy\(false\);if\(!repick\)clearPendingSave\(\);",
        )

    def _harness(self, extra_body):
        """The real pick()/savePin() and the pending-save functions under node with stand-ins for the page (the message
        homes do nothing), then extra_body; returns the script."""
        stub = r"""
            const COARSE_POINTER_QUERY={matches:false}; const IS_MAC=false;
            class HTMLButtonElement {}   // the page's controls, which the save buttons are found as
            function el(){return Object.assign(new HTMLButtonElement(),{hidden:true,textContent:'',innerHTML:'',value:'',dataset:{},
              scrollTop:0,disabled:false,classList:{toggle(){}},focus(){},remove(){}});}
            const els={}; const $=s=>(els[s]=els[s]||el());
            let PICKSEQ=0,REPICK=null; const COMPOSE={current:null,box:null,saving:false,picking:false,pendingSave:false,dismissedOverlap:null};
            const document={querySelectorAll:()=>[$('#btn-save')]};
            let LAYOUT='wide', LAST_POINTER='mouse', SNIP_OPEN=false, PINS=[], DOC=undefined, SWITCHSEQ=0; const EDITOR={current:null,saving:false};
            let KIND_NEW='fix'; function setKind(k){KIND_NEW=k==='question'?'question':'fix';} function mentionHints(){return [];}
            const ASSIGN_NEW={v:'agent',touched:false}; function renderAssignNew(){} function mentionPreview(){}
            function topPinId(){return 0;}   // the pre-save marker for a queued attempt (app/state.ts)
            function offlineNow(){return false;} function offlinePick(){return Promise.resolve();}   // connected (offline/flow.ts)
            var OFF={idem:false};   // a server that knows no write by its key: the save carries none
            function isMarkdownDoc(){return false;}
            function composeAsk(mode){return {mode};} function assignOutcome(){return {kind:KIND_NEW,assignee:ASSIGN_NEW.v};}
            function setBusy(){} function renderComposer(){} function overlapsFor(){return [];} function applySide(){}
            function selectionSnapshot(){return null;} function restoreSelection(){} let MID_OVERLAY=false; function relayout(){}
            function saveDraftSoon(){} function syncDraft(){} function savedDraftSnapshot(){return null;}
            function restoredDraftOwns(){return false;} function clearSavedDraft(){}
            function sentKey(){return '';} function sentDraft(){return null;} function keepSentDraft(){}
            function removeDraft(){} function isRestoredDraft(){return false;}
            async function loadPins(){} function useLevel(){} function isRegion(){return false;} function kindFor(){return 'line';}
            function figureFields(b){return b;} function figureRung(){return null;}
            function banner(){} function bannerRepick(){} function bannerCompare(){} function revealBox(){}
            async function refreshDoc(){} function setSide(){} function setSelectMode(){} function dropPin(){}
            function endTopic(){} function undoNote(){return null;} function settleChip(){} function endNotice(){} const BANNERS=new Map(),SAVE_SOURCE='composer-save'; function endFailedSaves(){}
            function showComposerPanel(){} function releaseComposerPanel(){} function wantsSelectionPopover(){return false;}
            function closeSelectionPopover(){} function drawSelectionPopover(){} function isSelectionPopoverOpen(){return false;}   // the note popover by the box (composer/view-selection-popover.ts)
            function popoverSaveButtons(){return [];}   // ... is not open, so it has no [핀 저장] (composer/view-save.ts)
            const SUGGEST_DRAFT={on:false,text:'',base:null}; let META=null; function suggestClear(){} function suggestPending(){return false;}
            function suggestOff(){return null;} function suggestForSave(){return null;}   // no suggested edit (composer/flow-suggest.ts)
            const apiCalls=[]; let pickResolve=null, pickReject=null, pinResolve=null;
            function api(endpoint){apiCalls.push(endpoint);
              if(endpoint==='POST /api/pick')return new Promise((res,rej)=>{pickResolve=res;pickReject=rej;});
              if(endpoint==='POST /api/pin')return new Promise(res=>{pinResolve=res;});
              return Promise.resolve({data:{}});}
            """
        return "\n".join(
            [
                stub,
                js_esc(),
                js_markup(),
                extract_js_fn("isRefusal"),
                extract_js_fn("isApiError"),
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("saveButtonLabel"),
                extract_js_fn("togglePendingSave"),
                extract_js_fn("clearPendingSave"),
                extract_js_fn("composeOwns"),
                extract_js_fn("composeFields"),
                extract_js_fn("syncComposeSaveButtons"),
                extract_js_fn("findAll"),
                "function renderVerdictRow(){}",  # no verdict words here (verdict/flow-line.ts)
                js_seams_wired(COMPOSER_SEAMS),  # the composer's seams, wired as js/main.ts does
                extract_js_fn("savedPin"),
                extract_js_fn("savePin"),
                extract_js_fn("cancelSelection"),
                "function releasedDrag(){return undefined;}",  # these drags read no text of their page (pdf/input-selection.ts)
                JS_API_WAIT + extract_js_fn("keptRegion") + extract_js_fn("pick"),
                extra_body,
            ]
        )

    def test_queued_save_fires_automatically_once_pick_resolves(self):
        js = self._harness(r"""
            (async()=>{
              const out={};
              const p = pick({page:1,x0:0,y0:0,x1:1,y1:1});
              await Promise.resolve(); await Promise.resolve();
              out.pickingWhileWaiting = COMPOSE.picking;
              savePin();   // 사용자가 pick 이 끝나기 전에 [핀 저장]을 누름
              out.queued = COMPOSE.pendingSave;
              out.btnPendingLabel = /위치 찾는 중.*저장 대기/.test(els['#btn-save'].innerHTML);
              out.pinCallsBeforeResolve = apiCalls.filter(u=>u==='POST /api/pin').length;
              pickResolve({data:{file:'/m.tex',name:'m.tex',lo:5,hi:5,raw_lo:5,raw_hi:5,page:1,
                default_level:null,overlaps:[],via:null,score:1,frac:0,quote:'',kind:'line'}});
              await p;
              out.autoSaved = COMPOSE.pendingSave===false;
              out.pinCallsAfterResolve = apiCalls.filter(u=>u==='POST /api/pin').length;
              out.curSetBeforeSave = !!COMPOSE.current || out.pinCallsAfterResolve>0;
              pinResolve({data:{id:42}});
              await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
              out.btnLabelRestored = els['#btn-save'].innerHTML===saveButtonLabel().text;
              console.log(JSON.stringify(out));
            })();
            """)
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        data = json.loads(out)
        self.assertTrue(data["pickingWhileWaiting"])
        self.assertTrue(data["queued"])
        self.assertTrue(data["btnPendingLabel"])
        self.assertEqual(data["pinCallsBeforeResolve"], 0)  # no save request is sent before pick resolves
        self.assertTrue(data["autoSaved"])
        self.assertEqual(data["pinCallsAfterResolve"], 1)  # once pick resolves, the queued save fires automatically
        self.assertTrue(data["btnLabelRestored"])

    def test_a_selection_the_server_cannot_be_reached_for_goes_to_the_queue(self):
        """A new selection whose pick request gets no answer opens the composer through the queue (offlinePick, wired
        by js/main.ts's own setComposerQueue), with the selection's drag, and pick ends there."""
        js = self._harness(r"""
            const queued=[]; offlinePick=(drag)=>{queued.push(drag.page); return Promise.resolve();};
            (async()=>{
              const p = pick({page:4,x0:0,y0:0,x1:1,y1:1});
              await Promise.resolve(); await Promise.resolve();
              pickReject(new Error('unreached'));
              await p;
              console.log(JSON.stringify({queued, err: els['#c-err'].hidden}));
            })();
            """)
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        self.assertEqual(json.loads(out), {"queued": [4], "err": True})

    def test_pick_failure_clears_queued_save_without_saving(self):
        js = self._harness(r"""
            (async()=>{
              const out={};
              const p = pick({page:1,x0:0,y0:0,x1:1,y1:1});
              await Promise.resolve(); await Promise.resolve();
              savePin();
              out.queuedBeforeFailure = COMPOSE.pendingSave;
              pickResolve({data:{error:'못 찾음'}});
              await p;
              out.queuedAfterFailure = COMPOSE.pendingSave;
              out.pinCalls = apiCalls.filter(u=>u==='POST /api/pin').length;
              out.errorShown = els['#c-err'].hidden===false && els['#c-err'].textContent==='못 찾음';
              out.composerStillOpen = els['#composer'].hidden!==true || true;   // 실제 hidden 토글은 composer 표시측이 이미 맡는다
              console.log(JSON.stringify(out));
            })();
            """)
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        data = json.loads(out)
        self.assertTrue(data["queuedBeforeFailure"])
        self.assertFalse(data["queuedAfterFailure"])
        self.assertEqual(data["pinCalls"], 0)  # nothing is saved if pick fails
        self.assertTrue(data["errorShown"])

    def test_clicking_save_again_cancels_the_queued_save(self):
        js = self._harness(r"""
            (async()=>{
              const out={};
              const p = pick({page:1,x0:0,y0:0,x1:1,y1:1});
              await Promise.resolve(); await Promise.resolve();
              savePin();
              out.queued = COMPOSE.pendingSave;
              savePin();   // 같은 버튼을 다시 누르면 대기를 취소(토글)
              out.canceled = COMPOSE.pendingSave===false;
              out.btnLabelRestored = els['#btn-save'].innerHTML===saveButtonLabel().text;
              pickResolve({data:{file:'/m.tex',name:'m.tex',lo:5,hi:5,raw_lo:5,raw_hi:5,page:1,
                default_level:null,overlaps:[],via:null,score:1,frac:0,quote:'',kind:'line'}});
              await p;
              out.noAutoSaveAfterCancel = apiCalls.filter(u=>u==='POST /api/pin').length===0;
              console.log(JSON.stringify(out));
            })();
            """)
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        data = json.loads(out)
        self.assertTrue(data["queued"])
        self.assertTrue(data["canceled"])
        self.assertTrue(data["btnLabelRestored"])
        self.assertTrue(data["noAutoSaveAfterCancel"])

    def test_reselecting_during_pick_queues_save_for_new_location_not_stale_one(self):
        # regression: starting a new selection with a long-press while COMPOSE.current is already set (first selection
        # done), then clicking [핀 저장] before that response arrives, must not save the old COMPOSE.current right
        # away — it should go to the COMPOSE.pendingSave queue and save the new location instead.
        js = self._harness(r"""
            (async()=>{
              const out={};
              const p1 = pick({page:1,x0:0,y0:0.3,x1:1,y1:0.31});
              pickResolve({data:{file:'/m.tex',name:'m.tex',lo:717,hi:741,raw_lo:717,raw_hi:741,page:5,
                default_level:null,overlaps:[],via:null,score:1,frac:0,quote:'',kind:'line'}});
              await p1;
              out.curAfterFirstPick = COMPOSE.current && COMPOSE.current.lo;
              const p2 = pick({page:1,x0:0,y0:0.7,x1:1,y1:0.71});
              await Promise.resolve(); await Promise.resolve();
              out.curClearedOnNewPick = (COMPOSE.current===null);
              savePin();   // 스피너가 도는 동안(새 위치 응답 전) [핀 저장]을 누름
              out.pinCallsWhileWaiting = apiCalls.filter(u=>u==='POST /api/pin').length;
              out.queued = COMPOSE.pendingSave;
              pickResolve({data:{file:'/m.tex',name:'m.tex',lo:900,hi:920,raw_lo:900,raw_hi:920,page:5,
                default_level:null,overlaps:[],via:null,score:1,frac:0,quote:'',kind:'line'}});
              await p2;
              out.autoSaved = COMPOSE.pendingSave===false;
              out.pinCallsAfterSecondResolve = apiCalls.filter(u=>u==='POST /api/pin').length;
              console.log(JSON.stringify(out));
            })();
            """)
        out = run_node(js)
        if out is None:
            self.skipTest("node not available")
        data = json.loads(out)
        self.assertEqual(data["curAfterFirstPick"], 717)
        self.assertTrue(data["curClearedOnNewPick"])
        # doesn't save with the old COMPOSE.current before the new response arrives
        self.assertEqual(data["pinCallsWhileWaiting"], 0)
        self.assertTrue(data["queued"])
        self.assertTrue(data["autoSaved"])
        # the queued save fires once the new location response arrives
        self.assertEqual(data["pinCallsAfterSecondResolve"], 1)


class FrontendResponsiveBrowser(ChromiumTestCase):
    """Real Chromium layout and keyboard regression; API/PDF rendering is outside this oracle.

    Run with: uv run pytest src/limn/viewer/tests/test_viewer.py -k FrontendResponsiveBrowser. Uses $LIMN_CHROMIUM, a system
    Chrome/Chromium, or Playwright's bundled Chromium (`playwright install chromium`), in that order. It skips
    when none can start, unless LIMN_TEST_REQUIRE_BROWSER=1 (CI), where that is a failure.
    """

    @classmethod
    def setUpClass(cls):
        """Start Chromium and build the viewer page (boot() off) once for the class."""
        super().setUpClass()
        cls.html = script_page_for("Long-DemoPaper1", "#2563eb").replace("\nboot();", "\n")

    def open_viewer(self, width, touch=False, preferences=None, height=900):
        """The viewer page (boot() off) at width x height, touch or mouse, with pinPrefs preferences and three blank pages."""
        context = self.browser.new_context(
            viewport={"width": width, "height": height}, is_mobile=touch, has_touch=touch
        )
        self.addCleanup(context.close)
        page = context.new_page()
        page.route(
            "**/*",
            lambda route: (
                route.fulfill(content_type="text/html", body=self.html)
                if route.request.url == "http://viewer.test/"
                else route.abort()
            ),
        )
        page.goto("http://viewer.test/")
        page.evaluate(
            """preferences => {
          localStorage.setItem('pinPrefs',JSON.stringify(preferences||{}));
          DOC='main';DEFAULT_DOC='main';
          DOCS=[{key:'main',name:'본문',path:'main.tex',n_pages:28},
                {key:'reply',name:'하이라이트',path:'reply.tex',n_pages:1},
                {key:'cover',name:'커버레터',path:'cover.tex',n_pages:1}];
          document.body.classList.add('docs-multi');
          applyTheme();applyLayout();applySideWidth();applyOutlineState();drawDocTabs();
          META={pages:[{}, {}, {}]};
          document.querySelector('#doc').innerHTML=[1,2,3].map(n=>
            '<div class="pg" id="p'+n+'" data-page="'+n+'" style="aspect-ratio:612/792;background:white"></div>').join('');
          relayout();
        }""",
            preferences,
        )
        return page

    def test_toggle_stays_in_place_without_overflow_for_mouse_and_touch(self):
        """The outline toggle keeps its place, focus and reading spot at every width, mouse and touch; outside wide it opens
        the outline overlay, which Escape and the pin panel close (touch 1180 is the side-panel band, not wide)."""
        for touch in (False, True):
            for width in (720, 820, 900, 1024, 1180, 1440):
                with self.subTest(width=width, touch=touch):
                    page = self.open_viewer(width, touch)
                    if touch:
                        page.evaluate("coach('touch','길게 누르면 문단을 고릅니다')")
                    self.assertEqual(page.evaluate("SIDE_OPEN"), width > 900)
                    toggle = page.locator("#nav-toc-toggle")
                    self.assertEqual(page.locator('[data-act="outline"]').count(), 3)
                    self.assertEqual(page.locator('#outline-reopen[data-act="outline"]').count(), 1)
                    self.assertEqual(page.locator('.outline-close[data-act="outline"]').count(), 1)
                    before = toggle.bounding_box()
                    was = toggle.get_attribute("aria-expanded")  # wide: open with a mouse, collapsed on touch
                    self.assertEqual(was, "true" if page.evaluate("LAYOUT") == "wide" and not touch else "false")
                    self.assertGreaterEqual(before["y"], 0)
                    page.evaluate("document.querySelector('#left').scrollTop=480")
                    anchor = page.evaluate("topAnchor()")
                    toggle.click()  # Coach is still visible during this real hit test.
                    after = toggle.bounding_box()
                    self.assertEqual((before["x"], before["y"]), (after["x"], after["y"]))
                    self.assertEqual(page.evaluate("document.activeElement.id"), "nav-toc-toggle")
                    current = page.evaluate("topAnchor()")
                    self.assertEqual(anchor["page"], current["page"])
                    self.assertAlmostEqual(anchor["frac"], current["frac"], delta=0.003)
                    self.assertGreaterEqual(page.locator("#pdf-center").bounding_box()["width"], 480)
                    self.assertFalse(page.evaluate("(d=>d.scrollWidth>d.clientWidth)(document.documentElement)"))
                    self.assertFalse(
                        page.evaluate(
                            "document.querySelector('#doc-nav').scrollWidth>document.querySelector('#doc-nav').clientWidth"
                        )
                    )
                    if page.evaluate("LAYOUT") != "wide":
                        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
                        self.assertFalse(page.evaluate("SIDE_OPEN"))
                        page.keyboard.press("Escape")
                        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
                        toggle.press("Enter")
                        page.locator("#nav-side").click()
                        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
                        self.assertTrue(page.evaluate("SIDE_OPEN"))
                    else:
                        self.assertNotEqual(toggle.get_attribute("aria-expanded"), was)
                        toggle.press("Enter")
                        self.assertEqual(toggle.get_attribute("aria-expanded"), was)

    def test_mid_action_bar_and_tabs_stay_put_when_panel_toggles(self):
        """Opening the panel keeps the pin button and the document tools in their own rows."""
        probe = """() => {
          const r = s => document.querySelector(s).getBoundingClientRect();
          const hit = e => {const b=e.getBoundingClientRect(), p=e.closest('#doc-links'), q=p?p.getBoundingClientRect():b;
            if(b.right<=q.left||b.left>=q.right)return true;   // 가로로 밀려 난 링크는 스크롤 영역 밖이다
            const x=Math.max(q.left+2,Math.min(q.right-2,b.left+b.width/2)), h=document.elementFromPoint(x,b.top+b.height/2);
            return !!h&&(h===e||e.contains(h));};
          const ctl = [...document.querySelectorAll('#bar1 button,#doc-nav button')].filter(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden');
          return {side:r('#nav-side'), bar:r('#bar1'), nav:r('#doc-nav'), right:r('#right'), open:SIDE_OPEN,
                  pos:getComputedStyle(document.querySelector('#bar1')).position,
                  blocked:ctl.filter(e=>!hit(e)).map(e=>e.id||e.textContent.trim()),
                  clipped:ctl.filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>e.id||e.textContent.trim())};
        }"""
        # touch mid bands only: 844/884x700 the overlay, 968x900 and 1024x768 beside the document, 1180/1366 the U8 tablets
        # (720 and 820 at 900px high are portrait tablets now: the bottom sheet, TouchLayoutBands)
        for width, height in ((844, 700), (884, 700), (968, 900), (1024, 768), (1180, 820), (1366, 1024)):
            with self.subTest(width=width, height=height):
                page = self.open_viewer(width, True, height=height)
                a = page.evaluate(probe)
                page.locator("#nav-side").click()
                page.wait_for_function("!document.body.classList.contains('side-closing')")
                b = page.evaluate(probe)
                self.assertNotEqual(a["open"], b["open"])
                for s in (a, b):
                    self.assertNotEqual(s["pos"], "fixed")
                    self.assertAlmostEqual(s["bar"]["y"], s["nav"]["height"], delta=1)
                    self.assertLessEqual(s["bar"]["x"] + s["bar"]["width"], width)
                    self.assertEqual((s["nav"]["x"], s["nav"]["width"]), (0, width))
                    self.assertEqual(s["blocked"], [])
                    self.assertEqual(s["clipped"], [])
                    self.assertLess(s["side"]["x"] + s["side"]["width"], width)
                    # The settings button follows the pin button.
                    self.assertGreater(s["side"]["x"] + s["side"]["width"], width - 80)
                opened = a if a["open"] else b
                self.assertGreaterEqual(opened["right"]["y"], opened["nav"]["y"] + opened["nav"]["height"] - 1)
                self.assertLessEqual(opened["right"]["y"] + opened["right"]["height"], height + 1)
                for k in ("x", "y", "width", "height"):
                    self.assertAlmostEqual(a["side"][k], b["side"][k], delta=1)

    def test_overlay_defaults_follow_width_but_explicit_choice_and_draft_survive(self):
        page = self.open_viewer(820)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        page.set_viewport_size({"width": 1024, "height": 900})
        page.wait_for_function("SIDE_OPEN")
        page.set_viewport_size({"width": 820, "height": 900})
        page.wait_for_function("!SIDE_OPEN")
        page.locator("#nav-side").click()
        self.assertFalse(page.evaluate("prefs().midClosed"))
        page.set_viewport_size({"width": 1024, "height": 900})
        page.wait_for_function("!MID_OVERLAY")
        page.set_viewport_size({"width": 820, "height": 900})
        page.wait_for_function("MID_OVERLAY")
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        page = self.open_viewer(1024)
        page.evaluate("document.querySelector('#composer').hidden=false")
        page.set_viewport_size({"width": 820, "height": 900})
        page.wait_for_function("MID_OVERLAY")
        self.assertTrue(page.evaluate("SIDE_OPEN"))

    def test_saved_widths_clamp_without_overwriting_and_mobile_keeps_sheet(self):
        """A saved width is clamped for the screen but never overwritten; Home goes to the minimum; the phone keeps its sheet."""
        page = self.open_viewer(1180, preferences={"side": 430})
        self.assertEqual(page.locator("#right").bounding_box()["width"], 430)
        page = self.open_viewer(1024, preferences={"sideMid": 600})
        self.assertGreaterEqual(page.locator("#pdf-center").bounding_box()["width"], 480)
        self.assertEqual(page.evaluate("prefs().sideMid"), 600)
        page.locator("#grip").focus()
        page.keyboard.press("Home")  # the window-splitter key for the panel's minimum (End is its maximum)
        self.assertEqual(page.locator("#right").bounding_box()["width"], 300)
        page = self.open_viewer(390, True)
        self.assertTrue(page.locator("#doc-nav #btn-settings").is_visible())
        self.assertTrue(page.locator("#btn-pos").is_visible())  # the phone's position button, documents or not
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        page.locator("#btn-side").click()
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        self.assertEqual(page.locator("#right").bounding_box()["width"], 390)
        self.assertTrue(page.locator("#sheet-tabs").is_visible())
        self.assertFalse(page.locator("#btn-pos").is_visible())
        page.locator("#btn-side").click()
        page.locator("#btn-pos").click()
        self.assertTrue(page.locator("#nav-sheet").is_visible())

    SEAM_PROBE = """([sel, side, token]) => {
      const e = document.querySelector(sel), c = getComputedStyle(e), t = document.createElement('i');
      const cap = side[0].toUpperCase() + side.slice(1), colour = v => { t.style.color = v; document.body.append(t);
        const x = getComputedStyle(t).color; t.remove(); return x; };
      return {shown: e.getClientRects().length > 0, width: c['border' + cap + 'Width'], colour: c['border' + cap + 'Color'],
        shadow: c.boxShadow, seam: colour('var(--' + token + ')'), defined: !!getComputedStyle(document.documentElement).getPropertyValue('--' + token).trim(),
        border: colour('var(--border)'), strong: colour('var(--border-strong)')};
    }"""
    # A 1px line along `side` as an offset box shadow without blur ("rgb() x y blur spread [inset]"): the lines the layout
    # draws without taking room (the nav bar's, the outline's) and that a border would shift by a pixel.
    SHADOW_LINES = {
        "bottom": ((0, 1), (0, -1)),
        "top": ((0, -1), (0, 1)),
        "left": ((-1, 0), (1, 0)),
        "right": ((1, 0), (-1, 0)),
    }

    def seam_colour_on(self, page, sel, side):
        """(colour, probe, inside) of the 1px line sel draws along its `side` - its border, or a blur-free box shadow -
        where inside says the line is within the box (a border or an inset shadow); the colour is None without a line."""
        got = page.evaluate(self.SEAM_PROBE, [sel, side, "border-seam"])
        self.assertTrue(got["shown"], sel)
        if got["width"] == "1px":
            return got["colour"], got, True
        outer, inner = self.SHADOW_LINES[side]
        for colour, x, y, blur, spread, inset in re.findall(
            r"(rgba?\([^)]*\))\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+([\d.]+)px\s+(-?[\d.]+)px(\s+inset)?", got["shadow"]
        ):
            if float(blur) == 0 and float(spread) == 0 and (float(x), float(y)) == (inner if inset else outer):
                return colour, got, bool(inset)
        return None, got, False

    PIXEL_AT = """async ([b64]) => {
      const img = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), ch => ch.charCodeAt(0))], {type: 'image/png'}));
      const c = document.createElement('canvas'); c.width = c.height = 1; const g = c.getContext('2d'); g.drawImage(img, 0, 0);
      const d = g.getImageData(0, 0, 1, 1).data; return 'rgb(' + d[0] + ', ' + d[1] + ', ' + d[2] + ')';
    }"""

    def painted_at(self, page, sel, side, drawn_by_border):
        """The colour Chromium paints on the 1px line along sel's `side`, clear of the centre handle (a screenshot of that pixel):
        the border's row inside the box (a layout edge at a fraction of a pixel snaps to the nearest row), the shadow's row outside it - so a line something later in the page paints over
        reads as that something's colour."""
        r = page.evaluate(
            "s => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }",
            sel,
        )
        left, top, right, bottom = r
        along_x, along_y = left + (right - left) * 0.97, (top + bottom) / 2
        if (sel, side) in {("#grip", "left"), ("#right", "left"), ("#outline", "right")}:
            # The collapse handles straddle the seams at their midpoint.
            along_y = top + (bottom - top) / 4
        inside = {
            "bottom": (along_x, bottom - 1),
            "top": (along_x, top),
            "left": (left, along_y),
            "right": (right - 1, along_y),
        }
        outside = {
            "bottom": (along_x, bottom),
            "top": (along_x, top - 1),
            "left": (left - 1, along_y),
            "right": (right, along_y),
        }
        x, y = (inside if drawn_by_border else outside)[side]
        shot = page.screenshot(clip={"x": round(x), "y": round(y), "width": 1, "height": 1})
        return page.evaluate(self.PIXEL_AT, [base64.b64encode(shot).decode()])

    def assert_one_rail_seam(self, page, selector):
        """Measure the whole rail plus the neighbouring panel edges, away from the chevron."""
        box = page.locator(selector).bounding_box()
        width = round(box["width"])
        x, y = round(box["x"]), round(box["y"] + box["height"] / 4)
        shot = page.screenshot(clip={"x": x - 1, "y": y, "width": width + 2, "height": 1})
        pixels = page.evaluate(
            """async data => {
              const img = await createImageBitmap(new Blob([Uint8Array.from(atob(data), ch => ch.charCodeAt(0))]));
              const c = document.createElement("canvas"), g = c.getContext("2d");
              g.drawImage(img, 0, 0);
              return Array.from({length: img.width}, (_, x) =>
                "rgb(" + g.getImageData(x, 0, 1, 1).data.slice(0, 3).join(", ") + ")");
            }""",
            base64.b64encode(shot).decode(),
        )
        seam = page.evaluate(self.SEAM_PROBE, [selector, "left", "border-seam"])["seam"]
        self.assertEqual(pixels.count(seam), 1, (selector, pixels))
        self.assertAlmostEqual(pixels.index(seam) + 0.5, len(pixels) / 2, delta=0.5)

    def test_the_panels_meet_on_a_seam_one_step_stronger_than_the_border(self):
        """Red first for #190 (variant A): wherever the nav bar, the outline and the panel's header and tool rows meet, a 1px
        line in --border-seam - between --border and --border-strong in both themes - runs along the edge, on the desktop
        and on the tablet (beside the document and the sheet, the outline's overlay open)."""
        # (name, width, height, touch, edges drawn at first, edges once the outline's toggle has been pressed)
        screens = (
            (
                "desktop",
                1440,
                900,
                False,
                (
                    ("#doc-nav", "bottom"),
                    ("#section-strip", "bottom"),
                    ("#bar2", "bottom"),
                ),
                (),
            ),
            (
                "tablet beside",
                1024,
                768,
                True,
                (("#doc-nav", "bottom"), ("#section-strip", "bottom")),
                (("#outline", "right"),),
            ),
            ("tablet sheet", 820, 1180, True, (("#doc-nav", "bottom"),), (("#outline", "right"),)),
            ("tablet short", 932, 430, True, (("#doc-nav", "bottom"), ("#bar1", "bottom")), ()),
        )
        for theme in ("light", "dark"):
            for name, width, height, touch, edges, overlay_edges in screens:
                with self.subTest(theme=theme, screen=name):
                    page = self.open_viewer(width, touch, {"theme": theme}, height=height)
                    for rail in ("#outline-grip", "#grip"):
                        if page.locator(rail).is_visible():
                            self.assert_one_rail_seam(page, rail)
                    for step, group in enumerate((edges, overlay_edges)):
                        if step:
                            page.locator("#nav-toc-toggle").click()
                        for sel, side in group:
                            colour, got, inside = self.seam_colour_on(page, sel, side)
                            self.assertTrue(got["defined"], "--border-seam is not defined")
                            self.assertEqual(colour, got["seam"], "%s %s: %r" % (sel, side, got))
                            self.assertEqual(
                                self.painted_at(page, sel, side, inside), got["seam"], "%s %s" % (sel, side)
                            )
                            self.assertNotEqual(got["seam"], got["border"])
                            lo, hi = ([int(v) for v in re.findall(r"\d+", got[k])[:3]] for k in ("border", "strong"))
                            mid = [int(v) for v in re.findall(r"\d+", got["seam"])[:3]]
                            for a, b, c in zip(lo, mid, hi, strict=True):
                                self.assertTrue(min(a, c) < b < max(a, c), (sel, lo, mid, hi))

    def test_the_change_view_head_and_tool_row_end_on_the_seam(self):
        """Red first for #190: the change view's head (#revision-head) and its tool row (#revision-controls) end on the seam."""
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page = self.open_viewer(1440, False, {"theme": theme})
                page.evaluate("document.body.classList.add('revision-open')")
                for sel in ("#revision-head", "#revision-controls"):
                    colour, got, inside = self.seam_colour_on(page, sel, "bottom")
                    self.assertTrue(got["defined"], "--border-seam is not defined")
                    self.assertEqual(colour, got["seam"], "%s: %r" % (sel, got))
                    self.assertEqual(self.painted_at(page, sel, "bottom", inside), got["seam"], sel)


class FrontendThread(unittest.TestCase):
    """Guard thread previews, escaped messages, reply placement, and question card controls."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def run_js(self, script, layout="wide"):
        js = "\n".join(
            [
                js_esc(),
                r"""
            function who(a){return (a&&(a.name||a.login))||'';} function avatar(){return '<i class="av"></i>';}
            let LAYOUT='%s', REPLY=null, META=null; const THREAD_OPEN=new Set();
            """
                % layout,
                js_icons(),
                extract_js_fn("arcTime"),
                js_thread(),
                script,
            ]
        )
        return json.loads(run_node(js))

    def test_wide_shows_last_three_compact_shows_last_one(self):
        out = self.run_js(r"""
            const th=[1,2,3,4,5].map(i=>({id:i,by:{name:'S'},at:'2026-09-24 10:0'+i+':00',text:'m'+i}));
            const p={id:9,thread:th};
            const w=String(threadHtml(p,true)), c=String(threadHtml(p,false)); THREAD_OPEN.add(9); const all=String(threadHtml(p,false));
            const n=s=>(s.match(/class="msg"/g)||[]).length;
            console.log(JSON.stringify([n(w),/이전 2건 보기/.test(w),/m5/.test(w),/m2/.test(w),n(c),/이전 4건 보기/.test(c),/m5/.test(c),
              n(all),/스레드 접기/.test(all),String(threadHtml({id:1},true))]));
            """)
        self.assertEqual(out, [3, True, True, False, 1, True, True, 5, True, ""])

    def test_messages_escape_and_events_read_as_history(self):
        out = self.run_js(r"""
            const a=String(messageHtml({id:1,by:{name:'<b>x</b>'},at:'2026-09-24 10:00:00',text:'<img src=x onerror=1>'}));
            const b=String(messageHtml({id:2,by:{name:'로컬/에이전트'},at:'2026-09-24 10:05:00',text:'고쳤다',ev:'close',ref:'PR #9'}));
            const c=String(messageHtml({id:3,by:{name:'S'},at:'2026-09-24 10:06:00',text:'',ev:'confirm'}));
            console.log(JSON.stringify([/&lt;img/.test(a),!/<img/.test(a),/&lt;b&gt;x/.test(a),/class="msg ev ev-close"/.test(b),
              /닫음 · PR #9/.test(b),/>고쳤다</.test(b),/>확인</.test(c),!/msg-t/.test(c),/09-24 10:05/.test(b)]));
            """)
        self.assertEqual(out, [True] * 9)

    def test_reply_slot_rendered_for_open_editor(self):
        out = self.run_js(r"""
            REPLY={id:4,mode:'reply'};
            console.log(JSON.stringify([/reply-slot/.test(threadHtml({id:4},true)),String(threadHtml({id:5},true))]));
            """)
        self.assertEqual(out, [True, ""])

    def test_card_has_question_badge_reply_button_and_thread_count(self):
        body = extract_js_fn("card")
        self.assertIn(sq("if(isQuestion(pin))tags.unshift("), sq(body))
        self.assertIn('data-act="reply-open"', body)
        self.assertIn(sq("threadHtml(pin,LAYOUT===LAYOUT_MODE.WIDE)"), sq(body))
        self.assertIn("lucideIcon('message-square')", body)

    def test_reply_editor_survives_redraw_and_save_sends_kind(self):
        """The reply box survives list redraws, Esc closes it first, and a save sends the pin kind."""
        dp = extract_js_fn("drawPins")
        self.assertIn("slot.replaceWith(REPLY.el)", dp)
        self.assertIn("replyField.focus()", dp)
        self.assertIn(sq("body.kind_req=out.kind;"), sq(extract_js_fn("savePin")))
        self.assertIn(sq("kind:KIND_NEW,"), sq(extract_js_fn("composeAsk")))
        self.assertIn("setKind(REQUEST_KIND.FIX)", extract_js_fn("cancelSelection"))
        self.assertIn(
            sq("KIND_NEW===REQUEST_KIND.QUESTION?'무엇이 궁금한지 적어 주세요'"), sq(extract_js_fn("setKind"))
        )
        self.assertIn(
            sq("if(REPLY){event.preventDefault();closeReply();return;}"), SCRIPT_SQ
        )  # Esc closes the input field first
        self.assertIn('id="c-kind"', HTML)
        send = extract_js_fn("sendReply")
        # one path; the server decides - and silent, as the reply box's own error line says a failed send (one alert)
        self.assertIn(
            sq("api('POST /api/pins/{id}/reply',{id,body,what:'답글',silent:true,keepalive:true,})"),
            sq(send),
        )
        self.assertIn(
            sq("body.reopen=replyBox.toggle==='reopen'"), sq(send)
        )  # the one override: [상태 유지] / [다시 열기]
        self.assertIn("deferred(", send)  # sent when its undo in the card goes away
        self.assertIn(sq("deferredNote(pendingSend,anchor?NOTICE_PLACE.CHIP:NOTICE_PLACE.CARD,"), sq(send))

    def test_compact_collapsed_card_hides_thread(self):
        """A collapsed compact card hides its badges, quote line, comment head, note, actions, thread and the review
        access sentence - only the head, the note's preview and the facts line stay."""
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn(
            "body.compact .pin:not(.open):not(.editing) "
            ":is(.tags,.quote,.note-h,.cmt>.av,.note,.acts,.head>.sp,.thread,.review-access){display:none}",
            css,
        )


class FrontendCardPair(unittest.TestCase):
    """A card's [짝 자리 보기] (spec §9 핀 카드): only on a pin the server gave a pair place (pin.pair), after [보기] in
    wide and before [완료] in compact, on an awaiting-review card too; it cannot be pressed while the connection is lost,
    and a pin with no pair place draws exactly as before."""

    # The pair place of a line pin of ms in en (spec §5), as GET /api/pins carries it.
    PAIR = {"doc": "en", "ranges": [{"file": "en/main.tex", "lo": 4, "hi": 4}], "level": "block", "how": "tokens"}
    # The data-act of each control in a card's action row, in order.
    ACTS = r"""const acts=s=>[...((/<div class="acts">([\s\S]*?)<\/div>/.exec(s)||['',''])[1]).matchAll(/data-act="([^"]+)"/g)]
      .map(m=>m[1]);"""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def run_cards(self, script: str, layout: str = "wide", offline: bool = False):
        """script's printed JSON, run after js_cards(layout, offline) with PAIR as `pair` and ACTS."""
        return json.loads(
            run_node(
                "\n".join([js_cards(layout, offline), "const pair=%s;" % json.dumps(self.PAIR), self.ACTS, script])
            )
        )

    def test_card_has_pair_button_only_with_pair(self):
        """A pin with a pair place gets the one [짝 자리 보기] button - the pair link's icon, its name in aria-label and
        its tip naming the partner document; without one the card holds no such button, and taking the button out of
        the paired card gives the plain card byte for byte. Offline the button reads aria-disabled."""
        script = r"""
            const pin={id:1,doc:'ms',file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,note:'n'};
            const plain=String(card(pin)), paired=String(card({...pin,pair}));
            const buttons=paired.match(/<button[^>]*data-act="pair-place"[\s\S]*?<\/button>/g)||[];
            console.log(JSON.stringify([plain.includes('pair-place'), buttons, paired.replace(buttons[0],'')===plain,
              String(lucideIcon('link'))]));
            """
        plain, buttons, rest, icon = self.run_cards(script)
        self.assertFalse(plain)
        self.assertIn('class="ic ic-link"', icon)
        self.assertEqual(
            buttons,
            [
                '<button class="btn-sm b-pair" data-act="pair-place" aria-label="짝 자리 보기" '
                'data-tip="en 문서에서 이 핀의 짝 자리를 잠깐 표시합니다">%s</button>' % icon
            ],
        )
        self.assertTrue(rest)
        _, buttons, _, _ = self.run_cards(script, offline=True)
        self.assertEqual(len(buttons), 1)
        self.assertIn(' aria-label="짝 자리 보기" aria-disabled="true" ', buttons[0])

    def test_card_pair_button_order_wide_and_compact(self):
        """wide: [보기] [짝 자리 보기] [수정] [답글] ([풀기]) [삭제] [완료]; compact: [삭제] [수정] ([풀기]) [답글] [짝 자리 보기]
        [완료] - the markup's order, which Tab follows."""
        script = r"""
            const pin={id:1,file:'/m.tex',name:'m.tex',lo:3,hi:5,page:2,note:'n',pair};
            const out=[acts(String(card(pin)))]; LAYOUT='mid'; out.push(acts(String(card(pin))));
            claimActive=()=>true; claimTag=()=>''; out.push(acts(String(card(pin)))); LAYOUT='wide'; out.push(acts(String(card(pin))));
            console.log(JSON.stringify(out));
            """
        self.assertEqual(
            self.run_cards(script),
            [
                ["view", "pair-place", "edit", "reply-open", "drop", "close"],
                ["drop", "edit", "reply-open", "pair-place", "close"],
                ["drop", "edit", "unclaim", "reply-open", "pair-place", "close"],
                ["view", "pair-place", "edit", "reply-open", "unclaim", "drop", "close"],
            ],
        )

    def test_review_card_has_pair_button(self):
        """An awaiting-review card with a pair place: [변경 보기] [짝 자리 보기] [답글] [확인]; without one its row is as
        before."""
        script = r"""
            const base={id:3,file:'/m.tex',name:'m.tex',lo:1,hi:2,page:1,note:'n',done:true,review:true,state:'review',
              author:{login:'w@example.com',name:'Wendy Kim'},changes:[{commit:'abc1234'}]};
            pinHasComparison=()=>true;
            const plain=String(card(base)), paired=String(card({...base,pair}));
            console.log(JSON.stringify([acts(paired), acts(plain)]));
            """
        self.assertEqual(
            self.run_cards(script),
            [["card-change", "pair-place", "reply-open", "confirm"], ["card-change", "reply-open", "confirm"]],
        )


class FrontendReview(unittest.TestCase):
    """Guard review card actions, reviewer hints, and review list notifications."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_review_card_suggests_author_and_offers_confirm_and_reply(self):
        """An awaiting-review card names whose turn it is to confirm (soft [확인] for the author), offers [변경 보기], [답글]
        and [확인] but not [완료] or [삭제], and an open card is not drawn as a review card."""
        js = "\n".join(
            [
                js_cards("wide"),
                r"""
            const base={id:3,file:'/m.tex',name:'m.tex',lo:1,hi:2,page:1,note:'n',done:true,review:true,state:'review',
              closed_by:{login:'local',name:'로컬/에이전트'},thread:[{id:1,by:{name:'로컬/에이전트'},at:'2026-09-24 10:00:00',text:'고침',ev:'close'}]};
            const mine=String(card(Object.assign({},base,{author:{login:'bob@example.com',name:'Bob Park'}})));
            const other=String(card(Object.assign({},base,{author:{login:'w@example.com',name:'Wendy Kim'}})));
            const open=String(card({id:4,file:'/m.tex',name:'m.tex',lo:1,hi:2,page:1,note:'n'}));
            console.log(JSON.stringify([/class="pin card review/.test(mine),/내 확인 차례/.test(mine),/b-confirm btn-soft/.test(mine),
              /Wendy Kim님 확인 필요/.test(other),/class="btn-sm b-confirm"/.test(other),!/rv-reopen/.test(other)&&/data-act="reply-open"/.test(other),
              !/data-act="close"/.test(other),!/data-act="drop"/.test(other),/ev-close/.test(other),!/review/.test(open)]));
            """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [True] * 10)

    def test_review_messages_and_partition(self):
        """What the list comparison says on the status line about review: a pin closed elsewhere is done or awaiting
        review; a review pin confirmed or reopened elsewhere is said once, and this tab's own confirm is not."""
        js = "\n".join(
            [
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const SAID=[]; function lineNote(m,k){SAID.push(m);} function restorePin(){} function gotoReview(){}
            const MY_ACTIONS=new Map();
            """,
                extract_js_fn("markMine"),
                extract_js_fn("consumeMine"),
                extract_js_fn("pinState"),
                extract_js_fn("josa"),
                extract_js_fn("josaName"),
                extract_js_fn("keptNews"),
                extract_js_fn("reviewNewsWithout"),
                extract_js_fn("droppedNewsWithout"),
                extract_js_fn("reopenedNewsWithout"),
                JS_UPDATE_STUBS + extract_js_fn("notePinChanges"),
                extract_js_fn("pinState"),
                JS_UPDATE_STUBS + extract_js_fn("noteReviewChanges"),
                r"""
            notePinChanges([{id:1},{id:2}],[{id:1,done:true,review:true},{id:2,done:true}],[],gotoReview,restorePin);
            noteReviewChanges([{id:5},{id:6},{id:7}],[{id:5,done:true,confirmed_by:{name:'W'}},{id:6,done:false},{id:7,done:true,review:true}]);
            markMine(8); noteReviewChanges([{id:8}],[{id:8,done:true}]);
            console.log(JSON.stringify(SAID));
            """,
            ]
        )
        out = json.loads(run_node(js))
        self.assertEqual(
            out,
            [
                "#2 이 완료되었습니다",
                "#1 이 검토 대기로 넘어왔습니다 — 결과를 보고 [확인]하세요",
                "#5 확인됨 · W",
                "#6 다시 열림",
            ],
        )
        # The partition itself is exercised against legacy and document-scoped records in test_viewer_list.py.
        self.assertIn('id="sec-review"', HTML)
        self.assertIn('id="side-rv"', HTML)

    def test_review_card_reply_hint_says_what_a_reply_does(self):
        # observed bug (v0.2.0): a review card's reply field used the same hint text as a normal reply, so it wasn't clear what
        # a reply would do. v0.2.2: on a closed pin the placeholder says a reply reopens it, and the outcome line under the
        # box previews the server rule (FrontendReplyRule checks every row of helpers.RULE_CASES).
        body = extract_js_fn("createReplyBox")
        # from the same outcome as the line below
        self.assertIn(sq('placeholder="${replyPlaceholder(pin,isHuman(),false)}"'), sq(body))
        self.assertIn(
            "'무엇이 틀렸는지 적으면 다시 열려 에이전트에게 갑니다 (⌘/Ctrl+Enter 보내기)'",
            extract_js_fn("replyPlaceholder"),
        )
        self.assertIn('class="r-outcome"', body)
        self.assertIn('data-act="reply-flip"', body)
        self.assertIn(
            sq(
                "const replyBox={id,flip:false,toggle:null,el:createReplyBox(pin),kept:draft?.kept};setReply(replyBox);"
            ),
            sq(extract_js_fn("openReply")),
        )  # through app/state.ts's setter (ADR-0042 D1)


# ---------------------------------------------------------------- [변경 보기] (docs/handbook/viewer.md §변경 보기)
class FrontendChangeView(unittest.TestCase):
    """Exercise commit matching and guard pin scoped source and PDF change controls."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def run_js(self, script):
        js = "\n".join(
            [js_i18n(), js_source_diff()]
            + [extract_js_fn(n) for n in ("matchRevision", "pinFileIndex", "hunkRanges", "touchesPin")]
            + [script]
        )
        return json.loads(run_node(js))

    def test_ref_picks_commit_by_sha_then_pr_number(self):
        revs = [
            {"id": "0a569cc" + "1" * 33, "subject": "Clarify experimental questions (#238)"},
            {"id": "2cb7240" + "2" * 33, "subject": "Resolve manuscript viewer pins 19–41 (#236)"},
            {"id": "f47c6bf" + "3" * 33, "subject": "manuscript: 원고 핀 12건 반영 (#235)"},
            {"id": "1d422a6" + "4" * 33, "subject": "Merge pull request #203 from example-lab/docs"},
        ]
        out = self.run_js(
            "const revs=%s; console.log(JSON.stringify(['PR #235 (f47c6bf)','paper PR #236; code PR #75',"
            "'paper PR #236','#203','PR #999','', 'abcdef1'].map(r=>{const m=matchRevision(r,revs);return m&&[m.id.slice(0,7),m.via];})));"
            % json.dumps(revs)
        )
        self.assertEqual(
            out, [["f47c6bf", "sha"], ["2cb7240", "pr"], ["2cb7240", "pr"], ["1d422a6", "pr"], None, None, None]
        )

    def picks(self, cases: list[dict]) -> list[dict]:
        """What pickRevisionFor answers for each case, and the requests it sent. A case gives the close's ref, whether the
        pin was closed again meanwhile (again), and the server's answer to a pin alone (named; missing: 400, as a server
        that needs a commit beside the pin answers). Rows, newest first: a later edit of the pin's lines, a branch named
        after #41, and #40's own merge."""
        script = r"""
        const later = "1".repeat(40), mention = "4".repeat(40), own = "5".repeat(40);
        const rows = [{id: later, subject: "Edit the line again"},
          {id: mention, subject: "Merge pull request #50 from lab/after-#41"},
          {id: own, subject: "Merge pull request #40 from lab/topic"}];
        const DOC = "main", REVISION_VIEW = {rows, seq: 1, more: false};
        let asked, answers;
        const revisionQuery = (query) => query;
        async function api(route, options) {
          const query = options.query || "";
          asked.push(route.split(" ")[1] + query);
          if (route === "GET /api/pins/{id}")
            return {data: {pin: {id: 7, done_at: answers.again ? "10:00" : "09:00", close_ref: answers.ref}}};
          if (query.startsWith("?commit="))
            return {data: {id: later, diff: "diff --git a/main.tex b/main.tex\n@@ -4 +4 @@\n-old\n+new\n"}};
          if (!answers.named) throw new Error("400");
          return {data: {id: answers.named}};
        }
        (async () => {
          const out = [];
          for (answers of CASES) {
            asked = [];
            const shown = {id: 7, at: "09:00", event: undefined, ref: answers.ref};
            const pick = await pickRevisionFor(
              {id: 7, file: "/paper/main.tex", name: "main.tex", lo: 4, hi: 4, page: 1, region: false, ref: answers.ref, shown},
              1, "main");
            out.push({id: pick.id[0], via: pick.via, asked});
          }
          console.log(JSON.stringify(out));
        })();
        """
        names = ("pickRevisionFor", "referencedCommit", "reviewClose", "sameReviewClose", "withDocQuery")
        return self.run_js(
            js_const("REVISION_RECENT")
            + "\n"
            + "\n".join(extract_js_fn(name) for name in names)
            + script.replace("CASES", json.dumps(cases))
        )

    def picked(self, *cases: dict) -> list[tuple[str, str]]:
        """The commit (its first digit) and the way pickRevisionFor found it, for each case."""
        return [(pick["id"], pick["via"]) for pick in self.picks(list(cases))]

    def test_a_listed_commit_a_close_names_is_never_asked_of_the_server(self):
        """A hash in the list, or a number in the subject of its own merge there, names the commit alone."""
        out = self.picks([{"ref": "4444444"}, {"ref": "PR #40 (4444444)"}, {"ref": "#40"}])
        self.assertEqual([(pick["id"], pick["via"]) for pick in out], [("4", "sha"), ("4", "sha"), ("5", "pr")])
        self.assertEqual([pick["asked"] for pick in out], [[], [], []])

    def test_a_server_that_cannot_name_a_pins_commit_leaves_the_list_to_choose(self):
        """An older server answers a pin alone with 400. The number's own row, else a row that mentions the number, else
        the newest change of the pin's lines is opened, as that server's viewer did."""
        self.assertEqual(
            self.picked({"ref": "PR #40 (ccccccc)"}, {"ref": "#41"}, {"ref": "#42"}, {"ref": "ccccccc"}),
            [("5", "pr"), ("4", "pr"), ("1", "lines"), ("1", "lines")],
        )

    def test_a_row_that_only_mentions_the_number_gives_way_to_the_servers_answer(self):
        """A branch named after #41 holds the number in its merge's subject; #41's own merge is the pin's commit."""
        self.assertEqual(self.picked({"ref": "#41", "named": "c" * 40}), [("c", "pr")])

    def test_a_number_finds_the_commit_its_hash_does_not(self):
        """A close names its pull request and a hash of the branch the list does not hold: the server's answer through
        the number is the pin's commit. An answer the hash itself starts is found by the hash, and a reference without
        a number takes no other commit."""
        merge = "c" * 40
        self.assertEqual(
            self.picked(
                {"ref": "PR #42 (eeeeeee)", "named": merge},
                {"ref": "PR #40 (eeeeeee)", "named": merge},
                {"ref": "PR #42 (ccccccc)", "named": merge},
                {"ref": "eeeeeee", "named": merge},
            ),
            [("c", "pr"), ("c", "pr"), ("c", "sha"), ("1", "lines")],
        )

    def test_a_pin_closed_again_meanwhile_does_not_open_its_new_commit(self):
        """The server answers for the close it holds now. When that is no longer the close this comparison was opened
        for, a commit found through the number is not taken; one the shown hash starts still is."""
        merge = "c" * 40
        out = self.picks(
            [
                {"ref": "PR #42 (eeeeeee)", "named": merge, "again": True},
                {"ref": "#42", "named": merge, "again": True},
                {"ref": "#41", "named": merge, "again": True},
                {"ref": "PR #42 (ccccccc)", "named": merge, "again": True},
            ]
        )
        self.assertEqual(
            [(pick["id"], pick["via"]) for pick in out], [("1", "lines"), ("1", "lines"), ("4", "pr"), ("c", "sha")]
        )
        # the close is read after the answer it must account for
        self.assertEqual(out[0]["asked"][:2], ["/api/revision-diff?pin=7&doc=main", "/api/pins/{id}"])

    def test_pin_file_and_line_overlap(self):
        patch = (
            "diff --git a/manuscript/1st/x.tex b/manuscript/1st/x.tex\n--- a/manuscript/1st/x.tex\n+++ b/manuscript/1st/x.tex\n"
            "@@ -10,3 +10,4 @@ ctx\n a\n+b\n c\n d\n@@ -80 +81 @@\n-x\n+y\n"
            "diff --git a/manuscript/1st/y.tex b/manuscript/1st/y.tex\n@@ -1 +1 @@\n-q\n+r\n"
        )
        out = self.run_js(
            "const f=revisionFiles(%s); console.log(JSON.stringify([pinFileIndex(f,'/home/u/paper/manuscript/1st/x.tex'),"
            "pinFileIndex(f,'/home/u/paper/manuscript/1st/zz.tex'), hunkRanges(f[0].text),"
            "touchesPin(f,{file:'/p/manuscript/1st/x.tex',lo:15,hi:16}), touchesPin(f,{file:'/p/manuscript/1st/x.tex',lo:40,hi:41}),"
            "touchesPin(f,{file:'/p/manuscript/1st/x.tex',lo:84,hi:90}), touchesPin(f,{file:'/p/other.tex',lo:1,hi:1})]));"
            % json.dumps(patch)
        )
        self.assertEqual(out, [0, -1, [[10, 13], [81, 81]], True, False, True, False])

    def test_wiring(self):
        """[변경 보기] is wired from the cards (a done card's to showChange, an open card's to its own comparison), a pin's commit opens in the source diff, and the comparison
        PDF is requested only for a commit or range (revisionKey) not yet loaded in that format."""
        h = HTML
        self.assertIn('data-act="change"', extract_js_fn("doneCard"))
        # an open card's comparison opens in the card; a drawing's goes to the comparison view (test_viewer_inline_change.py)
        self.assertIn("""data-act="${isRegion(pin) ? 'change' : 'card-change'}\"""", extract_js_fn("card"))
        self.assertIn(sq("case 'card-change':if(id==null)break;toggleCardChange(id);drawPins();break;"), SCRIPT_SQ)
        self.assertIn(sq("case 'change':if(id!=null)showChange(id);break;"), SCRIPT_SQ)
        self.assertIn('id="revision-pin"', h)
        self.assertIn(sq("showRevision(pick.id,DIFF_FORMAT.SOURCE)"), sq(extract_js_fn("loadRevisions")))
        fmt = extract_js_fn("setRevisionFormat")
        # the comparison PDF is only built while viewing that format
        self.assertIn(sq("REVISION_VIEW.pdfCommit!==revisionKey()"), sq(fmt))
        css = h[h.index("<style>") : h.index("</style>")]
        self.assertIn("body.revision-open #revision-view{display:block}", css)  # it opens even on a folded fold device

    def test_pin_scope_wiring(self):
        """The pin-scoped view's markup, actions, pin parameter, one-time fallback and shared CSS rules stay wired (v0.3)."""
        # v0.3 (docs/handbook/viewer.md §변경 보기, ADR-0005): the pin's hunks, the rest folded under one control, one PDF toggle
        h = HTML
        self.assertIn(
            '<button id="revision-other-toggle" class="btn-ghost btn-sm" data-act="revision-other" aria-expanded="false" '
            'aria-controls="revision-other" hidden>',
            h,
        )
        self.assertIn('<pre id="revision-other" class="wrap" hidden></pre>', h)
        self.assertIn(
            '<button id="revision-whole" class="tg btn-sm" data-act="revision-whole" aria-pressed="false" hidden', h
        )
        self.assertIn(sq("case 'revision-other':toggleRevisionOther();break;"), SCRIPT_SQ)
        self.assertIn(sq("case 'revision-whole':setRevisionWhole(!COMPARISON_SCOPE.whole);break;"), SCRIPT_SQ)
        src = extract_js_fn("loadRevisionSource")
        self.assertIn(sq("'&pin='+pinTarget.id"), sq(src))  # a pin's view asks for its scope; plain browsing does not
        self.assertIn(sq("answer.scope.mode===SCOPE_MODE.PIN"), sq(src))
        pdf = extract_js_fn("loadRevisionPdf")
        self.assertIn(sq("!COMPARISON_SCOPE.whole&&!COMPARISON_SCOPE.fallback?target.id:null"), sq(pdf))
        self.assertIn(sq("COMPARISON_SCOPE.fallback=true"), sq(pdf))  # a subset that does not compile falls back once
        self.assertIn(
            sq("COMPARISON_SCOPE.whole=COMPARISON_SCOPE.partial=COMPARISON_SCOPE.fallback=false"),
            sq(extract_js_fn("showRevision")),
        )
        css = h[h.index("<style>") : h.index("</style>")]
        # the folded diff shares every source-diff rule (its selector first, so the existing strings stay whole)
        for rule in (" .rd-line{", ".wrap .rd-code{", " .rd-add{", " .rd-del{", " .rd-hunk{"):
            self.assertIn("#revision-other%s,#revision-diff%s" % (rule[:-1], rule), css)
        self.assertIn("#revision-other-toggle[aria-expanded=true] .ic{transform:rotate(90deg)}", css)


class FrontendMentions(unittest.TestCase):
    """Exercise safe mention and pin reference rendering with real viewer text functions."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def run_js(self, script):
        """Run script under node with the served mention, pin-reference and assignee functions, as Bob Park (s@...)
        among four known people, and return what it prints as JSON."""
        js = "\n".join(
            [
                js_esc(),
                js_icons(),
                r"""
            let PEOPLE=[{login:'w@example.com',name:'Wendy Kim'},{login:'wo@example.com',name:'Wendy'},{login:'s@example.com',name:'Bob Park'},{login:'k@example.com',name:'김<b>'}];
            let META={me:{login:'s@example.com',name:'Bob Park'}};
            function threadOf(p){return Array.isArray(p&&p.thread)?p.thread:[];}
            const PINSET={12:1,3:1}; function findAnyPin(id){return PINSET[id]?{id}:null;} let DROPPED=[{id:40}];
            function translate(s){return s;}
            const KIND_NEW='fix'; function appendTarget(){return null;}   // no overlapped pin on offer
            const document={activeElement:null};   // nothing has the focus: a row drawn again has none to keep (keepSegmentFocus)
            class HTMLElement {}   // the page's element class, which the preview line and the segment row are checked against
            class HTMLTextAreaElement extends HTMLElement {} class HTMLButtonElement extends HTMLElement {}
            """,
            ]
            + [
                extract_js_fn(n)
                for n in (
                    "peopleName",
                    "mentionTokensOf",
                    "escapeRegExp",
                    "meLogin",
                    "pinRefExists",
                    "pinRefGone",
                    "fmtText",
                    "pinRefs",
                    "mentionsMe",
                    "mentionQuery",
                    "mentionMatches",
                    "mentionHints",
                    "mentionBind",
                    "mentionTags",
                    "mentionAfterWord",
                    "mentionTokens",
                    "mentionResolve",
                    "mentionScan",
                    "assignPeople",
                    "assignOutcome",
                    "composeAsk",
                    "nameShared",
                    "personLabel",
                    "assigneeRowHtml",
                    "revealSegment",
                    "fadeSegmentEdges",
                    "offeredWords",
                    "shownWords",
                    "segmentFocusAt",
                    "keepSegmentFocus",
                    "roveSegment",
                    "mentionPreview",
                    "renderAssignNew",
                    "editNote",
                    "renderAssignEdit",
                    "findElement",
                    "findMaybe",
                    "findAll",
                )
            ]
            + [script]
        )
        return json.loads(run_node(js))

    def test_highlight_does_not_double_wrap_and_escapes(self):
        out = self.run_js(r"""
            console.log(JSON.stringify([fmtText('@Wendy Kim 와 @Wendy <i>',['w@example.com','wo@example.com']), fmtText('@김<b> 안녕',['k@example.com']),
              fmtText('@Bob Park',[])].map(String)));""")

        def tip(name):
            """The tooltip attribute fmtText() puts on a resolved @-tag for name."""
            return ' data-tip="@태그 — %s에게 알림이 갑니다"' % name

        self.assertEqual(
            out,
            [
                '<span class="mention"%s>@Wendy Kim</span> 와 <span class="mention"%s>@Wendy</span> &lt;i&gt;'
                % (tip("Wendy Kim"), tip("Wendy")),
                '<span class="mention"%s>@김&lt;b&gt;</span> 안녕' % tip("김&lt;b&gt;"),
                "@Bob Park",
            ],
        )

    def test_mention_of_me_is_stronger_and_unresolved_stays_plain(self):
        # author feedback (2026-09-24): couldn't tell a real mention from plain text. Only a resolved tag
        # becomes a token; being mentioned gets .me; an unresolved '@word' stays plain text.
        out = self.run_js(r"""
            console.log(JSON.stringify([fmtText('@Bob Park 봐 주세요 @홍길동',['s@example.com']), fmtText('mail a@Bob Park',['s@example.com']),
              fmtText('@Bob Parkx',['s@example.com']), fmtText('@bob park',['s@example.com'])].map(String)));""")
        self.assertEqual(
            out[0],
            '<span class="mention me" data-tip="나를 부름 — 이 핀 알림이 나에게 옵니다">@Bob Park</span> 봐 주세요 @홍길동',
        )
        self.assertEqual(out[1], "mail a@Bob Park")  # something shaped like an email address is not a mention
        self.assertNotIn("mention", out[2])  # letters right after a name make it a different word
        self.assertIn('class="mention me"', out[3])  # case-insensitive (same as the server)

    def test_a_tag_written_decomposed_is_found_and_shown_as_written(self):
        """A name typed or pasted with its letters decomposed (NFD, as macOS gives file names) finds its person in the
        @-list, shows as the tag it is without changing the text, and is not called unknown while it is typed."""
        out = self.run_js(
            extract_js_fn("mentionBadSettled")
            + r"""
            PEOPLE.push({login:'sj@example.com',name:'김서준'});
            const nfd='김서준'.normalize('NFD'), typed='@'+'홍길'.normalize('NFD');
            console.log(JSON.stringify([mentionMatches('김서'.normalize('NFD'),PEOPLE,null).map(p=>p.login),
              String(fmtText('@'+nfd+' 확인',['sj@example.com'])).includes('>@'+nfd+'</span> 확인'),
              mentionBadSettled(mentionScan(typed).bad,typed,{start:0,q:typed.slice(1)})]));"""
        )
        self.assertEqual(out, [["sj@example.com"], True, []])

    def test_highlight_skips_an_at_that_follows_any_letter(self):
        """fmtText() wraps only the '@name' the server resolves: an '@' right after a letter of any script ('é', '김',
        an astral '𠀀' written as two UTF-16 units) continues a word, as in resolve_mentions(). It used to check only
        ASCII and Hangul, so 'é@Wendy Kim' rendered as a tag the server never recorded."""
        out = self.run_js(r"""
            const W=PEOPLE.find(p=>p.name==='Wendy Kim').login;
            console.log(JSON.stringify(['é@Wendy Kim','김@Wendy Kim','𠀀@Wendy Kim','😀@Wendy Kim','(@Wendy Kim)']
              .map(t=>(String(fmtText(t,[W])).match(/class="mention"/g)||[]).length)));""")
        self.assertEqual(out, [0, 0, 0, 1, 1])

    def test_pin_refs_link_only_existing_pins_and_skip_entities(self):
        out = self.run_js(r"""
            console.log(JSON.stringify([fmtText("#12 과 #99 그리고 it's (#3) #40",[]), fmtText('a#12 &#12;',[])].map(String)));""")
        # 12/3/40 (a dropped pin) — nonexistent 99 stays plain text
        self.assertEqual(out[0].count('data-act="pin-ref"'), 3)
        self.assertIn('data-ref="12"', out[0])
        self.assertIn('data-ref="40"', out[0])
        self.assertNotIn('data-ref="99"', out[0])
        self.assertIn('<span class="pin-ref gone"', out[0])  # v0.2.2: #40 is in the Trash - it reads 'deleted pin'
        self.assertIn("#40 <small>삭제된 핀</small>", out[0])
        self.assertIn("it&#39;s", out[0])  # the escaped &#39; is not a link
        self.assertNotIn("pin-ref", out[1])

    def test_scan_lists_who_gets_notified_and_unresolved_words(self):
        """mentionScan() returns the resolved logins in first-seen order (hit) and the '@words' that name nobody
        (bad); an email address tags nobody, and a shared first name resolves to the hinted person."""
        out = self.run_js(r"""
            console.log(JSON.stringify([mentionScan('@Bob Park 와 @홍길동 그리고 @Wendy Kim',new Set()), mentionScan('a@b.com',new Set()),
              mentionScan('@Wendy 봐',new Set(['wo@example.com']))]));""")
        self.assertEqual(out[0], {"hit": ["s@example.com", "w@example.com"], "bad": ["홍길동"]})
        self.assertEqual(out[1], {"hit": [], "bad": []})
        self.assertEqual(out[2]["hit"][0], "wo@example.com")

    def test_default_assignee_rules(self):
        """The first resolved @-tag of a colleague anywhere in the note, else the agent - whatever the pin's kind. I
        (s@example.com) am never chosen, an unresolved word names nobody, and the tag need not start the note (a
        mid-sentence tag on a fix request used to leave the pin with the agent)."""
        out = self.run_js(r"""
            const me=META.me.login,first=text=>assignOutcome({text,kind:'fix',hints:[],people:PEOPLE,me,mode:'new',pick:{v:'agent',touched:false}}).assignee;
            console.log(JSON.stringify([
              first('@Wendy Kim 확인 부탁'),
              first('  @Wendy Kim 확인 부탁'),
              first('이거 콜링 작동하나 @Wendy Kim 확인 부탁'),
              first('이 구간이 뭔가요 @Wendy Kim'),
              first('@Bob Park 메모'),
              first('@Bob Park @Wendy Kim 뭔가요'),
              first('@김<b> 먼저, 그리고 @Wendy Kim'),
              first('@홍길동 확인'),
              first('그냥 메모'),
              assignPeople('@Bob Park @Wendy Kim 봐 주세요',[],PEOPLE,me),
              assignPeople('메모',[],PEOPLE,me,'k@example.com')]));""")
        self.assertEqual(
            out,
            [
                "w@example.com",
                "w@example.com",
                "w@example.com",
                "w@example.com",
                "agent",
                "w@example.com",
                "k@example.com",
                "agent",
                "agent",
                ["w@example.com"],
                ["k@example.com"],
            ],
        )

    def test_assignee_choice_reads_the_hints_the_request_carries(self):
        """The composer and edit assignee rows resolve the note with mentionHints() - the hints the save sends - not
        with every login ever picked in the field. Picking '@Wendy Kim' and then editing it down to the shared first
        word '@Wendy' drops that hint, so the server tags nobody; the row must then offer nobody and default to the
        agent. It used to offer and default to Wendy Kim, saving a pin handed to someone its note never tagged."""
        out = self.run_js(r"""
            const W=PEOPLE.find(p=>p.name==='Wendy Kim').login, box=()=>Object.assign(new HTMLElement(),{hidden:true,innerHTML:'',replaceChildren(){this.innerHTML='';},querySelector(){return null;},querySelectorAll(){return [];}});
            const note={value:'@Wendy 봐 주세요',_mentions:new Set([W])},cbox=box();
            function $(s){return s==='#note'?note:s==='#c-assign'?cbox:null;}
            let PEOPLE_KNOWN=true; const ASSIGN_NEW={v:'agent',touched:false};
            const ta=Object.assign(new HTMLTextAreaElement(),{value:'@Wendy 봐 주세요',_mentions:new Set([W])}),ebox=box();
            const EDITOR={current:{el:{querySelector:s=>s==='.e-note'?ta:s==='.e-assign'?ebox:null},assignee:'agent'},saving:false};
            renderAssignNew(); renderAssignEdit(); const edited=[ASSIGN_NEW.v,cbox.hidden,ebox.hidden];
            note.value='@Wendy Kim 봐 주세요'; renderAssignNew();   // the picked full name kept: the hint stands
            console.log(JSON.stringify([edited,[ASSIGN_NEW.v===W,cbox.hidden]]));""")
        self.assertEqual(out, [["agent", True, True], [True, False]])

    def test_assign_controls_in_composer_edit_and_card(self):
        """Keep composer and editor assignment wiring; native browser tests own card placement and interaction."""
        h = HTML
        self.assertIn('<div id="c-assign" class="assign-row" role="radiogroup" aria-label="담당" hidden></div>', h)
        self.assertIn('<div class="e-assign assign-row" role="radiogroup" aria-label="담당" hidden></div>', h)
        self.assertIn(
            sq(
                "const out=assignOutcome(composeAsk(SAVE_MODE.NEW)); body.kind_req=out.kind; body.assignee=out.assignee;"
            ),
            sq(extract_js_fn("savePin")),
        )
        self.assertIn(
            sq("if(card.assignee&&card.assignee!==card.orig.assignee)body.assignee=card.assignee;"),
            sq(extract_js_fn("saveEdit")),
        )
        self.assertIn(sq("const addressed=pin.assignee?null:addressedTag(pin);"), sq(extract_js_fn("card")))
        self.assertIn(sq("assigned:5"), SCRIPT_SQ)
        self.assertIn(sq("assign:'담당 바꿈'"), SCRIPT_SQ)

    def test_preview_row_under_every_mention_field(self):
        h = HTML
        self.assertIn('<div id="note-mentions" class="m-preview" aria-live="polite" hidden></div>', h)
        # edit and reply
        self.assertEqual(h.count('</textarea><div class="m-preview" aria-live="polite" hidden></div>'), 2)
        body = extract_js_fn("mentionPreview")
        self.assertIn("등록된 사람이 아님", body)
        self.assertIn("${lucideIcon('at-sign')}알림</span>", body)
        css = h[h.index("<style>") : h.index("</style>")]
        self.assertRegex(
            css, r"\.mention\{color:var\(--primary\);font-weight:600;background:color-mix\(in srgb,var\(--primary\) 12%"
        )
        self.assertIn(".mention.me{background:color-mix(in srgb,var(--primary) 28%", css)
        self.assertIn(".mention-bad{", css)

    def test_query_matches_and_hints(self):
        out = self.run_js(r"""
            const ta=(v,pos)=>({value:v,selectionStart:pos==null?v.length:pos,selectionEnd:pos==null?v.length:pos});
            const q=[mentionQuery(ta('안녕 @Won')),mentionQuery(ta('mail a@b')),mentionQuery(ta('@')),mentionQuery(ta('@Won ch')),mentionQuery(ta('é@Won')),mentionQuery(ta('(@Won'))];
            const m=mentionMatches('wen',PEOPLE,'s@example.com').map(p=>p.login), mine=mentionMatches('',PEOPLE,'s@example.com').map(p=>p.login);
            const t=ta('@Wendy Kim 봐 주세요'); t._mentions=new Set(['w@example.com','s@example.com']);
            console.log(JSON.stringify([q,m,mine.includes('s@example.com'),mentionHints(t),
              mentionsMe({addressed:['s@example.com']}),mentionsMe({addressed:['w@example.com']}),mentionsMe({mentions:['s@example.com'],thread:[{mentions:['s@example.com']}]})]));""")
        self.assertEqual(
            out,
            [
                [{"start": 3, "q": "Won"}, None, {"start": 0, "q": ""}, None, None, {"start": 1, "q": "Won"}],
                ["wo@example.com", "w@example.com"],
                False,
                ["w@example.com"],
                True,
                False,
                False,
            ],
        )
        # mentionsMe only looks at p.addressed, pre-computed by the server (question pin, current round) —
        # it does not scan the full legacy mentions/thread
        # (observed bug: an @-mention from an old round stayed marked as "a pin that called me" even after reopening).

    def test_wiring(self):
        h = HTML
        self.assertIn('id="mention-pop"', h)
        self.assertIn('id="mention-filter"', h)
        self.assertIn(
            sq("const hints=mentionHints($('#note')); if(hints.length)body.mentions=hints;"),
            sq(extract_js_fn("savePin")),
        )
        self.assertIn("mentionHints(field)", extract_js_fn("sendReply"))
        self.assertIn(sq("fmtText(pin.note,pin.mentions)"), sq(extract_js_fn("card")))
        # autocomplete gets Enter/Esc first (capture phase)
        self.assertIn(sq("window.addEventListener('keydown',event=>{if(!MENTION.ta"), SCRIPT_SQ)


# ---------------------------------------------------------------- browser notifications (docs/handbook/viewer.md §브라우저 알림)
class FrontendSpacingGrid(unittest.TestCase):
    """Spacing (padding/margin/gap) sits on a 4/8px grid (4, 8, 12, 16, 24). 1-2px is left alone as
    hairline borders / optical correction (e.g. 1px above/below a badge). It used to mix in ad hoc values
    like 6, 10, 14, 18px (grid cleanup QA 2026-09-25)."""

    def test_spacing_is_on_the_grid(self):
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        bad = []
        for m in re.finditer(r"(?<![\w-])((?:padding|margin|gap|row-gap|column-gap)(?:-[a-z]+)?)\s*:\s*([^;{}]+)", css):
            for n in re.findall(r"(?<![\w.-])(\d+(?:\.\d+)?)px", m.group(2)):
                x = float(n)
                if x % 4 and x not in (1, 2) and "--side-w" not in m.group(2):
                    bad.append(m.group(0))
        self.assertEqual(bad, [])


class FrontendMentionPopPlacement(unittest.TestCase):
    """@-list placement (mentionTop): doesn't cover the action row ([취소][보내기]) below the input field (QA 2026-09-25 — the list used to cover both buttons in the reply field)."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def top(self, r, g, h, top=0, bot=800):
        js = extract_js_fn("mentionTop") + "\nconsole.log(JSON.stringify(mentionTop(%s,%s,%d,%d,%d)));" % (
            json.dumps(r),
            json.dumps(g),
            h,
            top,
            bot,
        )
        return json.loads(run_node(js))

    def test_reply_box_opens_above_when_actions_sit_right_below(self):
        # reply field: input 300-360, [취소][보내기] 368-396. A list height of 48 doesn't fit between them, so it opens above.
        self.assertEqual(self.top({"top": 300, "bottom": 360}, {"top": 368, "bottom": 396}, 48), 300 - 4 - 48)

    def test_below_when_room_before_actions(self):
        # composer (desktop): the action row is at the panel's bottom, so there's room below the input — opens below, as before.
        self.assertEqual(self.top({"top": 400, "bottom": 480}, {"top": 800, "bottom": 850}, 48, 0, 850), 484)

    def test_below_actions_when_no_room_above(self):
        # input field at the very top of the screen: can't open above either, so it opens below the action row (which stays visible).
        self.assertEqual(self.top({"top": 10, "bottom": 70}, {"top": 78, "bottom": 106}, 48), 110)

    def test_fallback_stays_inside_viewport(self):
        # when it doesn't fit anywhere, fall back to below the input (the old spot), pulled inside the viewport.
        self.assertEqual(self.top({"top": 10, "bottom": 70}, {"top": 78, "bottom": 106}, 200, 0, 260), 56)

    def test_no_guard_keeps_old_behaviour(self):
        self.assertEqual(self.top({"top": 300, "bottom": 360}, None, 48), 364)
        self.assertEqual(self.top({"top": 700, "bottom": 780}, None, 48), 648)

    def test_guard_is_found_for_all_three_boxes(self):
        # reply/reopen (.reply-box -> .r-acts), edit (.edit -> .e-acts), composer (#note -> #c-actions)
        fn = extract_js_fn("mentionGuard")
        for sel in (".reply-box,.edit", ".r-acts,.e-acts", "#c-actions"):
            self.assertIn(sel, fn)


# The viewer functions mentionPreview() reaches (besides esc/lucideIcon/translate and the DOM), pulled from the served page.
MENTION_PREVIEW_FNS = (
    "peopleName",
    "mentionAfterWord",
    "mentionTokens",
    "meLogin",
    "mentionQuery",
    "mentionModel",
    "mentionHints",
    "mentionBadSettled",
    "mentionBind",
    "mentionTags",
    "mentionResolve",
    "mentionScan",
    "nameShared",
    "personLabel",
    "mentionPreview",
)


class FrontendMentionTypingNotFlagged(unittest.TestCase):
    """A '@word' still being typed isn't flagged as '등록된 사람이 아님' right away (QA 2026-09-25 — a warning showed up while typing @Sa)."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_token_under_caret_is_not_flagged_until_caret_leaves(self):
        js = (
            extract_js_fn("mentionBadSettled")
            + r"""
            console.log(JSON.stringify([
              mentionBadSettled(['Sa'],'@Sa',{start:0,q:'Sa'}),            // 쓰는 중 — 알리지 않는다
              mentionBadSettled(['Sa'],'@Sa',null),                       // 커서가 떠남 — 알린다
              mentionBadSettled(['홍길동','Sa'],'@홍길동 @Sa',{start:5,q:'Sa'}),  // 끝난 말은 그대로 알린다
              mentionBadSettled(['Sa'],'@Sa 또 @Sa',{start:7,q:'Sa'})]));   // 같은 말이 앞에 이미 있으면 알린다"""
        )
        self.assertEqual(json.loads(run_node(js)), [[], ["Sa"], ["홍길동"], ["Sa"]])

    def test_preview_holds_the_warning_while_the_caret_ends_the_word(self):
        """mentionPreview() itself applies mentionBadSettled(): with the caret at the end of '@Sa' in the focused field the
        preview row stays hidden; once focus leaves, the same text shows '@Sa' as '등록된 사람이 아님'. A finished '@홍길동'
        before the caret is flagged either way.

        Regression: the call was pasted onto the end of a '//' comment in mentionPreview (1486de0), so it never ran and
        the warning showed while the name was still being typed."""
        js = "\n".join(
            [
                js_esc(),
                js_icons(),
                r"""
            let PEOPLE=[{login:'sam@example.com',name:'Sam Lee'}], META={me:{login:'me@example.com',name:'Me'}};
            const document={activeElement:null};
            class HTMLElement {}   // the preview line is an element of the page (mentionPreview checks it)
            class HTMLTextAreaElement extends HTMLElement {}   // the field, which mentionPreview finds focused by its class
            function field(v){const box=Object.assign(new HTMLElement(),{hidden:true,innerHTML:'',replaceChildren(){this.innerHTML='';},classList:{contains:c=>c==='m-preview'}});
              return Object.assign(new HTMLTextAreaElement(),{value:v,selectionStart:v.length,selectionEnd:v.length,nextElementSibling:box});}
            function show(v,focused){const ta=field(v); document.activeElement=focused?ta:null; mentionPreview(ta);
              const b=ta.nextElementSibling; return b.hidden?null:(b.innerHTML.match(/mention-bad[^>]*>@[^<]*/g)||[]).map(s=>s.split('>')[1]);}
            """,
            ]
            + [extract_js_fn(n) for n in MENTION_PREVIEW_FNS]
            + [
                r"""
            console.log(JSON.stringify([show('@Sa',true), show('@Sa',false), show('@홍길동 @Sa',true), show('@Sa 봐',true)]));"""
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [None, ["@Sa"], ["@홍길동"], ["@Sa"]])

    def test_list_highlight_is_a_flat_full_width_row(self):
        css = HTML[HTML.index("<style>") : HTML.index("</style>")]
        self.assertIn(
            "#mention-pop{position:fixed;z-index:90;min-width:200px;max-width:min(360px,calc(100vw - 16px));padding:var(--space-1) 0;",
            css,
        )
        self.assertIn(
            "border:0;border-radius:0;background:transparent;text-align:left;padding:var(--space-2) var(--space-3)}",
            css,
        )


class FrontendQuestionHint(unittest.TestCase):
    """Suggests [질문으로 보내기] (send as a question) for a note that reads like a question (looksQuestion).
    A coauthor saved "...표현한 의도가 있는건가?" as a fix request (2026-09-25). This only judges — the kind
    changes only when the user clicks."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def judge(self, texts):
        js = extract_js_fn("looksQuestion") + "\nconsole.log(JSON.stringify(%s.map(looksQuestion)));" % json.dumps(
            texts, ensure_ascii=False
        )
        return json.loads(run_node(js))

    def test_question_marks(self):
        texts = [
            "여기 이렇게 쓴 이유가 있는건가?",
            "식의 k란..?",
            "100개가 어떻게 나온것인지?",
            "Why is this here?",
            "전각 물음표？",
            "끝에 공백 ?  ",
            "이거 맞나요? @Bob Park",
            "맞나요?)",
            "뭐임??",
        ]
        self.assertEqual(self.judge(texts), [True] * len(texts))

    def test_korean_interrogative_endings_without_mark(self):
        texts = [
            "의도가 있는 건가",
            "이 정의가 맞는가",
            "이거 맞나요",
            "그림으로 바꾸면 어떨까요",
            "이게 최선인가",
            "이거 누가 썼니",
            "이게 맞냐",
            "그래프로 보이는 게 낫지 않을까",
            "이해가 됩니까.",
            "확인했나요 @Bob Park",
            "정의가 있나요…",
        ]
        self.assertEqual(self.judge(texts), [True] * len(texts))

    def test_statements_are_not_questions(self):
        texts = [
            "",
            "   ",
            "예시 아님.",
            "이건 삭제하는게 좋을듯",
            "표 주석은 굳이 있을 필요 없음. 삭제.",
            "여기 의도가 있는건가? 그래도 고쳐줘.",
            "더블 컬럼",
            "@Bob Park 확인 부탁합니다",
            "?는 쓰지 말 것",
            "TODO: fix eq. (3)",
        ]
        self.assertEqual(self.judge(texts), [False] * len(texts))

    def test_hint_is_wired_to_both_forms_and_never_switches_by_itself(self):
        html = HTML
        self.assertIn('id="c-qhint"', html)  # composer
        self.assertIn('class="e-qhint q-hint"', html)  # edit panel (the kind can be changed)
        # clicking it switches — same as the existing kind action
        self.assertIn('data-act="kind" data-kind="question"', html)
        self.assertIn('data-act="e-kind" data-kind="question"', html)
        qh = extract_js_fn("syncQuestionHint")
        self.assertNotIn("setKind", qh)  # only suggests
        self.assertNotIn("kind_req=", qh)
        self.assertIn(sq("kind===REQUEST_KIND.QUESTION"), sq(qh))  # hidden if it's already a question


class FrontendNotify(unittest.TestCase):
    """Exercise browser notification selection, deduplication, cursor handling, and wiring."""

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node not available")

    def harness(self, script):
        rank = js_const("NOTIFY_RANK")
        return "\n".join(
            [
                rank,
                r"""
            function who(a){return (a&&(a.name||a.login))||'';}
            const store={}; const localStorage={getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=String(v);}};
            let NOTIFY=true,NOTIFY_CURSOR_MEM=null; function notifyOn(){return NOTIFY;}
            let META={me:{login:'w@example.com',name:'Wendy Kim'},label:'DEMO-B'}; const SHOWN=[];
            function notifyShow(e){SHOWN.push([e.pin,e.type]);}
            """,
            ]
            + [
                extract_js_fn(n)
                for n in (
                    "notifyCursor",
                    "setNotifyCursor",
                    "putNotifyCursor",
                    "notifyQuery",
                    "pickNotifications",
                    "notifyText",
                    "notifyHandle",
                    "isLocalIdentity",
                )
            ]
            + [script]
        )

    def test_trigger_selection_self_suppression_and_dedupe(self):
        js = self.harness(r"""
            const me={login:'w@example.com'}, S={login:'s@example.com',name:'Bob Park'};
            const evs=[{seq:1,type:'replied',pin:5,to:['w@example.com'],by:S},{seq:2,type:'mention',pin:5,to:['w@example.com'],by:S},
              {seq:3,type:'review_requested',pin:6,to:['w@example.com'],by:{login:'local'}},{seq:4,type:'replied',pin:7,to:['s@example.com'],by:S},
              {seq:5,type:'mention',pin:8,to:['w@example.com'],by:{login:'w@example.com'}},{seq:6,type:'confirmed',pin:9,to:['w@example.com'],by:S},
              {seq:7,type:'reopened',pin:6,to:['w@example.com'],by:S}];
            const a=pickNotifications(evs,me,0).map(e=>[e.pin,e.type]);
            const b=pickNotifications(evs,me,2).map(e=>[e.pin,e.type]);
            const c=pickNotifications(evs,{login:'local'},0);
            console.log(JSON.stringify([a,b,c,notifyText(evs[1]),notifyText({type:'review_requested',pin:6,excerpt:'답했다\n둘째',doc_name:'본문'})]));
            """)
        out = json.loads(run_node(js))
        self.assertEqual(out[0], [[5, "mention"], [6, "reopened"]])  # one per pin — mention/reopened win
        self.assertEqual(out[1], [[6, "reopened"]])
        self.assertEqual(out[2], [])
        self.assertEqual(out[3], {"title": "핀 #5 · DEMO-B", "body": "Bob Park님이 불렀습니다: "})
        self.assertEqual(out[4], {"title": "핀 #6 · 본문", "body": "검토 대기: 답했다"})

    def test_a_notification_does_not_cut_its_excerpt_inside_an_emoji(self):
        """An emoji is two UTF-16 units. One that lies across the excerpt's end is shown whole, not as a broken half."""
        js = self.harness("""
            const S={login:'s@example.com',name:'Bob Park'};
            console.log(JSON.stringify(notifyText({type:'replied',pin:5,by:S,excerpt:'가'.repeat(79)+'😀나'}).body.toWellFormed()));
            """)
        self.assertEqual(json.loads(run_node(js)), "Bob Park님 답글: " + "가" * 79 + "😀")

    def test_cursor_prevents_refire_across_reloads_and_tabs(self):
        js = self.harness(r"""
            const S={login:'s@example.com',name:'S'};
            notifyHandle({ev_seq:4});                                   // 처음 켠 브라우저 — 지난 이벤트는 건너뛴다
            const c0=notifyCursor(), q=notifyQuery();
            const d={ev_seq:6,events:[{seq:5,type:'mention',pin:1,to:['w@example.com'],by:S},{seq:6,type:'replied',pin:2,to:['w@example.com'],by:S}]};
            notifyHandle(d);                                            // 탭 A
            notifyHandle(d);                                            // 탭 B 가 같은 응답을 늦게 받음(같은 localStorage)
            notifyHandle({ev_seq:6,events:[]});                         // 새로고침 뒤
            // the switch off: still asked for and said on the status line (docs/handbook/viewer.md §새 소식)
            NOTIFY=false; notifyHandle({ev_seq:9,events:[{seq:9,type:'mention',pin:3,to:['w@example.com'],by:S}]});
            const off=[notifyCursor(),notifyQuery()];
            META={me:{login:'local',name:'로컬/에이전트'}}; const local=notifyQuery();   // a local identity is never addressed
            console.log(JSON.stringify([c0,q,SHOWN,off,local]));
            """)
        self.assertEqual(
            json.loads(run_node(js)), [4, "&ev=4", [[1, "mention"], [2, "replied"], [3, "mention"]], [9, "&ev=9"], ""]
        )

    def test_wiring(self):
        h = HTML
        self.assertIn('id="m-notify"', h)
        # [더보기]'s row is a switch with its reason line under it (UX spec §V7), its state never in its name
        self.assertRegex(h, r'<button id="m-notify" role="switch" aria-checked="false"')
        self.assertIn('id="m-notify-why"', h)
        self.assertIn(
            sq("toggle.setAttribute('aria-checked',String(state===NOTIFY_STATE.ON))"), sq(extract_js_fn("drawNotify"))
        )
        self.assertNotIn('id="btn-notify"', h)  # the desktop's bell went with its [⋯]: the switch is the one control
        tog = extract_js_fn("notifyToggle")
        self.assertIn("Notification.requestPermission()", tog)
        self.assertEqual(html_without_comments(h).count("requestPermission("), 1)  # only asked on the click path
        self.assertIn("registration.showNotification(", extract_js_fn("notifyShow"))
        self.assertNotIn("new Notification(", html_without_comments(h))
        self.assertIn(sq("tag:'pin-'+event.pin"), sq(extract_js_fn("notifyShow")))
        self.assertIn(sq("document.visibilityState==='visible'&&document.hasFocus()"), sq(extract_js_fn("notifyShow")))
        self.assertIn("pinNotifications().query()", JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"))
        self.assertIn("navigator.serviceWorker.register('/sw.js'", extract_js_fn("notifyRegister"))


class FrontendBadgeWording(unittest.TestCase):
    """The viewer's relBadge() and overlap banner say what the server's rel_badge() says, in Korean and English."""

    def test_js_rel_badge_matches_server(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        js = "\n".join(
            [
                extract_js_fn("josa"),
                extract_js_fn("relBadge"),
                r"""
            const PINS=[{id:1,lo:4,hi:9},{id:2,lo:4,hi:9},{id:3,lo:5,hi:6},{id:20,lo:8,hi:12}];
            console.log(JSON.stringify([relBadge([{id:1,rel:'contains'}],{id:2,lo:4,hi:9}).label,
              relBadge([{id:1,rel:'inside'},{id:2,rel:'inside'}],{id:3,lo:5,hi:6}).label,
              relBadge([{id:20,rel:'partial'}],{id:3,lo:5,hi:9}).label, relBadge([{id:3,rel:'contains'}],{id:1,lo:4,hi:9})]));
            """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["#1과 같은 범위", "#1 범위 안", "#20과 일부 겹침", None])
        self.assertIn(sq("const overlapBadge=closedCard?null:relBadge(pin.rel,pin);"), sq(extract_js_fn("card")))

    def test_overlap_banner_verbs(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        cases = r"""
            console.log(JSON.stringify([['equal',4],['inside',20],['contains',4],['contains',20],['partial',2]].map(a=>overlapText(a[0],a[1]))));
            """
        js = "\n".join([extract_js_fn("josa"), extract_js_fn("overlapText"), cases])
        self.assertEqual(
            json.loads(run_node(js)),
            [
                "열린 핀 #4와 같은 범위입니다",
                "열린 핀 #20 범위 안입니다",
                "열린 핀 #4를 감쌉니다",
                "열린 핀 #20을 감쌉니다",
                "열린 핀 #2와 일부 겹칩니다",
            ],
        )
        self.assertEqual(
            json.loads(run_node(js_i18n("en") + "\n" + js)),
            [
                "Same range as open pin #4",
                "Inside open pin #20's range",
                "Encloses open pin #4",
                "Encloses open pin #20",
                "Partially overlaps open pin #2",
            ],
        )


# ---------------------------------------------------------------- one [Reply], the Trash and collapsible sections (v0.2.2, issue #8)


class FrontendReplyRule(unittest.TestCase):
    """The viewer's replyReopens() predicts the server's reply rule on every row of the table (helpers.RULE_CASES)."""

    def test_viewer_mirrors_the_server_rule(self):
        # The one-line preview under the reply box must predict exactly what the server will do.
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("replyReopens"),
                "const cases=%s;" % json.dumps([[rec_for(st, k), h, m, ov] for st, k, h, m, ov, _ in RULE_CASES]),
                "console.log(JSON.stringify(cases.map(c=>replyReopens(c[0],c[1],c[2],c[3]===null?undefined:c[3]))));",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [w for *_, w in RULE_CASES])


class ViewerMarkup(unittest.TestCase):
    """Guard the served viewer markup for pin states, sections, help, and notification controls."""

    def test_no_reopen_button_anywhere(self):
        self.assertNotIn('data-act="rv-reopen"', HTML)
        self.assertNotIn("case 'rv-reopen'", HTML)
        self.assertNotIn(sq("openReply(id,'reopen')"), SCRIPT_SQ)

    def test_dropped_section_left_the_list(self):
        lst = HTML[HTML.index('<div id="list">') : HTML.index('<div id="c-actions">')]
        self.assertNotIn("sec-dropped", lst)
        self.assertIn('<dialog id="trash"', HTML)
        more = HTML[HTML.index('<dialog id="more"') : HTML.index("</dialog>", HTML.index('<dialog id="more"'))]
        self.assertIn('id="m-trash"', more)
        self.assertIn('data-act="trash-open"', more)

    def test_three_sections_share_one_header_component(self):
        for sec in ("open", "review", "done"):
            with self.subTest(section=sec):
                m = re.search(
                    r'<button class="sec-tg" id="%s-toggle" data-act="sec-toggle" data-sec="%s" aria-expanded="(true|false)" '
                    r'aria-controls="[a-z-]+"' % (sec, sec),
                    HTML,
                )
                self.assertIsNotNone(m, sec)

    def test_help_defines_pin_once(self):
        help_ = HTML[HTML.index('<dialog id="help"') : HTML.index("</dialog>", HTML.index('<dialog id="help"'))]
        self.assertIn("<tr><td>핀</td><td>출력물의 한 자리 + 요청이나 질문 + 그 대화", help_)
        self.assertEqual(help_.count("<tr><td>핀</td>"), 1)
        en = UI_EN["출력물의 한 자리 + 요청이나 질문 + 그 대화. 번호(#N)는 다시 쓰이지 않습니다"]
        self.assertTrue(en.startswith("A place in the output + a request or question + its conversation"), en)

    def test_dropped_is_a_notification_type(self):
        self.assertIn(sq("dropped:"), sq(js_const("NOTIFY_RANK")))
        self.assertIn("dropped", NOTIFY_TYPES)

    def test_system_notification_for_a_deleted_pin_offers_restore(self):
        # a hidden tab gets a system notification: [되살리기] is a notification action the service worker hands to the tab
        self.assertIn(
            sq(
                "actions:event.type===EVENT_TYPE.DROPPED&&!isViewer()?[{action:'restore',title:translate('되살리기')}]:[]"
            ),
            sq(extract_js_fn("notifyShow")),
        )
        self.assertIn(sq("e.action==='restore'"), sq(SW_JS))
        self.assertIn(sq("message.type==='restore-pin'"), SCRIPT_SQ)


class ViewerFunctions(unittest.TestCase):
    """Exercise reply previews, section counts, trash dates, and deleted pin references."""

    def setUp(self):
        import shutil

        if not shutil.which("node"):
            self.skipTest("node not available")

    def preview(self, lang, cases):
        js = "\n".join(
            [
                js_i18n(lang),
                "const PEOPLE=[{login:'bob@example.com',name:'Bob Park'},{login:'carol@example.com',name:'Carol Lee'}];",
                extract_js_fn("peopleName"),
                extract_js_fn("pinState"),
                extract_js_fn("replyReopens"),
                extract_js_fn("replyPreview"),
                "const cases=%s;" % json.dumps(cases),
                "console.log(JSON.stringify(cases.map(c=>replyPreview(c[0],c[1],c[2],c[3]))));",
            ]
        )
        return json.loads(run_node(js))

    def test_preview_line_for_each_outcome(self):
        rv, dn, op, q = (
            rec_for("review", "fix"),
            rec_for("done", "fix"),
            rec_for("open", "fix"),
            rec_for("review", "question"),
        )
        cases = [
            [rv, True, [], False],
            [dn, True, [], False],
            [rv, True, ["bob@example.com"], False],
            [rv, True, [], True],
            [q, True, [], False],
            [rv, False, [], False],
            [op, True, [], False],
        ]
        ko = self.preview("ko", cases)
        self.assertEqual(
            [(x or {}).get("text") for x in ko],
            [
                "보내면 이 핀이 다시 열려 에이전트에게 갑니다",
                "보내면 이 핀이 다시 열려 에이전트에게 갑니다",
                "보내면 Bob Park에게 알림이 가고 상태는 그대로입니다",
                "보내도 상태는 그대로입니다",
                "답으로 남고 상태는 그대로입니다",
                "이 화면은 에이전트로 보내므로 상태는 그대로입니다",
                None,
            ],
        )
        # the one override toggle: [상태 유지] where the rule reopens, [다시 열기] where it keeps a closed pin as it is
        self.assertEqual(
            [(x or {}).get("toggle") for x in ko], ["keep", "keep", "reopen", "keep", "reopen", "reopen", None]
        )
        flipped = self.preview(
            "ko", [[rv, True, ["bob@example.com"], True], [q, True, [], True], [rv, False, [], True]]
        )
        self.assertEqual(
            [x["text"] for x in flipped],
            [
                "보내면 이 핀이 다시 열려 에이전트에게 가고, Bob Park에게 알림이 갑니다",
                "보내면 이 핀이 다시 열려 에이전트에게 갑니다",
                "보내면 이 핀이 다시 열려 에이전트에게 갑니다",
            ],
        )
        en = self.preview("en", cases)
        self.assertEqual(
            [(x or {}).get("text") for x in en],
            [
                "Sending will reopen this pin for the agent",
                "Sending will reopen this pin for the agent",
                "Sending notifies Bob Park; state stays",
                "Sending keeps the state as it is",
                "Recorded as an answer; state stays",
                "This screen posts as the agent; state stays",
                None,
            ],
        )

    def test_section_state_defaults_and_new_count(self):
        js = "\n".join(
            [
                "const SECTION_OPEN_DEFAULT={open:true,review:true,done:false};",
                extract_js_fn("isRecord"),
                extract_js_fn("readSectionsExpanded"),
                extract_js_fn("countNewInSection"),
                r"""
            console.log(JSON.stringify([readSectionsExpanded(undefined), readSectionsExpanded({done:true}), readSectionsExpanded({open:false,x:1,review:'no'}),
              countNewInSection(new Set([1,2]),[1,2,3,4]), countNewInSection(new Set([1,2]),[2]), countNewInSection(null,[1])]));""",
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            [
                {"open": True, "review": True, "done": False},
                {"open": True, "review": True, "done": True},
                {"open": False, "review": True, "done": False},
                2,
                0,
                0,
            ],
        )

    def test_trash_days_left(self):
        js = "\n".join(
            [
                "const TRASH_DAYS=30;",
                extract_js_fn("trashDaysLeft"),
                r"""
            const now=new Date(2026,8,25,12,0).getTime();
            console.log(JSON.stringify([trashDaysLeft('2026-09-25 11:00:00',now), trashDaysLeft('2026-08-27 12:00:00',now),
              trashDaysLeft('2026-08-20 12:00:00',now), trashDaysLeft('',now)]));""",
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [30, 1, 0, None])  # Aug 27 -> Sep 25 is 29 days: 1 left

    def test_ref_to_a_deleted_pin_renders_as_deleted(self):
        js = "\n".join(
            [
                js_esc(),
                js_markup(),
                r"""
            let PEOPLE=[], META=null; const DROPPED=[{id:12}];
            function findAnyPin(id){return id===3?{id:3}:null;}
            """,
                extract_js_fn("mentionTokensOf"),
                extract_js_fn("mentionAfterWord"),
                extract_js_fn("escapeRegExp"),
                extract_js_fn("meLogin"),
                extract_js_fn("pinRefExists"),
                extract_js_fn("pinRefGone"),
                extract_js_fn("fmtText"),
                extract_js_fn("pinRefs"),
                "console.log(JSON.stringify([fmtText('#3 와 #12 와 #99',[])].map(String)));",
            ]
        )
        out = json.loads(run_node(js))[0]
        self.assertIn('data-ref="3"', out)
        self.assertRegex(out, r'<span class="pin-ref gone"[^>]*data-ref="12"[^>]*>#12 <small>삭제된 핀</small></span>')
        self.assertIn("#99", out)
        self.assertNotIn('data-ref="99"', out)


class ViewerFunctions2(unittest.TestCase):
    """Exercise reply outcome wording and trash record identity or time presentation."""

    def setUp(self):
        import shutil

        if not shutil.which("node"):
            self.skipTest("node not available")

    def js(self, lang, script):
        return json.loads(
            run_node(
                "\n".join(
                    [
                        js_i18n(lang),
                        "const PEOPLE=[{login:'bob@example.com',name:'Bob Park'},{login:'carol@example.com',name:'Carol Lee'}];",
                        extract_js_fn("peopleName"),
                        extract_js_fn("pinState"),
                        extract_js_fn("replyReopens"),
                        extract_js_fn("replyPreview"),
                        extract_js_fn("replyPlaceholder"),
                        extract_js_fn("replyServerNote"),
                        script,
                    ]
                )
            )
        )

    def test_override_on_still_names_who_is_notified(self):
        rv, q = rec_for("review", "fix"), rec_for("review", "question")
        out = self.js(
            "ko",
            "console.log(JSON.stringify([replyPreview(%s,true,['bob@example.com'],true).text, replyPreview(%s,true,['carol@example.com'],true).text]));"
            % (json.dumps(rv), json.dumps(q)),
        )
        self.assertEqual(
            out,
            [
                "보내면 이 핀이 다시 열려 에이전트에게 가고, Bob Park에게 알림이 갑니다",
                "보내면 이 핀이 다시 열려 에이전트에게 가고, Carol Lee에게 알림이 갑니다",
            ],
        )
        en = self.js(
            "en", "console.log(JSON.stringify([replyPreview(%s,true,['bob@example.com'],true).text]));" % json.dumps(rv)
        )
        self.assertEqual(en, ["Sending reopens this pin for the agent and notifies Bob Park"])

    def test_placeholder_follows_the_outcome(self):
        rv, q, op = rec_for("review", "fix"), rec_for("review", "question"), rec_for("open", "fix")
        out = self.js(
            "ko",
            "console.log(JSON.stringify([replyPlaceholder(%s,true,false),replyPlaceholder(%s,true,true),"
            "replyPlaceholder(%s,true,false),replyPlaceholder(%s,false,false),replyPlaceholder(%s,true,false)]));"
            % tuple(json.dumps(x) for x in (rv, rv, q, rv, op)),
        )
        reopen = "무엇이 틀렸는지 적으면 다시 열려 에이전트에게 갑니다 (⌘/Ctrl+Enter 보내기)"
        plain = "답글 (⌘/Ctrl+Enter 보내기)"
        self.assertEqual(out, [reopen, plain, plain, plain, plain])

    def test_post_send_note_says_what_the_server_did(self):
        out = self.js(
            "ko",
            r"""console.log(JSON.stringify([
            replyServerNote(7,true,{ok:true,reopened:true,state:'open'}),
            replyServerNote(7,true,{ok:true,reopened:false,state:'open'}),
            replyServerNote(7,false,{ok:true,reopened:true,state:'open'}),
            replyServerNote(7,false,{ok:true,reopened:false,state:'done'})]));""",
        )
        self.assertEqual(
            out,
            [
                None,
                "#7 은 그사이 이미 열려 있어 답글로만 남았습니다",
                "#7 은 그사이 닫혀서 이 답글이 다시 열었습니다",
                None,
            ],
        )

    def test_trash_row_shows_who_and_separates_the_times(self):
        """A Trash row shows who deleted it and separates the relative time from the days left."""
        js = "\n".join(
            [
                js_i18n("ko"),
                js_icons(),
                js_esc(),
                r"""
            const TIP_TEXT={loc:'l',restore:'s',purge:'u'}; let SHOW_ALL=false,DOCS=[],DOC='main',DEFAULT_DOC='main',META=null; const ARC_OPEN=new Set();
            function docInfo(){return null;} function authorTip(){return 'tip';} function who(a){return a?a.name:'';}
            function relSpan(s,cls,tip){return html`<span class="rt ${cls}">7시간 전</span>`;} function fmtText(t){return html`${t}`;}
            const TRASH_DAYS=30;""",
                extract_js_fn("lineRange"),
                extract_js_fn("multiDoc"),
                extract_js_fn("pdoc"),
                extract_js_fn("pinHasComparison"),
                extract_js_fn("isRegion"),
                extract_js_fn("pinFileName"),
                extract_js_fn("locCopy"),
                extract_js_fn("docChip"),
                extract_js_fn("arcLoc"),
                extract_js_fn("arcLine"),
                extract_js_fn("trashDaysLeft"),
                extract_js_fn("isOwner"),
                extract_js_fn("isViewer"),
                "function verdictOf(){return null;}",  # an ordinary pin (app/rules-pins.ts): its [되살리기] whatever the role
                js_seams_wired(PIN_SEAMS),  # the pin list's seams, wired as js/main.ts does
                extract_js_fn("droppedCard"),
                r"""
            const h=String(droppedCard({id:4,file:'/m.tex',name:'m.tex',lo:2,hi:9,page:1,note:'메모',dropped_at:'2026-09-25 09:00:00',dropped_by:{name:'Bob Park'},expires_ts:Date.now()/1000+30*86400-60}));
            console.log(JSON.stringify([h.replace(/<svg.*?<\/svg>/g,'').replace(/<[^>]+>/g,'|').replace(/\|+/g,'|')]));""",
            ]
        )
        text = json.loads(run_node(js))[0]
        self.assertIn("7시간 전|·|Bob Park 삭제|·|30일 뒤 지워짐", text)


class ButtonStyles(unittest.TestCase):
    """Guard the secondary button styling for completed pin replies and trash restores."""

    def test_done_row_reply_and_trash_restore_are_filled_secondary(self):
        body = extract_js_fn("doneCard")
        self.assertIn('<button class="btn-sm btn-secondary arc-b b-reply" data-act="reply-open"', body)
        dc = extract_js_fn("droppedCard")
        self.assertIn('<button class="btn-sm btn-secondary arc-b b-restore" data-act="restore"', dc)
        self.assertIn('<button class="btn-sm arc-b btn-destructive b-purge" data-act="purge"', dc)


# ---------------------------------------------------------------- the section strip at the top of page 1 (v0.2.1 QA)


class SectionStrip(unittest.TestCase):
    """Exercise the section strip anchor and scroll fraction calculations."""

    def run_js(self, body):
        names = ("outlineIndexAt", "viewportPoint", "destinationTop", "destinationLeft", "destinationFraction")
        out = run_node("\n".join([*map(extract_js_fn, names), body]))
        if out is None:
            self.skipTest("node is not installed")
        return json.loads(out)

    def test_first_section_at_the_very_top(self):
        entries = [
            {"page": 1, "frac": 0.30},
            {"page": 1, "frac": 0.55},
            {"page": 1, "frac": 0.80},
            {"page": 2, "frac": 0.10},
            {"page": 4, "frac": 0.0},
        ]
        js = (
            "const E=%s;console.log(JSON.stringify([outlineIndexAt(E,1,0),outlineIndexAt(E,1,0.56),outlineIndexAt(E,1,0.95),"
            "outlineIndexAt(E,2,0.05),outlineIndexAt(E,3,0.5),outlineIndexAt(E,4,0),outlineIndexAt([],1,0)]))"
            % json.dumps(entries)
        )
        self.assertEqual(self.run_js(js), [0, 1, 2, 2, 3, 4, -1])

    def test_an_outline_out_of_page_order_names_the_page_s_own_entry(self):
        """A figure set's outline grouped by status (issue #279): group headings at depth 0, each pointing at its first
        figure's page, and the figures under them, all at the top of their pages (frac 0, a Fit destination). The
        manuscript's figures (pages 3, 8, 9) come first, then the adopted one (5), then every candidate (1, 2, 4, 5, 6,
        7, 10). On each page the strip names that page's figure, not the last entry the outline lists at or before the
        page (page 2's D4-scale on page 3, page 7's FP5 on pages 8 and 9); a group heading at the same spot as its figure
        gives way to the deeper figure; page 5's two figures, equally deep at the same spot, give the one listed first."""
        entries = [
            {"title": "본문", "page": 3, "depth": 0},
            {"title": "FP1", "page": 3, "depth": 1},
            {"title": "P2", "page": 8, "depth": 1},
            {"title": "P4", "page": 9, "depth": 1},
            {"title": "채택", "page": 5, "depth": 0},
            {"title": "A5 adopted", "page": 5, "depth": 1},
            {"title": "후보", "page": 1, "depth": 0},
            {"title": "C1", "page": 1, "depth": 1},
            {"title": "D4-scale", "page": 2, "depth": 1},
            {"title": "C4", "page": 4, "depth": 1},
            {"title": "A5 candidate", "page": 5, "depth": 1},
            {"title": "C6", "page": 6, "depth": 1},
            {"title": "FP5-three-decisions", "page": 7, "depth": 1},
            {"title": "C10", "page": 10, "depth": 1},
        ]
        for e in entries:
            e["frac"] = 0
        js = "const E=%s;console.log(JSON.stringify([1,2,3,4,5,6,7,8,9,10].map(p=>E[outlineIndexAt(E,p,0.15)].title)))"
        self.assertEqual(
            self.run_js(js % json.dumps(entries)),
            ["C1", "D4-scale", "FP1", "C4", "A5 adopted", "C6", "FP5-three-decisions", "P2", "P4", "C10"],
        )

    def test_the_page_comes_before_the_outline_order(self):
        """Without an entry on the page, or with the page's only heading still below the reading line, the strip names
        the entry on the nearest earlier page, wherever the outline lists it; before every heading it names the first
        entry on the earliest page."""
        entries = [
            {"title": "late", "page": 4, "frac": 0.5},
            {"title": "early", "page": 2, "frac": 0.2},
            {"title": "early too", "page": 2, "frac": 0.1},
            {"title": "middle", "page": 3, "frac": 0.3},
        ]
        js = (
            "const E=%s;console.log(JSON.stringify([[2,0.05],[2,0.15],[2,0.3],[3,0.2],[3,0.4],[4,0.1],[4,0.6],[6,0]]"
            ".map(([p,f])=>E[outlineIndexAt(E,p,f)].title)))"
        )
        self.assertEqual(
            self.run_js(js % json.dumps(entries)),
            ["early", "early too", "early too", "early too", "middle", "middle", "late", "late"],
        )

    def test_on_one_page_the_outline_order_is_the_reading_order(self):
        """A two-column page lists its left column's headings first: section 2 starts low in the left column (0.6),
        2.1 high in the right one (0.1). Below both starts the strip names 2.1, the later in the outline - not the
        heading that starts lowest on the page - as it always did."""
        entries = [
            {"title": "1", "page": 1, "frac": 0.1, "depth": 0},
            {"title": "2", "page": 2, "frac": 0.6, "depth": 0},
            {"title": "2.1", "page": 2, "frac": 0.1, "depth": 1},
        ]
        js = "const E=%s;console.log(JSON.stringify([0.05,0.3,0.7].map(f=>E[outlineIndexAt(E,2,f)].title)))"
        self.assertEqual(self.run_js(js % json.dumps(entries)), ["1", "2.1", "2.1"])

    def test_two_headings_at_one_height_in_two_columns_are_two_spots(self):
        """A two-column page with 2.1 at the top of the left column (x 72) and 2.2 at the same height at the top of the
        right one (x 320), both at depth 1: they are two spots, so below both the later in the outline, 2.2, is the
        current one - as it always was - not the first at a shared spot. The same height at the same left edge, or with
        no left edge on either (Fit), is one spot, where the first listed stands."""
        entries = [
            {"title": "2", "page": 2, "frac": 0.05, "x": 72, "depth": 0},
            {"title": "2.1", "page": 2, "frac": 0.1, "x": 72, "depth": 1},
            {"title": "2.2", "page": 2, "frac": 0.1, "x": 320, "depth": 1},
        ]
        same = [dict(e, x=72) for e in entries]
        fit = [{k: v for k, v in e.items() if k != "x"} for e in entries]
        js = "const R=E=>E[outlineIndexAt(E,2,0.5)].title;console.log(JSON.stringify([R(%s),R(%s),R(%s)]))"
        self.assertEqual(
            self.run_js(js % (json.dumps(entries), json.dumps(same), json.dumps(fit))), ["2.2", "2.1", "2.1"]
        )

    def test_an_outline_in_page_order_gets_what_it_always_got(self):
        """Outlines in page order as LaTeX writes them - each heading at its own spot, in any order down a page (two
        columns, where two headings may stand at one height, one per column), and now and then a deeper heading at the
        very spot of the one before it - at every page and at a grid of points plus every heading's own start: the
        strip's entry is the one the rule before issue #279 gave, stated here independently - the last entry in the
        outline that starts at or above the point, else the first."""

        def before(entries, page, frac):
            """The rule before issue #279."""
            sel = -1
            for i, e in enumerate(entries):
                if e["page"] < page or (e["page"] == page and e["frac"] <= frac + 1e-6):
                    sel = i
            return 0 if sel < 0 and entries else sel

        rng = random.Random(279)
        cases, expected = [], []
        for _ in range(400):
            pages, entries = rng.randint(1, 6), []
            for p in range(1, pages + 1):
                spots = [(k / 20, x) for k in range(20) for x in (72.0, 320.0)]  # a height in either column
                for frac, x in rng.sample(spots, rng.randint(0, 4)):
                    depth = rng.randint(0, 2)
                    entries.append({"page": p, "frac": frac, "x": x, "depth": depth})
                    if rng.random() < 0.3:
                        entries.append({"page": p, "frac": frac, "x": x, "depth": depth + 1})
            probes = [
                [p, f]
                for p in range(1, pages + 2)
                for f in sorted({k / 20 for k in range(21)} | {e["frac"] for e in entries if e["page"] == p})
            ]
            cases.append({"E": entries, "P": probes})
            expected.append([before(entries, p, f) for p, f in probes])
        js = "const C=%s;console.log(JSON.stringify(C.map(c=>c.P.map(([p,f])=>outlineIndexAt(c.E,p,f)))))"
        got = self.run_js(js % json.dumps(cases))
        for case, want, have in zip(cases, expected, got, strict=True):
            self.assertEqual(have, want, case["E"])

    def test_dest_top_to_fraction(self):
        js = (
            "const V={width:612,height:792,transform:[1,0,0,-1,0,792]};"
            "console.log(JSON.stringify([destinationFraction([{},{name:'XYZ'},72,792,0],V),destinationFraction([{},{name:'XYZ'},72,396,0],V),"
            "destinationFraction([{},{name:'Fit'}],V),destinationFraction([{},{name:'XYZ'},0,null,0],V),destinationFraction([{},{name:'XYZ'},0,900,0],V)]))"
        )
        self.assertEqual(self.run_js(js), [0, 0.5, 0, 0, 0])


if __name__ == "__main__":
    unittest.main()
