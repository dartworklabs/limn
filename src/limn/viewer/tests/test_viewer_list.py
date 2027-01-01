"""Execute viewer pin-list decisions and document-scoped request ordering under Node."""

import json
import shutil
import unittest

from helpers import (
    JS_OFFLINE_STUBS,
    JS_UPDATE_STUBS,
    extract_js_fn,
    js_esc,
    js_load_pins,
    js_markup,
    js_seams_wired,
    run_node,
)

DOCUMENT_SEAMS = "documents/state-seams.ts"


# The start's first read of a document (js/main.ts) and what it asks of the modules it imports.
JS_FIRST_META = "\n".join(
    [
        extract_js_fn("readFirstMeta"),
        extract_js_fn("openFirstDocument"),
        extract_js_fn("isApiError"),
        "const FIRST_META_SOURCE='first-meta',FIRST_META_AGAIN_MS=5000;",
        "function sourceOk(){}",
    ]
)


class PinListLoading(unittest.TestCase):
    """Pin list refreshes keep document partitions and ignore superseded responses."""

    def setUp(self):
        """Require Node to execute the viewer's actual JavaScript source."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_partition_keeps_legacy_pins_in_default_document(self):
        """One pure decision assigns every pin state and scopes legacy records to the default document."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                """
                const rows=[{id:1},{id:2,done:true,review:true},{id:3,done:true,doc:'other'},
                            {id:4,doc:'other',state:'open'}];
                const r=derivePinLists(rows,'main','main');
                console.log(JSON.stringify([r.openAll.map(p=>p.id),r.reviewAll.map(p=>p.id),
                  r.doneAll.map(p=>p.id),r.openHere.map(p=>p.id),r.doneHere.map(p=>p.id)]));
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [[1, 4], [2], [3], [1], []])

    def test_a_confirm_waiting_for_its_undo_stays_out_of_the_review_list(self):
        """A pin whose [확인] waits for its undo (CONFIRMING) is left out of every snapshot's review list, so a poll
        in those six seconds does not bring its card back; the other lists are as they were."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                """
                const rows=[{id:1},{id:2,done:true,review:true},{id:5,done:true,review:true},{id:3,done:true}];
                const r=derivePinLists(rows,'main','main',new Set([2]));
                console.log(JSON.stringify([r.openAll.map(p=>p.id),r.reviewAll.map(p=>p.id),r.doneAll.map(p=>p.id)]));
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [[1], [5], [3]])

    def test_newer_refresh_wins_when_older_trash_request_finishes_last(self):
        """An older response never restores stale rows or says stale transitions after a newer refresh."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                JS_UPDATE_STUBS + extract_js_fn("applyPinLists"),
                js_load_pins(),
                extract_js_fn("setSectionSeen"),
                extract_js_fn("endpointUrl"),
                """
                let DOC='main',DEFAULT_DOC='main',OPEN_ALL=[],REVIEW_ALL=[],DONE_ALL=[],PINS=[],DONE=[],DROPPED=[];
                let REPLY=null,COMPOSE={current:null},PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null; const CONFIRMING=new Set(),CONFIRMING_PIN=new Map(),DELETING=new Map(); const EDITOR={current:null,saving:false};
                const SECTION_SEEN={open:null,review:null,done:null},calls=[],reads=[],said=[];
                let firstTrash;
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
                  if(url==='/api/pins?all=1')return Promise.resolve({data:reads.shift()});
                  if(url==='/api/pins/dropped'){
                    if(!firstTrash)return new Promise(resolve=>{firstTrash=resolve;});
                    return Promise.resolve({data:{dropped:[]}});
                  }
                  throw Error(url);
                }
                function loadPeople(){} function pdoc(p){return p.doc||DEFAULT_DOC;}
                function notePinChanges(prev,rows){calls.push(['diff',prev.map(p=>p.id),rows.map(p=>p.id)]);}
                function noteReviewChanges(prev,rows){calls.push(['review',prev.map(p=>p.id),rows.map(p=>p.id)]);}
                function lineNote(msg){said.push(msg);} function translateTemplate(s){return s;}
                function drawPins(){calls.push(['draw',OPEN_ALL.map(p=>p.id)]);}
                function marks(){} function drawDocTabs(){} function docTitle(){}
                function recomputeOverlap(){} function renderOverlapBanner(){} function parkReply(){} function gotoReview(){}
                reads.push([{id:1}], [{id:2}]);
                const old=loadPins();
                setImmediate(async()=>{
                  const newest=loadPins(); await newest;
                  firstTrash({data:{dropped:[{id:99}]}}); await old;
                  console.log(JSON.stringify({open:OPEN_ALL.map(p=>p.id),dropped:DROPPED.map(p=>p.id),calls,said}));
                });
                """,
            ]
        )
        result = json.loads(run_node(js))
        self.assertEqual(result["open"], [2])
        self.assertEqual(result["dropped"], [])
        self.assertEqual(result["calls"], [["diff", [], [2]], ["review", [], [2]], ["draw", [2]]])
        self.assertEqual(result["said"], [])

    def test_old_pin_response_does_not_fetch_trash_after_newer_refresh(self):
        """A late pin-list response stops before people, Trash, transition notices, or rendering effects."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                JS_UPDATE_STUBS + extract_js_fn("applyPinLists"),
                js_load_pins(),
                extract_js_fn("setSectionSeen"),
                extract_js_fn("endpointUrl"),
                """
                let DOC='main',DEFAULT_DOC='main',OPEN_ALL=[],REVIEW_ALL=[],DONE_ALL=[],PINS=[],DONE=[],DROPPED=[];
                let REPLY=null,COMPOSE={current:null},PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null; const CONFIRMING=new Set(),CONFIRMING_PIN=new Map(),DELETING=new Map(); const EDITOR={current:null,saving:false};
                const SECTION_SEEN={open:null,review:null,done:null},calls=[];
                let firstPins,pinReads=0,trashReads=0,peopleReads=0;
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
                  if(url==='/api/pins?all=1'){
                    pinReads++;
                    return pinReads===1 ? new Promise(resolve=>{firstPins=resolve;})
                      : Promise.resolve({data:[{id:2}]});
                  }
                  if(url==='/api/pins/dropped'){
                    trashReads++;
                    return Promise.resolve({data:{dropped:[]}});
                  }
                  throw Error(url);
                }
                function loadPeople(){peopleReads++;}
                function notePinChanges(prev,rows){calls.push(['diff',rows.map(p=>p.id)]);}
                function noteReviewChanges(prev,rows){calls.push(['review',rows.map(p=>p.id)]);}
                function drawPins(){calls.push(['draw',OPEN_ALL.map(p=>p.id)]);}
                function marks(){} function drawDocTabs(){} function docTitle(){}
                function recomputeOverlap(){} function renderOverlapBanner(){} function parkReply(){} function gotoReview(){}
                const old=loadPins(),newest=loadPins();
                (async()=>{
                  await newest;
                  firstPins({data:[{id:1}]}); await old;
                  console.log(JSON.stringify({open:OPEN_ALL.map(p=>p.id),peopleReads,trashReads,calls}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {
                "open": [2],
                "peopleReads": 1,
                "trashReads": 1,
                "calls": [["diff", [2]], ["review", [2]], ["draw", [2]]],
            },
        )

    # The served loadPins with a stubbed network and screen. Every pin read waits on the server until the scenario answers
    # it (answer(i, id): read i, in the order asked, gets one pin) or fails it (fail(i)); the Trash answers at once.
    PINS_HARNESS = """
        let DOC='main',SWITCHSEQ=0,DEFAULT_DOC='main',OPEN_ALL=[],REVIEW_ALL=[],DONE_ALL=[],PINS=[],DONE=[],DROPPED=[];
        let REPLY=null,COMPOSE={current:null},PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null; const CONFIRMING=new Set(),CONFIRMING_PIN=new Map(),DELETING=new Map(); const EDITOR={current:null,saving:false};
        const MENTION_ONLY=false,SECTION_SEEN={open:null,review:null,done:null},SECTION_OPEN={done:false},OPEN_CARDS=new Set(),drawn=[],pending=[];
        let jumps=0,cachedTrash;
        let trashData={dropped:[]};
        function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
          if(url==='/api/pins?all=1')return new Promise((resolve,reject)=>pending.push({resolve,reject}));
          if(url==='/api/pins/dropped')return Promise.resolve({data:trashData,cached:cachedTrash});
          throw Error(url);
        }
        const answer=(i,id,cached)=>pending[i].resolve({data:[{id}],cached}),fail=i=>pending[i].reject(Error('offline'));
        const open=()=>OPEN_ALL.map(p=>p.id);
        function loadPeople(){} function pdoc(p){return p.doc||DEFAULT_DOC;}
        function notePinChanges(){} function noteReviewChanges(){}
        function drawPins(){drawn.push(open());}
        function marks(){} function drawDocTabs(){} function docTitle(){}
        function recomputeOverlap(){} function renderOverlapBanner(){} function parkReply(){} function gotoReview(){}
        function docInfo(){return true;} function isViewer(){return false;} function restorePin(){} function openTrash(){}
        function findAnyPin(id){return OPEN_ALL.concat(REVIEW_ALL,DONE_ALL).find(p=>p.id===id)||null;}
        function setSide(){} function jumpPin(){jumps++;} function jumpToCard(){} function requestAnimationFrame(){}
        """

    def _pins_run(self, scenario, *functions):
        """Run scenario (an async body that prints JSON) against the served pinState, derivePinLists, applyPinLists,
        loadPins and loadPinsNow, and the named functions besides, under PINS_HARNESS; return what it prints, parsed."""
        names = (
            "endpointUrl", "pinState", "derivePinLists", "applyPinLists", "loadPinsNow", "setSectionSeen",
            *functions,
        )  # fmt: skip
        body = "(async()=>{%s})();" % scenario
        return json.loads(
            run_node(
                "\n".join(
                    [JS_UPDATE_STUBS, js_load_pins(), *(extract_js_fn(n) for n in names), self.PINS_HARNESS, body]
                )
            )
        )

    def test_reading_now_answers_whether_the_list_shows_a_snapshot_asked_since_the_call(self):
        """loadPinsNow resolves true when its own read applied or a newer read that overtook it did, and false when its
        read failed with nothing newer applied - also when an older read, asked before the call, applied while it waited.
        loadPins itself stays false when overtaken: the light poll reads that revision again."""
        cases = {
            "its own read applies": (
                "const now=loadPinsNow(); answer(0,1); console.log(JSON.stringify({now:await now,open:open()}));",
                {"now": True, "open": [1]},
            ),
            "a newer read overtakes it": (
                """const now=loadPinsNow(),newer=loadPins(); answer(1,2); const n=await newer; answer(0,1);
                   console.log(JSON.stringify({now:await now,newer:n,open:open()}));""",
                {"now": True, "newer": True, "open": [2]},
            ),
            "its read fails while an older one applies": (
                """const old=loadPins(),now=loadPinsNow(); answer(0,1); await old; fail(1);
                   console.log(JSON.stringify({now:await now,open:open()}));""",
                {"now": False, "open": [1]},
            ),
            "loadPins, overtaken": (
                """const old=loadPins(),newer=loadPins(); answer(1,2); await newer; answer(0,1);
                   console.log(JSON.stringify({older:await old,open:open()}));""",
                {"older": False, "open": [2]},
            ),
        }
        for name, (scenario, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._pins_run(scenario), expected)

    def test_only_the_latest_pair_of_server_answers_can_confirm_a_write(self):
        """A newer cached half can replace a server snapshot on screen but cannot confirm a write until both refresh."""
        scenario = """
            const results=[];
            for (const cached of ['active','trash',null]) {
              const i=pending.length, check=loadServerPins(), poll=loadPins();
              answer(i+1,1); await poll;
              const latest=loadPins();
              cachedTrash=cached==='trash' || undefined;
              answer(i+2,2,cached==='active' || undefined); await latest;
              cachedTrash=undefined;
              answer(i,0);
              results.push([await check, open(), serverActivePinIds() ? [...serverActivePinIds()] : null]);
            }
            console.log(JSON.stringify(results));
            """
        self.assertEqual(
            self._pins_run(scenario, "loadServerPins", "serverPinsCurrent", "serverActivePinIds"),
            [[False, [2], None], [False, [2], None], [True, [2], [2]]],
        )

    def test_server_membership_includes_review_rows_hidden_during_a_refresh(self):
        """Pending confirmation hides a card when building the list, without resolving a split server response."""
        scenario = """
            CONFIRMING.add(8);
            trashData={dropped:[{id:8,rev:1}]};
            const read=loadPins();
            pending[0].resolve({data:[{id:8,done:true,review:true,rev:1}]});
            await read;
            console.log(JSON.stringify([REVIEW_ALL, DROPPED.map(pin=>pin.id), [...serverActivePinIds()]]));
            """
        self.assertEqual(self._pins_run(scenario, "serverActivePinIds"), [[], [8], [8]])

    def test_malformed_pin_lists_cannot_confirm_a_write_or_replace_the_applied_pair(self):
        """Malformed active or Trash bodies must fail without throwing, redrawing, or changing server evidence."""
        scenario = """
            trashData={dropped:[{id:9}]};
            const first=loadPins(); answer(0,1); await first;
            const rejected=[null,{},'[]',[null],[{}],[{id:2},false],[{id:'2'}]];
            const pairs=[
              ...rejected.map(rows=>[rows,{dropped:[]}]),
              ...[null,{},[],...rejected.map(dropped=>({dropped}))].map(body=>[[{id:2}],body])
            ];
            const results=[];
            for(const [rows,body] of pairs){
              trashData=body;
              const refresh=loadServerPins();
              pending.at(-1).resolve({data:rows});
              const result=await refresh.catch(error=>error.message);
              if(result!==false)results.push({rows,body,result});
            }
            console.log(JSON.stringify({results,open:open(),dropped:DROPPED.map(p=>p.id),
              drawn,applied:PINS_APPLIED_SEQ,server:[...serverActivePinIds()]}));
            """
        self.assertEqual(
            self._pins_run(scenario, "loadServerPins", "serverPinsCurrent", "serverActivePinIds"),
            {"results": [], "open": [1], "dropped": [9], "drawn": [[1]], "applied": 1, "server": [1]},
        )

    def test_an_invalid_newer_read_cannot_overtake_an_earlier_verification(self):
        """A truncated poll does not turn an old displayed list into proof or suppress the pending server answer."""
        scenario = """
            const first=loadPins(); answer(0,1); await first;
            const verify=loadServerPins(), poll=loadPins();
            pending[2].resolve({data:null});
            const newer=await poll.catch(error=>error.message);
            trashData={dropped:[{id:1,rev:0}]};
            pending[1].resolve({data:[]});
            console.log(JSON.stringify([newer, await verify, open(), DROPPED.map(pin=>pin.id), drawn]));
            """
        self.assertEqual(
            self._pins_run(scenario, "loadServerPins", "serverPinsCurrent"),
            [False, True, [], [1], [[1], []]],
        )

    def test_a_pin_link_opens_its_card_when_a_newer_read_overtakes_its_own(self):
        """A notification's pin link reads the list again before it opens the pin's card. When a light poll's read, asked
        after the link's, applies first, the link's own read is overtaken - and the list it waited for is there: the card
        opens and the PDF goes to the pin. Before, the link took the overtaken read for a failed one and did nothing."""
        scenario = """
            const link=openPinFromLink('main',7,false);   // its read waits on the server
            const poll=loadPins(); answer(1,7);           // the poll's read, asked after it, is answered first
            const applied=await poll; answer(0,7); await link;
            console.log(JSON.stringify({applied,opened:[...OPEN_CARDS],jumps,drawn}));
            """
        self.assertEqual(
            self._pins_run(scenario, "openPinFromLink"),
            {"applied": True, "opened": [7], "jumps": 1, "drawn": [[7], [7]]},
        )

    def test_failed_newer_poll_keeps_older_success_and_retries_revision(self):
        """A failed newer pin fetch cannot discard an older success or mark its meta revision as loaded."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                JS_UPDATE_STUBS + extract_js_fn("applyPinLists"),
                js_load_pins(),
                extract_js_fn("setSectionSeen"),
                extract_js_fn("endpointUrl"),
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC='main',SWITCHSEQ=0,DEFAULT_DOC='main',OPEN_ALL=[{id:0}],REVIEW_ALL=[],DONE_ALL=[],PINS=OPEN_ALL,DONE=[],DROPPED=[];
                let REPLY=null,COMPOSE={current:null},PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null; const CONFIRMING=new Set(),CONFIRMING_PIN=new Map(),DELETING=new Map(); const EDITOR={current:null,saving:false};
                let LAST_PINS_REVISION='old',LAST_SRC_MTIME='old-src',POLL_FAILS=0; const BUILD={lastSeq:0,timer:null};
                const SECTION_SEEN={open:new Set(),review:new Set(),done:new Set()},drawn=[];
                const document={hidden:false};
                let pinReads=0,firstTrash;
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
                  if(url==='/api/pins?all=1'){
                    pinReads++;
                    return pinReads===1 ? Promise.resolve({data:[{id:1}]})
                      : Promise.reject(Error('offline'));
                  }
                  if(url==='/api/pins/dropped')return new Promise(resolve=>{firstTrash=resolve;});
                  if(url==='/api/meta?light=1&nopages=1')return Promise.resolve({data:{pins_rev:'new',src_sig:'new-src',build_seq:0}});
                  throw Error(url);
                }
                function withDocQuery(url){return url;} function notifyQuery(){return '';}
                function notifyHandle(){} function updateStaleBadge(){} function updateSyncBadge(){}
                function noteOtherDocs(){} function loadPeople(){} function pollBuild(){}
                function $(sel){return {hidden:true};}
                function notePinChanges(){} function noteReviewChanges(){}
                function drawPins(){drawn.push(OPEN_ALL.map(p=>p.id));}
                function marks(){} function drawDocTabs(){} function docTitle(){}
                function recomputeOverlap(){} function renderOverlapBanner(){} function parkReply(){} function gotoReview(){}
                const old=loadPins();
                setImmediate(async()=>{
                  await pollLightOnce();
                  firstTrash({data:{dropped:[]}}); await old;
                  console.log(JSON.stringify({open:OPEN_ALL.map(p=>p.id),rev:LAST_PINS_REVISION,
                    src:LAST_SRC_MTIME,drawn}));
                });
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"open": [1], "rev": None, "src": "old-src", "drawn": [[1]]},
        )

    def test_failed_trash_read_preserves_snapshot_and_retries_revision(self):
        """A partial pin refresh keeps the old coherent view and retries the same meta revision."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                JS_UPDATE_STUBS + extract_js_fn("applyPinLists"),
                js_load_pins(),
                extract_js_fn("setSectionSeen"),
                extract_js_fn("endpointUrl"),
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC='main',SWITCHSEQ=0,DEFAULT_DOC='main',OPEN_ALL=[{id:1}],REVIEW_ALL=[],DONE_ALL=[],PINS=OPEN_ALL,DONE=[],DROPPED=[{id:9}];
                let REPLY=null,COMPOSE={current:null},PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null; const CONFIRMING=new Set(),CONFIRMING_PIN=new Map(),DELETING=new Map(); const EDITOR={current:null,saving:false};
                let LAST_PINS_REVISION='old',LAST_SRC_MTIME='old-src',POLL_FAILS=0; const BUILD={lastSeq:0,timer:null};
                const SECTION_SEEN={open:new Set(),review:new Set(),done:new Set()},drawn=[];
                const document={hidden:false};let pinReads=0,trashReads=0;
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
                  if(url==='/api/meta?light=1&nopages=1')return Promise.resolve({data:{pins_rev:'new',src_sig:'new-src',build_seq:0}});
                  if(url==='/api/pins?all=1'){pinReads++;return Promise.resolve({data:[{id:2}]});}
                  if(url==='/api/pins/dropped'){
                    trashReads++;
                    return trashReads===1?Promise.reject(Error('temporary')):Promise.resolve({data:{dropped:[{id:10}]}});
                  }
                  throw Error(url);
                }
                function withDocQuery(url){return url;} function notifyQuery(){return '';}
                function notifyHandle(){} function updateStaleBadge(){} function updateSyncBadge(){}
                function noteOtherDocs(){} function loadPeople(){} function pollBuild(){}
                function $(sel){return {hidden:true};}
                function notePinChanges(){} function noteReviewChanges(){}
                function drawPins(){drawn.push(OPEN_ALL.map(p=>p.id));}
                function marks(){} function drawDocTabs(){} function docTitle(){}
                function recomputeOverlap(){} function renderOverlapBanner(){} function parkReply(){} function gotoReview(){}
                (async()=>{
                  await pollLightOnce();
                  const first={open:OPEN_ALL.map(p=>p.id),dropped:DROPPED.map(p=>p.id),
                    rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME,drawn:drawn.slice()};
                  await pollLightOnce();
                  console.log(JSON.stringify({first,after:{open:OPEN_ALL.map(p=>p.id),
                    dropped:DROPPED.map(p=>p.id),rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME,
                    drawn},pinReads,trashReads}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {
                "first": {"open": [1], "dropped": [9], "rev": None, "src": "old-src", "drawn": []},
                "after": {"open": [2], "dropped": [10], "rev": "new", "src": "new-src", "drawn": [[2]]},
                "pinReads": 2,
                "trashReads": 2,
            },
        )

    def test_failed_boot_pin_read_is_retried_by_first_light_poll(self):
        """A failed first pin fetch leaves no revision baseline, so the next light poll loads the missing rows."""
        js = "\n".join(
            [
                extract_js_fn("pinState"),
                extract_js_fn("derivePinLists"),
                JS_UPDATE_STUBS + extract_js_fn("applyPinLists"),
                js_load_pins(),
                extract_js_fn("setSectionSeen"),
                extract_js_fn("endpointUrl"),
                js_esc(),
                js_markup(),
                JS_OFFLINE_STUBS,
                extract_js_fn("takeLanguageMenu"),
                JS_FIRST_META,
                extract_js_fn("boot"),
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC=null,SWITCHSEQ=0,META=null,DEFAULT_DOC='main',OPEN_ALL=[],REVIEW_ALL=[],DONE_ALL=[],PINS=[],DONE=[],DROPPED=[];
                let REPLY=null,COMPOSE={current:null},PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null; const CONFIRMING=new Set(),CONFIRMING_PIN=new Map(),DELETING=new Map(); const EDITOR={current:null,saving:false};
                let LAST_PINS_REVISION=null,LAST_SRC_MTIME=null,POLL_FAILS=0; const BUILD={lastSeq:null,timer:null};
                const META_BY=new Map(),VIEW_BY=new Map(),DOC_SEQ=new Map();
                const SECTION_SEEN={open:null,review:null,done:null},COARSE_POINTER_QUERY={matches:false};
                const document={hidden:false};
                function isMarkdownDoc(){return false;}   // the document has pages (documents/state.ts)
                let pinReads=0;
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
                  if(url==='/api/meta'||url==='/api/meta?light=1&nopages=1')
                    return Promise.resolve({data:{doc:'main',pins_rev:'r1',src_sig:'s1',build_seq:0,docs:[]}});
                  if(url==='/api/pins?all=1'){
                    pinReads++;
                    return pinReads===1 ? Promise.reject(Error('temporary')) : Promise.resolve({data:[{id:1}]});
                  }
                  if(url==='/api/pins/dropped')return Promise.resolve({data:{dropped:[]}});
                  throw Error(url);
                }
                function withDocQuery(url){return url;} function notifyQuery(){return '';}
                function $(sel){return {hidden:true,innerHTML:''};}
                function i18nStart(){} function takeLinkHash(){return {};}
                function applyTheme(){} function applyLayout(){} function initDiffWrap(){}
                function saveButtonLabel(){return html`save`;} async function loadDocs(){return true;}
                function initialDoc(){return 'main';} function multiDoc(){return false;}
                function loadViews(){} function drawMeta(){} function loadAccess(){} async function bootAccess(){} function applySideWidth(){}
                function applyOutlineState(){} function applyViewWidth(){return false;}
                function buildDoc(){} function autoFitWidth(){} function bootVector(){}
                function restoreView(){} function drawDocTabs(){} function restoreDraft(){} function updateSectionStrip(){}
                function coach(){} function startLightPolling(){} function startBuildPolling(){}
                function drawNotify(){} function prefs(){return {};}
                function loadPeople(){} function notePinChanges(){} function noteReviewChanges(){}
                function drawPins(){} function marks(){} function docTitle(){}
                function recomputeOverlap(){} function renderOverlapBanner(){} function parkReply(){} function gotoReview(){}
                function notifyHandle(){} function updateStaleBadge(){} function updateSyncBadge(){}
                function noteOtherDocs(){} function pollBuild(){} function bootSplit(){} function loadLag(){}
                (async()=>{
                  await boot(); const before={rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME,open:OPEN_ALL.map(p=>p.id)};
                  await pollLightOnce();
                  console.log(JSON.stringify({before,after:{rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME,
                    open:OPEN_ALL.map(p=>p.id)},pinReads}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {
                "before": {"rev": None, "src": None, "open": []},
                "after": {"rev": "r1", "src": "s1", "open": [1]},
                "pinReads": 2,
            },
        )

    def test_successful_boot_pin_read_sets_baseline_without_extra_poll_fetch(self):
        """A successful first pin read records meta's baseline, so an unchanged light poll does not fetch again."""
        js = "\n".join(
            [
                js_esc(),
                js_markup(),
                JS_OFFLINE_STUBS,
                extract_js_fn("takeLanguageMenu"),
                JS_FIRST_META,
                extract_js_fn("boot"),
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC=null,SWITCHSEQ=0,META=null,LAST_PINS_REVISION=null,LAST_SRC_MTIME=null;
                let POLL_FAILS=0; const BUILD={lastSeq:null,timer:null};
                const META_BY=new Map(),VIEW_BY=new Map(),DOC_SEQ=new Map(),COARSE_POINTER_QUERY={matches:false};
                const document={hidden:false}; let pinReads=0;
                function api(endpoint){return Promise.resolve({data:{doc:'main',pins_rev:'r1',src_sig:'s1',
                  build_seq:0,docs:[]}});}
                function withDocQuery(url){return url;} function notifyQuery(){return '';}
                function $(sel){return {hidden:true,innerHTML:''};}
                function i18nStart(){} function takeLinkHash(){return {};}
                function applyTheme(){} function applyLayout(){} function initDiffWrap(){}
                function saveButtonLabel(){return html`save`;} async function loadDocs(){return true;}
                function initialDoc(){return 'main';} function multiDoc(){return false;}
                function loadViews(){} function drawMeta(){} function loadAccess(){} async function bootAccess(){} function applySideWidth(){}
                function applyOutlineState(){} function applyViewWidth(){return false;}
                function buildDoc(){} function autoFitWidth(){} function bootVector(){}
                function restoreView(){} function drawDocTabs(){} function restoreDraft(){} function updateSectionStrip(){}
                function coach(){} function startLightPolling(){} function startBuildPolling(){}
                function drawNotify(){} function prefs(){return {};}
                function loadPeople(){} async function loadPins(){pinReads++;return true;}
                function notifyHandle(){} function updateStaleBadge(){} function updateSyncBadge(){}
                function noteOtherDocs(){} function pollBuild(){} function bootSplit(){} function loadLag(){}
                (async()=>{await boot(); await pollLightOnce();
                  console.log(JSON.stringify({rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME,pinReads}));})();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"rev": "r1", "src": "s1", "pinReads": 1})

    def test_cached_document_switch_shows_its_done_rows_before_refresh(self):
        """Switching to cached document B draws B's completed rows before its background fetch resolves."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("switchDoc"),
                extract_js_fn("endpointUrl"),
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                extract_js_fn("showDoc"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                extract_js_fn("resetBuildForDoc"),
                extract_js_fn("stopBuildTimer"),
                extract_js_fn("buildFailureSource"),
                "function sourceOk(){}",
                """
                let DOC='a',META={build_seq:1},SWITCHSEQ=0,NAVGEN=0,COMPOSE={current:null}; const EDITOR={current:null,saving:false};
                let OPEN_ALL=[{id:1,doc:'a'},{id:2,doc:'b'}],PINS=[OPEN_ALL[0]];
                let DONE_ALL=[{id:3,doc:'a'},{id:4,doc:'b'}],DONE=[DONE_ALL[0]];
                const BUILD={timer:null,lastSeq:null,booted:false,inflight:null}; const SHOWN_BUILD={error:null};
                const BUILD_ERR_BY=new Map(),META_BY=new Map([['b',{build_seq:2}]]),VIEW_BY=new Map();
                const drawn=[],nodes=new Map();
                const document={body:{classList:{contains:()=>false}}};
                function $(sel){if(!nodes.has(sel))nodes.set(sel,{hidden:true,textContent:'',disabled:false}); return nodes.get(sel);}
                function docInfo(k){return k==='b'?{key:'b'}:null;}
                function pdoc(p){return p.doc||'a';}
                function saveView(){} function searchLeave(){} function parkDraft(){} function openDraftDoc(){} function restoreDraft(){}
                function cancelRepick(){} function savePrefs(){} function setHash(){}
                function hideTip(){} function drawMeta(){} function buildDoc(){} function autoFitWidth(){} function endJumpForScroll(){}
                function restoreView(){} function applyViewWidth(){return false;}
                function drawPins(){drawn.push(DONE.map(p=>p.id));}
                function marks(){} function drawDocTabs(){} function loadLag(){} function openVectorDocument(){} function pollBuild(){}
                function docTitle(){} function translate(s){return s;}
                function api(){return new Promise(()=>{});}
                switchDoc('b');
                console.log(JSON.stringify({doc:DOC,open:PINS.map(p=>p.id),done:DONE.map(p=>p.id),drawn}));
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"doc": "b", "open": [2], "done": [4], "drawn": [[4]]})

    def test_older_document_refresh_cannot_paint_after_switching_away_and_back(self):
        """A refresh from a previous visit to the same document must not replace the current view."""
        js = "\n".join(
            [
                extract_js_fn("refreshDoc"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                """
                let DOC='b',SWITCHSEQ=1,META={pages:[{id:'current'}]},REFRESH_GEN=0;
                const META_BY=new Map(),pending=[],painted=[];
                const document={body:{classList:{contains:()=>false}}};
                function topAnchor(){return null;}
                function withDocQuery(u){return u;}
                function api(){return new Promise(resolve=>pending.push(resolve));}
                function drawMeta(){painted.push(META.pages[0].id);}
                function releaseAllVectorPages(){} function $$(){return [];}
                function restoreAnchor(){} function openVectorDocument(){} function loadPins(){return Promise.resolve();}
                (async()=>{
                  const stale=refreshDoc();
                  DOC='a'; SWITCHSEQ++;
                  DOC='b'; SWITCHSEQ++;
                  META={pages:[{id:'new-visit'}]};
                  pending[0]({data:{pages:[{id:'old-visit'}]}});
                  await stale;
                  console.log(JSON.stringify({painted,meta:META.pages[0].id}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"painted": [], "meta": "new-visit"})

    def test_of_two_reads_of_a_visit_the_later_builds_meta_stays(self):
        """Two refreshes of one visit are out at once (the build poll's, and a pick's whose build was gone). Whichever is
        delivered last, the meta of the later build ends on screen."""
        js = "\n".join(
            [
                extract_js_fn("refreshDoc"),
                "function rendersInBrowser(){return false;}",
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                """
                let DOC='b',SWITCHSEQ=1,META,REFRESH_GEN=0;
                const META_BY=new Map(); class HTMLElement {} let pending=[];
                const document={body:{classList:{contains:()=>false}}};
                function setMeta(v){META=v;} function docInfo(){return null;} function drawDocTabs(){}
                function topAnchor(){return null;} function withDocQuery(u){return u;} function rebuildSources(){return [];} function sourceOk(){}
                function api(){return new Promise(resolve=>pending.push(resolve));}
                function drawMeta(){} function releaseAllVectorPages(){} function findAll(){return [];} function reapplyScale(){}
                function restoreAnchor(){} function openVectorDocument(){} function loadPins(){return Promise.resolve();}
                function syncSelectionTranslation(){}
                function badgeFocus(){return null;} function badgeRefocus(){}
                const meta=n=>({pages:[{}],pages_build:'v'+n,build_seq:n});
                async function delivered(order){
                  META=meta(4); pending=[];
                  const reads=[refreshDoc(),refreshDoc()],answers=[meta(5),meta(6)];
                  for(const at of order){pending[at]({data:answers[at]}); await reads[at];}
                  return [META.pages_build,META_BY.get('b').pages_build];
                }
                (async()=>console.log(JSON.stringify([await delivered([0,1]),await delivered([1,0])])))();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), [["v6", "v6"], ["v6", "v6"]])

    def test_cached_document_switch_reuses_fetched_meta_for_changed_build(self):
        """A changed cached document applies the meta it fetched without a second request."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("switchDoc"),
                extract_js_fn("endpointUrl"),
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                extract_js_fn("refreshDoc"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                """
                let DOC='a',SWITCHSEQ=0,NAVGEN=0,META={pages:[{id:'a'}]},COMPOSE={current:null},REFRESH_GEN=0; const BUILD={lastSeq:1}; const EDITOR={current:null,saving:false};
                const META_BY=new Map([['b',{pages:[{id:'old'}],pages_build:'v1'}]]);
                const VIEW_BY=new Map(),requests=[];
                const document={body:{classList:{contains:()=>false}}};
                function $(sel){return {hidden:true};}
                function docInfo(k){return k==='b'?{key:k}:null;}
                function saveView(){} function searchLeave(){} function parkDraft(){} function openDraftDoc(){} function restoreDraft(){}
                function cancelRepick(){} function savePrefs(){} function setHash(){}
                function hideTip(){} function showDoc(){} function drawMeta(){} function drawDocTabs(){}
                function topAnchor(){return null;} function restoreAnchor(){}
                function releaseAllVectorPages(){} function $$(){return [];}
                function openVectorDocument(){} function loadPins(){return Promise.resolve();}
                function syncSelectionTranslation(){}
                function badgeFocus(){return null;} function badgeRefocus(){}
                function rebuildSources(){return [];} function sourceOk(){}   // a refresh ends a failed rebuild's error
                function withDocQuery(u,k){return u+(k||DOC);}
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);requests.push(url);return Promise.resolve({data:{pages:[{id:'new'}],pages_build:'v2'}});}
                (async()=>{await switchDoc('b');console.log(JSON.stringify({requests,build:META.pages_build}));})();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"requests": ["/api/metab"], "build": "v2"})


class ViewerPollingVisits(unittest.TestCase):
    """Polling from a previous document visit cannot update a later visit's screen."""

    def setUp(self):
        """Require Node to execute the viewer's actual polling functions."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_light_meta_from_previous_visit_does_not_update_returned_document(self):
        """A stale light response keeps its notification but cannot set the current revision baseline."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC='b',SWITCHSEQ=1,LAST_PINS_REVISION='old',LAST_SRC_MTIME='old-src';
                let POLL_FAILS=0; const BUILD={lastSeq:0,timer:null};
                const document={hidden:false},seen=[];
                let resolveMeta;
                function withDocQuery(u){return u;} function notifyQuery(){return '';}
                function api(){return new Promise(resolve=>{resolveMeta=resolve;});}
                function $(sel){return {hidden:true};}
                function notifyHandle(){seen.push('notify');}
                function updateStaleBadge(){seen.push('badge');}
                function updateSyncBadge(){} function noteOtherDocs(){}
                function loadPins(){seen.push('pins');return Promise.resolve(true);}
                function pollBuild(){seen.push('build');}
                (async()=>{
                  const old=pollLightOnce();
                  DOC='a'; SWITCHSEQ++;
                  DOC='b'; SWITCHSEQ++;
                  resolveMeta({data:{pins_rev:'new',src_sig:'new-src',build_seq:1}});
                  await old;
                  console.log(JSON.stringify({seen,rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"seen": ["notify"], "rev": "old", "src": "old-src"},
        )

    def test_light_poll_does_not_claim_revision_after_visit_changes_during_pin_load(self):
        """A pin read from an old visit cannot advance the new visit's meta baseline."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC='b',SWITCHSEQ=1,LAST_PINS_REVISION='old',LAST_SRC_MTIME='old-src';
                let POLL_FAILS=0; const BUILD={lastSeq:0,timer:null};
                const document={hidden:false},seen=[];
                let resolvePins;
                function withDocQuery(u){return u;} function notifyQuery(){return '';}
                function api(){return Promise.resolve({data:{pins_rev:'new',src_sig:'new-src',build_seq:1}});}
                function $(sel){return {hidden:true};}
                function notifyHandle(){} function updateStaleBadge(){}
                function updateSyncBadge(){} function noteOtherDocs(){}
                function loadPins(){return new Promise(resolve=>{resolvePins=resolve;});}
                function pollBuild(){seen.push('build');}
                (async()=>{
                  const old=pollLightOnce();
                  await Promise.resolve();
                  DOC='a'; SWITCHSEQ++;
                  DOC='b'; SWITCHSEQ++;
                  resolvePins(true); await old;
                  console.log(JSON.stringify({seen,rev:LAST_PINS_REVISION,src:LAST_SRC_MTIME}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"seen": [], "rev": "old", "src": "old-src"})

    def test_build_status_from_previous_visit_does_not_open_error_on_return(self):
        """An old build status response cannot display its error on a new visit to the same document."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollBuildOnce"),
                """
                let DOC='b',SWITCHSEQ=1; const BUILD={timer:null,booted:false,lastSeq:3}; const SHOWN_BUILD={};
                const seen=[],DOC_SEQ=new Map(),document={hidden:false};
                let resolveBuild;
                function withDocQuery(u){return u;}
                function api(){return new Promise(resolve=>{resolveBuild=resolve;});}
                function $(sel){return {hidden:true,disabled:false};}
                function showBuildErr(){seen.push('error');}
                function refreshDoc(){return Promise.resolve();}
                (async()=>{
                  const old=pollBuildOnce();
                  DOC='a'; SWITCHSEQ++;
                  DOC='b'; SWITCHSEQ++;
                  resolveBuild({data:{state:'fail',seq:3}});
                  await old;
                  console.log(JSON.stringify({seen,booted:BUILD.booted}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"seen": [], "booted": False})

    def test_a_build_that_had_failed_opens_its_panel_the_first_time_the_tab_meets_it(self):
        """A document switched to in a tab that is already open: its failed build opens the panel once, as a freshly opened
        tab does (it said nothing). Met again, the panel stays as the person left it."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollBuildOnce"),
                """
                let DOC='b',SWITCHSEQ=1; const BUILD={timer:null,booted:true,lastSeq:3}; const SHOWN_BUILD={};
                const seen=[],DOC_SEQ=new Map(),BUILD_ERR_BY=new Map(),document={hidden:false};
                function withDocQuery(u){return u;}
                function api(){return Promise.resolve({data:{state:'fail',seq:3}});}
                function $(sel){return {hidden:true,disabled:false};}
                function showBuildErr(build){seen.push(build.state); BUILD_ERR_BY.set(DOC,build);}
                (async()=>{
                  await pollBuildOnce();
                  const met=seen.length;
                  await pollBuildOnce();
                  console.log(JSON.stringify({met,again:seen.length}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"met": 1, "again": 1})

    def test_a_failure_kept_for_a_document_ends_with_a_later_build_of_it(self):
        """The failure met at build 3 is still the document's on a return while build 3 is its last; once build 4 ended
        elsewhere, the return shows neither its chip nor its log."""
        js = "\n".join(
            [
                extract_js_fn("resetBuildForDoc"),
                extract_js_fn("stopBuildTimer"),
                extract_js_fn("buildFailureSource"),
                "function sourceOk(){}",
                """
                let DOC='b',KNOWN={build_seq:3}; const BUILD={timer:null,inflight:null,lastSeq:null,booted:true};
                const SHOWN_BUILD={error:null},BUILD_ERR_BY=new Map([['b',{state:'fail',seq:3}]]),nodes=new Map();
                function $(sel){if(!nodes.has(sel))nodes.set(sel,{hidden:false,disabled:false}); return nodes.get(sel);}
                function knownMeta(){return KNOWN;} function setCurrentBuild(){} function setBuildUnchanged(){}
                function setBuildError(build){SHOWN_BUILD.error=build;} function hideBuildErr(){} function pollBuild(){}
                resetBuildForDoc();
                const same=SHOWN_BUILD.error&&SHOWN_BUILD.error.seq;
                KNOWN={build_seq:4};
                resetBuildForDoc();
                console.log(JSON.stringify({same,later:SHOWN_BUILD.error,kept:BUILD_ERR_BY.has('b'),chip:$('#build-err-chip').hidden}));
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"same": 3, "later": None, "kept": False, "chip": True})

    def test_build_completion_from_previous_visit_is_not_said_after_refresh(self):
        """A document switch during build refresh suppresses the old visit's completion message."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollBuildOnce"),
                """
                let DOC='b',SWITCHSEQ=1; const BUILD={timer:null,booted:true,lastSeq:3};
                const SHOWN_BUILD={error:null};
                const seen=[],DOC_SEQ=new Map(),BUILD_ERR_BY=new Map(),META={pages:[1]};
                let resolveRefresh;
                function withDocQuery(u){return u;}
                function api(){return Promise.resolve({data:{state:'ok',seq:4,elapsed_s:1}});}
                function $(sel){return {hidden:true,disabled:false};}
                function refreshDoc(){return new Promise(resolve=>{resolveRefresh=resolve;});}
                function lineNote(){seen.push('said');}function showBuildErr(){seen.push('panel');}
                function pullSuffix(){return '';} function hideBuildErr(){}
                (async()=>{
                  const old=pollBuildOnce();
                  await Promise.resolve();
                  DOC='a'; SWITCHSEQ++;
                  DOC='b'; SWITCHSEQ++;
                  resolveRefresh(); await old;
                  console.log(JSON.stringify({seen}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"seen": []})
