"""A thin or stalling line under the viewer: what is asked for, how often, and when a request is given up.

The clock is the test's own: a scenario says when each piece of an answer arrives, and counts requests, never seconds of
the machine it runs on.
"""

import contextlib
import json
import unittest

from playwright.sync_api import Error as PlaywrightError

from limn.viewer.tests.test_viewer_search import (
    PDF_READY,
    FiveDocsBase,
    SearchBase,
    build_dir,
    long_pages,
    put_build,
    search_pdf,
)

from helpers import extract_js_fn, js_const, js_load_pins, js_patience, js_request_api, js_seam_wired, run_node
from helpers_browser import booted, until
from helpers_notices import node_or_skip

# The page around api(): its texts and notices, the kept copies answering nothing, a clock that moves only in pass(), and
# a server whose answers the scenario hands out piece by piece: SENT[i] is the i-th request with head(), piece() and
# whole().
LINE = r"""
function translate(s){return s;} function translateTemplate(s){return s;} function sourceOk(){}
function apiFailed(){} function offReadKey(endpoint,url){return url;} function offlineMayServe(){return false;}
function offStashed(){return Promise.resolve(null);} function offStaleSaid(){} function offlineBack(){}
function offlineRefused(){} function offStash(){}
let NOW=0, TIMERS=[], SENT=[], pendingWrites=0;
Object.defineProperty(globalThis,'performance',{value:{now:()=>NOW}});
globalThis.setTimeout=(run,ms)=>{const t={run,at:NOW+(ms||0)}; TIMERS.push(t); return t;};
globalThis.clearTimeout=(t)=>{TIMERS=TIMERS.filter(x=>x!==t);};
const settled=async()=>{for(let i=0;i<8;i++)await new Promise(r=>setImmediate(r));};
async function pass(ms){
  const end=NOW+ms; await settled();
  for(;;){
    const next=TIMERS.filter(t=>t.at<=end).sort((a,b)=>a.at-b.at)[0]; if(!next)break;
    TIMERS=TIMERS.filter(t=>t!==next); NOW=Math.max(NOW,next.at); next.run(); await settled();
  }
  NOW=end;
}
globalThis.fetch=(url,init)=>new Promise((answer,fail)=>{
  const one={url,ended:false}; let out;
  const stream=new ReadableStream({start(c){out=c;}});
  one.head=()=>answer(new Response(stream,{status:200}));
  one.piece=(text)=>out.enqueue(new TextEncoder().encode(text));
  one.whole=()=>out.close();
  if(init.signal)init.signal.addEventListener('abort',()=>{one.ended=true; const e=new DOMException('ended','AbortError'); fail(e); try{out.error(e);}catch{}});
  SENT.push(one);
});
const outcome=(asked)=>{const o={got:'waiting'}; asked.then(r=>{o.got=r.data;},()=>{o.got='failed';}); return o;};
"""


class SlowAnswers(unittest.TestCase):
    """api()'s waits end a request that stands still, not one whose answer is on its way (platform/api.ts patience)."""

    def setUp(self):
        """Skip without node."""
        node_or_skip(self)

    def run_line(self, scenario):
        """What the scenario's `done(value)` was given."""
        names = ("endpointUrl", "isExpected", "apiUnanswered", "api")
        script = [
            LINE,
            js_const("API_WAIT"),
            js_const("API_OUT"),
            js_seam_wired("setRequestFallback"),
            js_request_api(),
            *(extract_js_fn(name) for name in names),
            "const done=(v)=>console.log(JSON.stringify(v));",
            "(async()=>{%s})();" % scenario,
        ]
        return json.loads(run_node("\n".join(script)))

    def test_a_list_that_keeps_coming_is_asked_for_once(self):
        """300 pins are 300 KB, half a minute on a thin line. Every three seconds brings a piece: the list is taken when
        it is whole. Ended at eight seconds it was asked for again from its first byte, for ever."""
        got = self.run_line(
            """
            const list=outcome(api('GET /api/pins',{query:'?all=1',silent:true}));
            await pass(3000); SENT[0].head(); SENT[0].piece('[0');
            for(let i=1;i<10;i++){await pass(3000); SENT[0].piece(','+i);}
            SENT[0].piece(']'); SENT[0].whole(); await pass(0);
            done({got:list.got,asked:SENT.length,out:API_OUT,timers:TIMERS.length});
            """
        )
        self.assertEqual(got, {"got": list(range(10)), "asked": 1, "out": False, "timers": 0})

    def test_the_trash_is_asked_for_while_the_list_is_coming(self):
        """The list and the Trash are taken together. The Trash is asked for once the server has begun to send the list -
        by then it has read the pins - and not a round trip after its last byte. Its few bytes may stand behind the page's
        files for longer than a small answer is waited for: its loss would throw the whole list away."""
        got = self.run_line(
            """
            let PINS_LOAD_SEQ=0,PINS_APPLIED_SEQ=0,SERVER_ACTIVE_PIN_IDS=null,DOC='',DEFAULT_DOC='';
            const DELETING=new Map(),CONFIRMING=new Set(),LIST_READERS=[],applied=[];
            function derivePinLists(){} function loadPeople(){} function setLastPinsRevision(){}
            function applyPinLists(rows,dropped){applied.push([rows.length,dropped.length]);}
            %s
            loadPins(); await pass(1000); const first=SENT.length;
            SENT[0].head(); SENT[0].piece('[{"id":1}'); await pass(1000); const then=SENT.map(one=>one.url);
            if(!SENT[1])return done({then});
            SENT[0].piece(',{"id":2}]'); SENT[0].whole(); await pass(25000); const early=applied.length;
            if(SENT[1].ended)return done({early,ended:true});
            SENT[1].head(); SENT[1].piece('{"dropped":[]}'); SENT[1].whole(); await pass(0);
            done({first,then,early,applied,asked:SENT.length});
            """
            % js_load_pins()
        )
        self.assertEqual(
            got,
            {
                "first": 1,
                "then": ["/api/pins?all=1", "/api/pins/dropped"],
                "early": 0,
                "applied": [[2, 0]],
                "asked": 2,
            },
        )

    def test_an_answer_that_stops_half_way_is_ended(self):
        """A connection that died without a word brings no further piece: the read fails after its wait, and not
        before."""
        got = self.run_line(
            """
            const list=outcome(api('GET /api/pins',{query:'?all=1',silent:true}));
            await pass(5000); SENT[0].head(); SENT[0].piece('[0');
            await pass(API_WAIT.READ-1); const before=list.got;
            await pass(2); done({before,after:list.got,ended:SENT[0].ended,out:API_OUT});
            """
        )
        self.assertEqual(got, {"before": "waiting", "after": "failed", "ended": True, "out": True})

    def test_an_answer_behind_others_waits_its_turn(self):
        """The poll's small answer stands behind the list on the same thin line. While the list keeps coming the server
        is there: the poll is not ended at its wait, and the answer it then gets is taken."""
        got = self.run_line(
            """
            const list=outcome(api('GET /api/pins',{query:'?all=1',silent:true}));
            const poll=outcome(api('GET /api/meta',{query:'?light=1',silent:true,wait:API_WAIT.POLL}));
            await pass(1000); SENT[0].head();
            for(let i=0;i<8;i++){await pass(2500); SENT[0].piece(' ');}
            const meanwhile=poll.got; SENT[1].head(); SENT[1].piece('7'); SENT[1].whole(); await pass(0);
            done({meanwhile,poll:poll.got,ended:SENT[1].ended});
            """
        )
        self.assertEqual(got, {"meanwhile": "waiting", "poll": 7, "ended": False})

    def test_an_answer_that_never_comes_is_not_waited_for_behind_others_without_end(self):
        """One request the server never answers, beside answers that keep coming: it is ended after a few waits."""
        got = self.run_line(
            """
            const poll=outcome(api('GET /api/meta',{query:'?light=1',silent:true,wait:1200}));
            api('GET /api/pins',{query:'?all=1',silent:true}).catch(()=>{}); await pass(0); SENT[1].head();
            const seen=[];
            for(let i=0;i<10;i++){await pass(500); SENT[1].piece(' '); seen.push(poll.got);}
            done({first:seen[4],last:seen[9],ended:SENT[0].ended});
            """
        )
        self.assertEqual(got, {"first": "waiting", "last": "failed", "ended": True})

    def test_small_answers_do_not_lengthen_the_wait_of_an_unanswered_request(self):
        """A server that answers every poll and never this request is not a thin line: each poll came in one piece. The
        request is ended at its own wait."""
        got = self.run_line(
            """
            const pin=outcome(api('GET /api/pins/{id}',{id:1,silent:true,wait:5000}));
            for(let i=1;i<4;i++){
              await pass(1500);
              api('GET /api/meta',{query:'?light=1',silent:true}).catch(()=>{});
              await pass(0); SENT[i].head(); SENT[i].piece('7'); SENT[i].whole(); await pass(0);
            }
            const before=pin.got; await pass(600); done({before,after:pin.got});
            """
        )
        self.assertEqual(got, {"before": "waiting", "after": "failed"})

    def test_a_slow_file_lengthens_the_wait_for_what_stands_behind_it(self):
        """The page's own script came at 40 KB/s: half a megabyte sent ahead of an answer takes thirteen seconds then,
        and the list is still waited for after its eight. A small file, or one that came at once, changes nothing."""
        ends = {}
        for name, size, took in (("slow", 560_000, 14_000), ("small", 3_000, 14_000), ("quick", 560_000, 300)):
            got = self.run_line(
                """
                await pass(20000);
                hearFile({responseStart:NOW-%d,responseEnd:NOW,encodedBodySize:%d});
                const list=outcome(api('GET /api/pins',{query:'?all=1',silent:true}));
                await pass(API_WAIT.READ+1000); const first=list.got; await pass(60000); done([first,list.got]);
                """
                % (took, size)
            )
            ends[name] = got
        self.assertEqual(
            ends, {"slow": ["waiting", "failed"], "small": ["failed", "failed"], "quick": ["failed", "failed"]}
        )

    def test_a_request_with_a_budget_is_ended_though_its_answer_keeps_coming(self):
        """A caller that goes on without the answer (a card's history, a figure's place) gives a time for the whole of
        it: pieces do not lengthen that."""
        got = self.run_line(
            """
            const near=outcome(api('GET /api/revisions',{query:'?limit=50',silent:true,within:2500}));
            await pass(500); SENT[0].head();
            for(let i=0;i<3;i++){await pass(500); SENT[0].piece(' ');}
            await pass(600);
            done({got:near.got,ended:SENT[0].ended,timers:TIMERS.length});
            """
        )
        self.assertEqual(got, {"got": "failed", "ended": True, "timers": 0})

    def test_a_budget_that_ran_out_does_not_say_that_the_server_is_gone(self):
        """The caller gave up on a slow answer: the line may be as good as before. Taken for a lost connection, it had the
        next read answered with a stored copy; a request that got no answer in its own wait still counts as one."""
        got = self.run_line(
            """
            const near=outcome(api('GET /api/revisions',{query:'?limit=50',silent:true,within:2500}));
            await pass(3000); const budget=API_OUT;
            const list=outcome(api('GET /api/pins',{query:'?all=1',silent:true})); await pass(API_WAIT.READ+100);
            done([near.got,budget,list.got,API_OUT]);
            """
        )
        self.assertEqual(got, ["failed", False, "failed", True])

    def test_what_a_small_slow_file_says_of_the_line_holds_for_half_a_minute(self):
        """Seventeen kilobytes that took half a minute would put half a megabyte at a quarter of an hour. That long nothing
        would end a request on a dead connection as soon as it should."""
        got = self.run_line(
            "await pass(40000); hearFile({responseStart:NOW-30000,responseEnd:NOW,encodedBodySize:17<<10});"
            "done(heardAt-NOW);"
        )
        self.assertEqual(got, 30000)


class SlowPdf(unittest.TestCase):
    """fetchPdf() waits for a PDF for as long as it keeps coming, and not for one that stopped (pdf/flow-open.ts)."""

    def setUp(self):
        """Skip without node."""
        node_or_skip(self)

    def run_pdf(self, scenario):
        """What the scenario's `done(value)` was given; `pdf` is the outcome of one fetchPdf() and SENT[0] its request."""
        script = [
            LINE,
            js_const("API_WAIT"),
            js_patience(),
            "class PdfUnanswered extends Error {}",
            extract_js_fn("fetchPdf"),
            "const done=(v)=>console.log(JSON.stringify(v)), stop=new AbortController(), pdf={got:'waiting'};",
            "fetchPdf('/pdf',stop.signal).then(b=>{pdf.got=new TextDecoder().decode(b);},"
            "e=>{pdf.got=e instanceof PdfUnanswered?'unanswered':e.name;});",
            "(async()=>{%s})();" % scenario,
        ]
        return json.loads(run_node("\n".join(script)))

    def test_a_pdf_whose_connection_died_is_given_up_and_can_be_asked_for_again(self):
        """The first piece came and no other: after the wait for a file it counts as unanswered, which has the viewer ask
        again. It used to be waited for as long as the page was open."""
        got = self.run_pdf(
            """
            await pass(1000); SENT[0].head(); SENT[0].piece('%PDF'); await pass(29000); const before=pdf.got;
            await pass(2000); done({before,after:pdf.got,ended:SENT[0].ended,timers:TIMERS.length});
            """
        )
        self.assertEqual(got, {"before": "waiting", "after": "unanswered", "ended": True, "timers": 0})

    def test_a_pdf_that_keeps_coming_is_waited_for(self):
        """Ten minutes of a thin line, a piece every twenty seconds: one request, and all its bytes in order."""
        got = self.run_pdf(
            """
            await pass(1000); SENT[0].head();
            for(let i=0;i<30;i++){await pass(20000); SENT[0].piece(String.fromCharCode(65+i%26));}
            SENT[0].whole(); await pass(0); done({got:pdf.got,asked:SENT.length,timers:TIMERS.length});
            """
        )
        self.assertEqual(got, {"got": "ABCDEFGHIJKLMNOPQRSTUVWXYZABCD", "asked": 1, "timers": 0})

    def test_a_pdf_nobody_wants_any_more_is_ended_and_not_called_unanswered(self):
        """The side pane left the document: its request ends, and nothing asks again."""
        got = self.run_pdf(
            """
            await pass(1000); SENT[0].head(); await pass(0); stop.abort(); await pass(0);
            done({got:pdf.got,ended:SENT[0].ended,timers:TIMERS.length});
            """
        )
        self.assertEqual(got, {"got": "AbortError", "ended": True, "timers": 0})


class PollingPace(unittest.TestCase):
    """The light poll leaves most of a thin line to everything else (documents/flow-polling.ts)."""

    def setUp(self):
        """Skip without node."""
        node_or_skip(self)

    def polls_in_a_minute(self, took, fails=0, live=False):
        """How many polls go out in the minute after the timer was set when each takes `took` ms and then `fails` are
        counted as unanswered; live: somebody is writing the manuscript. The clock goes on a little with every look at it,
        and a timer's wait loses its fraction, as in a browser."""
        script = [
            LINE,
            "let looks=0; performance.now=()=>NOW+(looks+=0.001);"
            "const whole=globalThis.setTimeout; globalThis.setTimeout=(run,ms)=>whole(run,Math.trunc(ms||0));",
            "const document={hidden:false}; let POLL_FAILS=0, polls=0, LIGHT_INFLIGHT=null, lastDraftInput=-Infinity,"
            "lastEditPoll=-Infinity, LIGHT_TIMER; const EDIT_POLL_MS=60000;",
            "async function pollLightOnce(){polls++; await new Promise(r=>setTimeout(r,%d)); POLL_FAILS=%d;}"
            % (took, fails),
            *(js_const(name) for name in ("LIGHT_MS", "liveUntil", "REST_SHARE", "restUntil")),
            *(extract_js_fn(name) for name in ("restAfter", "pollLight", "pollLightLater", "pollInTurn")),
            "liveUntil=%s;" % ("Infinity" if live else "-Infinity"),
            "(async()=>{pollLightLater(); await pass(60000); console.log(polls);})();",
        ]
        return json.loads(run_node("\n".join(script)))

    def test_a_poll_that_takes_long_is_followed_by_a_rest(self):
        """On a good line a poll goes out five seconds after the answer to the last, or a second and a half where somebody
        writes. One that takes three seconds is followed by seven of rest, whoever writes: it kept a thin line busy more
        than a third of the time."""
        self.assertEqual(self.polls_in_a_minute(200), 11)
        self.assertEqual(self.polls_in_a_minute(200, live=True), 35)
        self.assertEqual(self.polls_in_a_minute(3000), 6)
        self.assertEqual(self.polls_in_a_minute(3000, live=True), 6)

    def test_a_lost_connection_is_asked_about_at_the_usual_pace(self):
        """A poll that ended unanswered after its eight seconds is followed by the next one after the usual five."""
        self.assertEqual(self.polls_in_a_minute(8000, fails=1), 5)


class ListReadAgain(SearchBase):
    """A read of the pins that the line lost, while nothing on the server has changed since the list on screen."""

    FAILED = "document.body.innerText.includes('핀 읽기 실패')"

    def test_a_list_that_failed_is_read_again_once_the_server_answers(self):
        """The failure is said, and the next poll that is answered reads the list again and takes the words away. They
        used to stand, with the server long back, until the reader pressed [다시 시도]."""
        page = self.open(0)
        page.route("**/api/pins?all=1*", lambda route: route.abort())
        page.evaluate("() => { loadPins(); }")
        page.wait_for_function(self.FAILED)
        page.unroute("**/api/pins?all=1*")
        read = page.evaluate("PINS_APPLIED_SEQ")
        page.evaluate("pollLight()")
        self.assertGreater(page.evaluate("PINS_APPLIED_SEQ"), read)
        self.assertFalse(page.evaluate(self.FAILED))

    def test_a_read_that_a_later_one_overtook_says_nothing_when_it_is_lost(self):
        """The Trash of one read is on its way when a later read comes to its end. The first one's is lost after that: the
        list on screen is the newer one, so no failure is said, and the server does not count as gone."""
        page = self.open(0)
        held = []
        page.route("**/api/pins/dropped*", lambda route: held.append(route), times=1)
        page.evaluate("() => { window.first = loadPins(); }")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        self.assertTrue(page.evaluate("loadPins()"))
        with contextlib.suppress(PlaywrightError):  # the page may have given it up by itself
            held[0].abort()
        self.assertFalse(page.evaluate("window.first"))
        self.assertEqual(page.evaluate("[%s, API_OUT]" % self.FAILED), [False, False])


class LeftDocument(FiveDocsBase):
    """What a document asked for does not go on once the reader has left it (pdf/flow-open.ts)."""

    def test_the_pdf_of_a_document_that_was_left_is_given_up(self):
        """The response letter's PDF is on its way when the reader goes back to the manuscript: it is given up, and the
        letter's is asked for again when it is opened again. It used to come to its end, before the pages looked at."""
        page = self.view()
        held, ended = [], []
        page.on("requestfailed", lambda request: ended.append(request.url))
        page.route("**/pdf?*", lambda route: held.append(route))
        page.click("#doc-links button:has-text('Response letter')")
        until(page, "document.querySelectorAll('#doc .pg').length === 2")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        self.assertEqual(ended, [])
        page.click("#doc-links button:has-text('본문 원고')")
        page.wait_for_function(PDF_READY)
        page.wait_for_timeout(100)
        self.assertEqual(ended, [held[0].request.url])
        page.unroute("**/pdf?*")
        page.click("#doc-links button:has-text('Response letter')")
        page.wait_for_function("VECTOR_PDF.doc?.numPages === 2")


class OutOfThePocket(SearchBase):
    """What the page had heard of its line before it was looked at again (platform/api.ts)."""

    def test_a_slow_line_before_the_pocket_lengthens_no_wait_after_it(self):
        """A file that came slowly lets answers stand behind it for longer. Back from the pocket, or on another network,
        the connection may be dead: a request waits its own wait again, and the page notices as soon as it used to."""
        page = self.open(0)
        slow = "(() => { const now = performance.now(); hearFile({responseStart: now - 14000, responseEnd: now, "
        slow += "encodedBodySize: 560000}); return heardAt > now; })()"
        for event in ("document.dispatchEvent(new Event('visibilitychange'))", "dispatchEvent(new Event('online'))"):
            with self.subTest(event=event):
                self.assertTrue(page.evaluate(slow))
                page.evaluate(event)
                self.assertFalse(page.evaluate("heardAt > performance.now()"))


class PageByPage(SearchBase):
    """Fourteen pages on a phone whose line brings one file at a time: what is asked for, and in which order
    (pdf/flow-pictures.ts)."""

    # The pictures' names in the order of their pages: the server sorts the names a build has.
    PAGES = sorted("page-%d.png" % n for n in range(1, 15))
    PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}

    def setUp(self):
        """The document on screen, no request seen yet, and none held back."""
        super().setUp()
        put_build(self.doc, build_dir(self.doc).name, search_pdf(long_pages()), 14)
        self.asked, self.held = [], {}
        self.addCleanup(lambda: [route.abort() for route in self.held.values()])

    def hold(self, route):
        """Note what is asked for - a page's number for its picture, else the file - and leave it unanswered until let()."""
        file = route.request.url.split("?")[0].rsplit("/", 1)[1]
        name = self.PAGES.index(file) + 1 if file in self.PAGES else file
        self.asked.append(name)
        self.held[name] = route

    def let(self, name):
        """Answer the held request for this file."""
        self.forward(self.held.pop(name))

    def wait_asked(self, page, name):
        """Wait until the file is asked for."""
        for _ in range(200):
            if name in self.asked:
                return
            page.wait_for_timeout(50)
        self.fail("%s was never asked for: %s" % (name, self.asked))

    def slow_page(self):
        """The viewer opened on the phone with the pictures and PDF.js held, once the first picture is asked for."""
        page = self.open(0, **self.PHONE)
        self.asked.clear()
        page.route("**/pages/*/page-*.png*", self.hold)
        page.route("**/vendor/pdfjs/pdf.min.mjs*", self.hold)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function(booted(0), timeout=20000)
        self.wait_asked(page, 1)
        page.wait_for_timeout(300)
        return page

    def test_the_page_on_screen_comes_before_all_else(self):
        """Page 1's picture is alone on the line. PDF.js and the next page follow once it is there, one picture at a
        time. All five pictures within reach, PDF.js and the PDF used to be asked for together."""
        page = self.slow_page()
        self.assertEqual(self.asked, [1])
        self.let(1)
        self.wait_asked(page, "pdf.min.mjs")
        self.wait_asked(page, 2)
        page.wait_for_timeout(300)
        self.assertEqual(set(self.asked), {1, 2, "pdf.min.mjs"})
        self.let(2)
        self.wait_asked(page, 3)
        page.wait_for_timeout(300)
        self.assertNotIn(4, self.asked)

    def test_a_rebuilt_document_shows_its_page_before_it_asks_for_the_pdf(self):
        """A new build is put up while the reader looks at page 1: its picture is asked for alone, and the PDF once that is
        there. Sharing the line with the whole PDF and page 2, it left the old build standing far longer."""
        page = self.open(0, **self.PHONE)
        page.wait_for_function("document.querySelector('#p1').classList.contains('drawn')")
        put_build(self.doc, "pages-20270101000000", search_pdf(long_pages()), 14)
        page.route("**/pages/*/page-*.png*", self.hold)
        page.route("**/pdf?*", self.hold)
        page.evaluate("refreshDoc()")
        self.wait_asked(page, 1)
        page.wait_for_timeout(300)
        self.assertEqual(self.asked, [1])  # though the top of page 2 is on screen too
        self.let(1)
        self.wait_asked(page, "pdf")
        self.let("pdf")
        page.wait_for_function("document.querySelector('#p1').classList.contains('drawn')")

    def test_a_jump_asks_for_its_page_at_once_and_lets_the_others_go(self):
        """The reader goes to page 12 while page 1's picture is on its way: page 12's is asked for without waiting, and
        page 1's is given up, not carried on behind it. Back on page 1, it is asked for again."""
        page = self.slow_page()
        with page.expect_event("requestfailed", lambda request: self.PAGES[1 - 1] in request.url):
            page.evaluate("$('#left').scrollTop = document.getElementById('p12').offsetTop")
        self.wait_asked(page, 12)
        self.assertEqual(self.asked[:2], [1, 12])
        page.evaluate("$('#left').scrollTop = 0")
        for _ in range(100):
            if self.asked.count(1) == 2:
                break
            page.wait_for_timeout(50)
        self.let(1)
        page.wait_for_function("document.querySelector('#p1>img').naturalWidth > 0")

    def test_a_picture_that_stopped_coming_does_not_hold_the_page_below_it(self):
        """Page 1's picture stands still, as on a connection that died without a word, and the top of page 2 is on screen
        too: after a minute its picture is asked for beside the first. It used to wait until the browser gave up."""
        page = self.slow_page()
        page.evaluate("$('#left').scrollTop = document.getElementById('p2').offsetTop - 300")
        page.wait_for_timeout(300)
        self.assertNotIn(2, self.asked)
        page.evaluate(
            "(now => { performance.now = () => now() + 61_000; askInTurn(); })(performance.now.bind(performance))"
        )
        self.wait_asked(page, 2)
        self.assertEqual(self.asked.count(1), 1)

    def test_a_drawn_page_off_the_screen_costs_no_picture(self):
        """The reader is on page 9, whose picture is slow to come, and PDF.js has drawn the pages around it meanwhile:
        once the picture is there, none of theirs is asked for. They were half a megabyte and more a screen."""
        page = self.open(0, **self.PHONE)
        page.wait_for_function("document.querySelector('#p1').classList.contains('drawn')")
        page.route("**/pages/*/page-*.png*", self.hold)
        page.evaluate("$('#left').scrollTop = document.getElementById('p9').offsetTop")
        self.wait_asked(page, 9)
        page.wait_for_function(
            "VECTOR_PDF.near.has(9) && [...VECTOR_PDF.near].every(n => $('#p' + n).classList.contains('drawn'))"
        )
        while self.held:
            self.let(min(self.held))
            page.wait_for_timeout(300)
        self.assertLessEqual(set(self.asked), {9, 10}, "those on screen: %s" % self.asked)
