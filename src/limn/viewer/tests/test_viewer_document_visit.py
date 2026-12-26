"""Late and lost answers around a document visit: which one the screen keeps.

``DocumentVisitActions`` runs delayed document-switch continuations of the served JavaScript under node.
``NewestBuildStays`` runs the viewer in Chromium while a build of the open document finishes: an answer made before the
build and delivered after it, and one that never comes or is cut off, must not leave the pages of the build before - or
none - on screen
(docs/handbook/viewer.md §여러 문서 전환, docs/handbook/build-sync.md §끝난 빌드 세기). ``NeverBuilt`` opens a document
that has no build at all and reads what the screen says of its PDF, ``LostPdf`` one whose PDF does not come.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_document_visit.py
"""

import json
import os
import shutil
import time
import unittest
from urllib.parse import parse_qs, urlparse

from limn.administration import serve_documents as startup_documents
from limn.builds.source_mtime_store import expire_src_mtime

from helpers import JS_UPDATE_STUBS, extract_js_fn, js_seams_wired, ps, run_node
from helpers_browser import BrowserBase, settle, until
from helpers_figure import BUILD1, BUILD2, viewer_build

DOCUMENT_SEAMS = "documents/state-seams.ts"
# What the outline panel says in place of a list.
OUTLINE_SAYS = "document.querySelector('#outline-items').textContent"


class DocumentVisitActions(unittest.TestCase):
    """An action from an earlier visit must not fire after leaving and returning to a document."""

    def setUp(self):
        """Require Node to run the actual viewer functions with controlled promise order."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def _run(self, functions, scenario):
        """Keep the document switch real while controlling only the server's meta response."""
        js = "\n".join(
            [
                """
                let DOC='main',SWITCHSEQ=0,NAVGEN=0,META=null,COMPOSE={current:null},REPICK=null; const EDITOR={current:null,saving:false};
                let OPEN_ALL=[{id:7,doc:'other',file:'m.tex',lo:1,hi:1,page:1}],REVIEW_ALL=[],DONE_ALL=[];
                let LAYOUT='wide',modeCalls=0;const REVISION_VIEW={back:null,target:null};
                const VIEW_BY=new Map(),META_BY=new Map([
                  ['other',{pages:[],pages_build:'same'}],['third',{pages:[],pages_build:'same'}]]);
                const document={body:{classList:{contains(){return false;}}}};
                function $(s){return {hidden:true};}
                function docInfo(k){return k==='other'||k==='third';}
                function pdoc(p){return p.doc;} function withDocQuery(path,k){return path+'?doc='+k;}
                function saveView(){} function searchLeave(){} function parkDraft(){} function openDraftDoc(){} function restoreDraft(){}
                function cancelRepick(){} function cancelSelection(){}
                function editDirty(){return false;} function cancelEdit(){}
                function savePrefs(){} function setHash(){} function hideTip(){} function showDoc(){}
                function drawMeta(){} function refreshDoc(){} function isRegion(){return false;}
                function setSide(){} function loadRevisions(){}
                function setViewMode(){modeCalls++;}
                let firstOtherResolve=null,otherReads=0;
                function api(endpoint,o){const url=endpointUrl(endpoint,o.id,o.query);
                  if(url==='/api/meta?doc=other'){
                    otherReads++;
                    if(otherReads===1)return new Promise(resolve=>{firstOtherResolve=resolve;});
                  }
                  return Promise.resolve({data:{pages:[],pages_build:'same'}});
                }
                """,
                JS_UPDATE_STUBS,
                extract_js_fn("endpointUrl"),
                *(extract_js_fn(name) for name in functions),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                scenario,
            ]
        )
        return json.loads(run_node(js))

    def test_old_via_doc_action_does_not_run_on_later_visit(self):
        """A delayed first visit cannot replay a pin action after the reader leaves and returns."""
        result = self._run(
            ("switchDoc", "viaDoc"),
            """
            (async()=>{
              const actions=[];
              viaDoc(7,id=>actions.push(id));
              await switchDoc('third');await switchDoc('other');
              firstOtherResolve({data:{pages:[],pages_build:'same'}});
              await Promise.resolve();await Promise.resolve();
              console.log(JSON.stringify({doc:DOC,actions,visits:SWITCHSEQ}));
            })();
            """,
        )
        self.assertEqual(result, {"doc": "other", "actions": [], "visits": 3})

    def test_old_change_view_action_does_not_open_on_later_visit(self):
        """A delayed change-view navigation cannot open a pin on a later visit to the same key."""
        result = self._run(
            ("switchDoc", "findAnyPin", "reviewClose", "showChange"),
            """
            (async()=>{
              const old=showChange(7);
              await switchDoc('third');await switchDoc('other');
              firstOtherResolve({data:{pages:[],pages_build:'same'}});
              await old;
              console.log(JSON.stringify({doc:DOC,target:REVISION_VIEW.target,back:REVISION_VIEW.back,modeCalls}));
            })();
            """,
        )
        self.assertEqual(result, {"doc": "other", "target": None, "back": None, "modeCalls": 0})


class BuiltDocuments(BrowserBase):
    """The manuscript ms on screen beside a second LaTeX document (sup). The page's own timers are off: each light poll
    is the test's, so what one poll does is what is read (holds no test)."""

    def setUp(self):
        """Serve the two documents, each with BUILD1 on screen as its fourth finished build."""
        super().setUp()
        (self.main.parent / "sup.tex").write_text(self.main.read_text(encoding="utf-8"), encoding="utf-8")
        docs = startup_documents.make_docs(["ms=본문:main.tex", "sup=부록:sup.tex"], self.main.parent, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.ms, self.sup = docs
        for doc in docs:
            viewer_build(doc, BUILD1)
            self.count(doc, 4)

    @staticmethod
    def count(doc, seq, state="ok"):
        """Set doc's finished-build count and how the last one ended, as the server publishes them together."""
        with doc.bstate_lock:
            doc.bstate.update(state=state, phase=None, seq=seq, elapsed_s=3, errors=[], last={"state": state})

    def view(self):
        """The viewer on ms with its light-poll timer off."""
        page = self.open(0)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        until(page, "DOC==='ms'&&LIGHT_INFLIGHT===null&&BUILD.inflight===null")
        settle(page)
        return page

    def poll(self, page):
        """One light poll now, and what it set going."""
        page.evaluate("pollLight()")
        settle(page)

    def to(self, page, doc):
        """Switch the page to doc without waiting for the switch's background read."""
        page.evaluate("doc=>{void switchDoc(doc);}", doc)
        until(page, "DOC===%s" % json.dumps(doc))

    def said(self, page):
        """The status line's messages."""
        return page.evaluate("LINE.map(n=>n.title+' '+n.desc)")


class LooksWhileSomethingMoves(BuiltDocuments):
    """How often the page asks after a build that runs and after a manuscript that is being written, counted in requests
    over a stopped clock: often enough that an end is not waited for, and no more than before where nothing moves."""

    def setUp(self):
        """The two documents, and the page's requests by path."""
        super().setUp()
        self.asked = []

    def route(self, route):
        """Note the path of each request."""
        self.asked.append(urlparse(route.request.url).path)
        return super().route(route)

    def view(self):
        """The viewer on ms with its own light-poll timer, on a clock that only a test moves."""
        page = self.open(0)
        until(page, "DOC==='ms'&&LIGHT_INFLIGHT===null&&BUILD.inflight===null")
        page.clock.install()
        page.evaluate("clearTimeout(LIGHT_TIMER);pollLightLater()")
        return page

    def looks(self, page, path, seconds):
        """The requests of path in so many seconds of the page's clock, each answered before the clock goes on."""
        before = self.asked.count(path)
        for _ in range(seconds * 8):
            page.clock.run_for(125)
            until(page, "LIGHT_INFLIGHT===null&&BUILD.inflight===null")
        return self.asked.count(path) - before

    def runs(self, phase, elapsed):
        """The server says that ms's build is in phase and has run for so many seconds."""
        with self.ms.bstate_lock:
            self.ms.bstate.update(
                state="running", phase=phase, start_ts=time.time() - elapsed, seq=4, last={"state": "ok"}
            )

    def test_a_running_build_is_asked_after_more_often_while_it_is_short_or_near_its_end(self):
        """Four looks a second at a build of a moment, one at a build of a minute, four again once its pages are drawn;
        none after its end."""
        page = self.view()
        self.runs("latex", 0)
        page.evaluate("()=>{void pollBuild();}")
        until(page, "BUILD.timer!==null")
        self.assertEqual(self.looks(page, "/api/build", 2), 8)
        self.runs("latex", 60)
        self.looks(page, "/api/build", 1)
        self.assertEqual(self.looks(page, "/api/build", 4), 4)
        self.runs("render", 65)
        self.looks(page, "/api/build", 1)
        self.assertEqual(self.looks(page, "/api/build", 2), 8)
        self.count(self.ms, 4)
        self.looks(page, "/api/build", 1)
        self.assertEqual(self.looks(page, "/api/build", 10), 0)

    def test_a_lost_look_at_a_running_build_is_made_again(self):
        """A second later: nothing else would show the build's end but the light poll."""
        page = self.view()
        self.runs("latex", 0)
        page.evaluate("()=>{void pollBuild();}")
        until(page, "BUILD.timer!==null")
        page.route("**/api/build?*", lambda route: route.abort("connectionreset"))
        page.clock.run_for(250)
        until(page, "BUILD.inflight===null&&BUILD.timer!==null")
        page.unroute("**/api/build?*")
        self.assertEqual(self.looks(page, "/api/build", 1), 1)

    def test_the_light_poll_goes_out_more_often_for_two_minutes_after_a_save(self):
        """Every five seconds where nothing moves; every second and a half and the usual ones once a save was seen, until
        two minutes passed without another."""
        page = self.view()
        self.assertEqual(self.looks(page, "/api/meta", 15), 3)
        os.utime(self.main, (time.time() + 60, time.time() + 60))
        for doc in (self.ms, self.sup):  # sup lies in the same folder, so the save is one of its own too
            expire_src_mtime(doc)
        self.looks(page, "/api/meta", 5)
        self.assertGreaterEqual(self.looks(page, "/api/meta", 15), 10)
        page.clock.fast_forward(120_000)
        until(page, "LIGHT_INFLIGHT===null")
        self.assertEqual(self.looks(page, "/api/meta", 15), 3)


class NewestBuildStays(BuiltDocuments):
    """The manuscript ms, open beside a second LaTeX document (sup), is built again while one of the page's reads of it
    is late or lost. The page's own timers are off: each light poll is the test's, so what one poll does is what is
    read."""

    # What the page says of the build on screen: the meta's, the first page picture's, the count taken as processed.
    SHOWN = (
        "()=>({meta:META.pages_build,picture:new URL(document.querySelector('#p1 img').src).pathname.split('/')[2],"
        "seq:BUILD.lastSeq})"
    )
    DONE = "PDF 재빌드 완료"
    LOST = "화면 정보 읽기 실패"

    def setUp(self):
        """The two documents, and what a test asks to happen to the page's reads."""
        super().setUp()
        self.on_full_meta = None  # what to do with the next full meta read of ms: a function of its route, used once
        self.full_reads = 0
        self.lost_polls = 0  # how many of the page's next build polls of ms lose their answer

    def finish_build(self, seq=5, name=BUILD2):
        """A build of ms finishes: its pages are on screen first, then it is counted (builds/run.py finish_build)."""
        viewer_build(self.ms, name)
        self.count(self.ms, seq)

    def route(self, route):
        """Count the page's full meta reads of ms and hand the next one to on_full_meta when a test set it; lose the
        build polls a test asked to lose."""
        address = urlparse(route.request.url)
        query = parse_qs(address.query)
        if address.path == "/api/build" and query.get("doc") == ["ms"] and self.lost_polls:
            self.lost_polls -= 1
            return route.abort("connectionreset")
        if address.path == "/api/meta" and query.get("doc") == ["ms"] and "light" not in query:
            self.full_reads += 1
            act, self.on_full_meta = self.on_full_meta, None
            if act:
                return act(route)
        return super().route(route)

    def shows(self, page, build, seq):
        """Assert that the page's meta, page pictures and processed count are of build, the seq-th."""
        self.assertEqual(page.evaluate(self.SHOWN), {"meta": build, "picture": build, "seq": seq})

    def test_a_meta_made_before_a_build_and_delivered_after_it_does_not_bring_the_old_pages_back(self):
        """Back on ms, the switch's background read is answered at once but delivered late. Meanwhile a build finishes
        and the poll draws it. The late answer changes nothing, then or at the next poll."""
        page = self.view()
        self.to(page, "sup")
        settle(page)
        held = []
        self.on_full_meta = lambda route: held.append((route, self.answer(route.request)))
        self.to(page, "ms")
        until(page, "BUILD.inflight===null")
        page.wait_for_timeout(100)
        self.assertEqual(len(held), 1)
        self.finish_build()
        page.evaluate("pollLight()")
        until(page, "META.pages_build===%s&&BUILD.inflight===null" % json.dumps(BUILD2))
        route, answer = held[0]
        route.fulfill(**answer)
        settle(page)
        self.shows(page, BUILD2, 5)
        self.poll(page)
        self.shows(page, BUILD2, 5)

    def test_a_switch_whose_answer_is_cut_off_says_so_and_keeps_the_document_on_screen(self):
        """The connection drops in the middle of the answer that names sup's pages. ms stays on screen with its pages, the
        status line says that sup could not be opened, and its [다시 시도] opens it. The switch used to go on with no
        answer at all: an empty screen, and not a word."""
        page = self.view()
        page.evaluate(
            """()=>{const real=window.fetch; let cut=1; window.fetch=(url,init)=>{
              if(!cut||!String(url).startsWith('/api/meta?doc=sup')) return real(url,init);
              cut--; return Promise.resolve(new Response(new ReadableStream({start(body){
                body.enqueue(new TextEncoder().encode('{"kind":"tex","pages":[')); body.error(new TypeError('Failed to fetch'));}}),
                {status:200,headers:{'Content-Type':'application/json'}}));};}"""
        )
        page.evaluate("()=>{void switchDoc('sup').catch(()=>{});}")
        until(page, "LINE.some(n=>n.title==='문서 열기 실패')")
        self.assertEqual(page.evaluate("[DOC,META.doc,document.querySelectorAll('#doc .pg').length]"), ["ms", "ms", 2])
        page.evaluate("noticeAct(LINE.find(n=>n.title==='문서 열기 실패').n)")
        until(page, "DOC==='sup'&&META.doc==='sup'")

    def test_a_lost_read_of_a_new_build_is_asked_again_by_each_poll_and_said_done_only_once_shown(self):
        """This tab's rebuild finishes and its meta read is lost twice: the line says the read failed, not that the
        rebuild is done, and each poll asks once more. The read that comes through draws the build, ends the failure
        and says the rebuild done, once."""
        page = self.view()
        page.evaluate("BUILD.asked=true")
        self.finish_build()
        self.full_reads = 0
        for reads in (1, 2):
            self.on_full_meta = lambda route: route.abort("connectionreset")
            self.poll(page)
            self.assertEqual(self.full_reads, reads)
            line = self.said(page)
            self.assertFalse(any(self.DONE in text for text in line), line)
            self.assertEqual(sum(self.LOST in text for text in line), 1, line)
            self.shows(page, BUILD1, 4)
        self.poll(page)
        self.shows(page, BUILD2, 5)
        line = self.said(page)
        self.assertEqual([sum(words in text for text in line) for words in (self.DONE, self.LOST)], [1, 0], line)
        page.evaluate("LINE.slice().forEach(n=>endNotice(n,true))")
        self.poll(page)
        self.assertEqual((self.full_reads, self.said(page)), (3, []))

    def test_a_build_poll_without_an_answer_is_given_up_and_the_next_one_shows_the_build(self):
        """A connection that went without a word leaves a build poll with no answer. One poll is out at a time, so the
        poll is given up after a read's wait; until then nothing would say that a build runs or has ended."""
        page = self.view()
        held = []
        page.evaluate("API_WAIT.READ=200")
        page.route("**/api/build?*", lambda route: held.append(route))
        page.evaluate("()=>{void pollBuild();}")
        until(page, lambda: held)
        page.unroute("**/api/build?*")
        self.finish_build()
        until(page, "BUILD.inflight===null")
        self.poll(page)
        self.shows(page, BUILD2, 5)

    def test_a_failed_builds_panel_opens_once_the_lost_read_came_through(self):
        """A build that failed keeps the pages. Its lost read is asked again as any build's is, and its panel opens then;
        closed, it stays closed at the next poll."""
        page = self.view()
        self.count(self.ms, 5, "fail")
        self.on_full_meta = lambda route: route.abort("connectionreset")
        self.poll(page)
        self.assertTrue(page.locator("#build-err").is_hidden())
        self.poll(page)
        self.shows(page, BUILD1, 5)
        self.assertTrue(page.locator("#build-err").is_visible())
        page.evaluate("hideBuildErr()")
        self.poll(page)
        self.assertTrue(page.locator("#build-err").is_hidden())

    def test_leaving_after_a_lost_read_and_coming_back_shows_the_new_build(self):
        """The read of ms's new build is lost and the reader goes to sup: nothing of ms is drawn there. Back on ms, the
        new build shows."""
        page = self.view()
        self.finish_build()
        self.on_full_meta = lambda route: route.abort("connectionreset")
        self.poll(page)
        self.to(page, "sup")
        settle(page)
        self.poll(page)
        self.assertEqual(page.evaluate("[DOC,META.doc,META.pages_build,BUILD.lastSeq]"), ["sup", "sup", BUILD1, 4])
        self.to(page, "ms")
        settle(page)
        self.shows(page, BUILD2, 5)

    def test_an_earlier_builds_copy_shown_without_a_connection_gives_way_once_the_server_answers(self):
        """The switch back to ms is answered with an earlier build than the page had shown, as the copy kept in this
        browser is while the connection is gone (offline/flow.ts offKeptMeta). It is drawn - its files are here - and
        the first poll the server answers brings the newest build back."""
        page = self.view()
        copies = []

        def keep(route):
            """Keep the answer of the first build, and give it."""
            copies.append(self.answer(route.request))
            route.fulfill(**copies[0])

        self.on_full_meta = keep
        page.evaluate("refreshDoc()")
        settle(page)
        self.finish_build()
        self.poll(page)
        self.shows(page, BUILD2, 5)
        self.to(page, "sup")
        settle(page)
        self.on_full_meta = lambda route: route.fulfill(**copies[0])
        self.to(page, "ms")
        settle(page)
        self.assertEqual(page.evaluate("META.pages_build"), BUILD1)
        self.poll(page)
        self.shows(page, BUILD2, 5)

    def test_a_server_that_counts_its_builds_from_the_start_again_is_followed(self):
        """The server comes back without its build history: its first build counts 1, after the four this tab saw. It is
        drawn at the next poll, also when its read was lost once; and on a return to ms from sup, over the cached meta
        of the higher count."""
        page = self.view()
        self.finish_build(seq=1)
        self.on_full_meta = lambda route: route.abort("connectionreset")
        self.poll(page)
        self.shows(page, BUILD1, 4)
        self.poll(page)
        self.shows(page, BUILD2, 1)
        self.count(self.ms, 9)
        self.poll(page)
        page.evaluate("()=>{window.KEPT=META;}")
        self.to(page, "sup")
        settle(page)
        self.finish_build(seq=1, name="pages-20260926120000")
        page.evaluate("META_BY.set('ms',window.KEPT)")
        self.to(page, "ms")
        settle(page)
        self.poll(page)
        self.shows(page, "pages-20260926120000", 1)

    def test_a_rebuild_that_kept_the_pages_says_so_when_its_build_is_processed_late(self):
        """Back on ms from a server that lost its history, the first poll is lost and this tab's rebuild changes nothing.
        The poll that processes that build says it is unchanged, not that a rebuild is done."""
        page = self.view()
        self.to(page, "sup")
        settle(page)
        self.finish_build(seq=1)
        self.lost_polls = 1
        self.to(page, "ms")
        settle(page)
        with self.ms.bstate_lock:
            self.ms.bstate.update(unchanged=True)
        page.evaluate("BUILD.asked=true")
        self.poll(page)
        self.shows(page, BUILD2, 1)
        self.assertEqual(page.evaluate("[!!SHOWN_BUILD.unchanged,BUILD.asked]"), [True, False])
        self.assertFalse(any(self.DONE in text for text in self.said(page)), self.said(page))

    def test_a_return_to_a_server_that_lost_its_history_ends_the_failure_shown_before(self):
        """The fifth build of ms failed. While the reader is on sup the server comes back without its build history and
        its first build is good. Back on ms the first poll is lost; the next processes that build, so the failure is
        over: no chip, no panel."""
        page = self.view()
        self.count(self.ms, 5, "fail")
        self.poll(page)
        self.assertTrue(page.locator("#build-err").is_visible())
        page.evaluate("hideBuildErr()")
        self.assertTrue(page.locator("#build-err-chip").is_visible())
        self.to(page, "sup")
        settle(page)
        self.finish_build(seq=1)
        self.lost_polls = 1
        self.to(page, "ms")
        settle(page)
        self.assertEqual(self.lost_polls, 0)
        self.poll(page)
        self.shows(page, BUILD2, 1)
        self.assertEqual(
            page.evaluate("[SHOWN_BUILD.error,$('#build-err').hidden,$('#build-err-chip').hidden]"), [None, True, True]
        )


class OtherDocumentsFailures(BuiltDocuments):
    """What the status line says of the builds of a document that is not on screen."""

    FAILED, ERRORS = "부록 빌드 실패", "부록 빌드에 LaTeX 오류"

    def built(self, page, seq, state):
        """A build of sup ends in state, counted seq-th, and the page's next poll hears of it; returns the titles that
        speak of its failure."""
        self.count(self.sup, seq, state)
        self.poll(page)
        return self.failures(page)

    def failures(self, page):
        """The titles on the status line that speak of a failed build of sup."""
        return [t for t in page.evaluate("LINE.map(n=>n.title)") if t in (self.FAILED, self.ERRORS)]

    def test_each_failure_takes_the_place_of_the_one_before(self):
        """An author who builds sup again and again until it compiles leaves one line about it, of the last build."""
        page = self.view()
        self.assertEqual(self.built(page, 5, "ok_errors"), [self.ERRORS])
        self.assertEqual(self.built(page, 6, "ok_errors"), [self.ERRORS])
        self.assertEqual(self.built(page, 7, "fail"), [self.FAILED])

    def test_it_goes_once_the_document_builds_again(self):
        """The line says what is true: a build of sup that succeeded has no failure to open."""
        page = self.view()
        self.assertEqual(self.built(page, 5, "fail"), [self.FAILED])
        self.assertEqual(self.built(page, 6, "ok"), [])

    def test_it_goes_once_the_document_is_on_screen(self):
        """Opened by its tab instead of the message's [열기]: the error panel says it there, and the line no more."""
        page = self.view()
        self.assertEqual(self.built(page, 5, "fail"), [self.FAILED])
        self.to(page, "sup")
        settle(page)
        self.assertEqual(self.failures(page), [])


class NeverBuilt(BuiltDocuments):
    """A third LaTeX document (new) whose first and only build failed: it has no page, and no PDF of an earlier build."""

    def setUp(self):
        """Add new to the two documents: no build on screen, one finished build counted, failed."""
        super().setUp()
        (self.main.parent / "new.tex").write_text(self.main.read_text(encoding="utf-8"), encoding="utf-8")
        docs = startup_documents.make_docs(
            ["ms=본문:main.tex", "sup=부록:sup.tex", "new=새 글:new.tex"], self.main.parent, ps.APP.C.paths
        )
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.count(docs[0], 4)
        self.count(docs[1], 4)
        self.count(docs[2], 1, "fail")

    def opened(self, lang="ko", **device):
        """The viewer gone from ms to new, with new's build state read and drawn."""
        page = self.open(0, lang=lang, **device)
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.to(page, "new")
        until(page, "SHOWN_BUILD.error!==null&&BUILD.inflight===null")
        settle(page)
        self.assertEqual(page.evaluate("[META.pages.length,document.querySelectorAll('#doc .pg').length]"), [0, 0])
        return page

    def test_a_failed_first_build_says_that_there_is_no_pdf_yet(self):
        """The error panel's title and the phone's status line name an earlier PDF only where one is on screen: with no
        build before the failed one they say that there is none, in both languages."""
        phone = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}
        for lang, title, line in (
            ("ko", "빌드 실패 — 아직 PDF가 없습니다", "빌드 실패 · 아직 PDF가 없습니다"),
            ("en", "Build failed — there is no PDF yet", "Build failed · no PDF yet"),
        ):
            with self.subTest(lang=lang):
                self.assertEqual(
                    self.opened(lang).evaluate("document.querySelector('#build-err b').textContent"), title
                )
                self.assertIn(line, self.opened(lang, **phone).evaluate("document.querySelector('#status').innerText"))

    def test_a_document_without_a_pdf_asks_for_none_and_says_so_in_its_outline(self):
        """No request goes out for new's PDF, so nothing says that its pages are shown as images, and the outline says
        that there is no PDF instead of being read for ever. Back on ms, which has pages, its PDF is asked for again."""
        asked = []
        page = self.open(0)
        page.on("request", lambda request: "/pdf?" in request.url and asked.append(request.url.split("doc=")[-1]))
        page.evaluate("clearInterval(LIGHT_TIMER)")
        self.to(page, "new")
        settle(page)
        self.assertEqual(page.evaluate(OUTLINE_SAYS), "아직 PDF가 없습니다.")
        self.assertEqual((asked, page.evaluate("document.querySelector('#vec-chip').hidden")), ([], True))
        self.to(page, "sup")
        settle(page)
        self.assertEqual(asked, ["sup"])


class LostPdf(BuiltDocuments):
    """The pages of a document are on screen, but its PDF cannot be had from the server."""

    def test_an_outline_that_will_not_be_read_says_so(self):
        """The server fails to send sup's PDF, or PDF.js itself: the outline, which said it was being read, says that it
        could not be, both on the first document and after a switch."""
        for lost in ("**/pdf?*", "**/vendor/pdfjs/pdf.min.mjs*"):
            with self.subTest(lost=lost):
                page = self.open(0)
                page.route(lost, lambda route: route.fulfill(status=500, body="no"))
                page.reload()
                page.wait_for_function("typeof META!=='undefined'&&META&&DOC==='ms'")
                settle(page)
                self.assertEqual(page.evaluate(OUTLINE_SAYS), "이 PDF의 목차를 읽지 못했습니다.")
                self.to(page, "sup")
                settle(page)
                self.assertEqual(page.evaluate(OUTLINE_SAYS), "이 PDF의 목차를 읽지 못했습니다.")
