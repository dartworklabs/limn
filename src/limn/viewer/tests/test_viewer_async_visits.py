"""Keep delayed viewer requests from changing a later document visit."""

import json
import re
import shutil
import unittest

from helpers import JS_OFFLINE_STUBS, JS_UPDATE_STUBS, extract_js_fn, js_seams_wired, run_node

DOCUMENT_SEAMS = "documents/state-seams.ts"
COMPOSER_SEAMS = "composer/state-seams.ts"


class AsyncDocumentVisits(unittest.TestCase):
    """A response belongs to the document visit that sent its request."""

    def setUp(self):
        """Require Node to resolve the real viewer functions in a controlled order."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def test_rebuild_response_does_not_change_another_documents_panel(self):
        """A rebuild started on A cannot hide B's error or poll B when its POST finishes late."""
        js = "\n".join(
            [
                extract_js_fn("withDocQuery"),
                extract_js_fn("rebuild"),
                extract_js_fn("endpointUrl"),
                """
                let DOC='a',SWITCHSEQ=1; const BUILD={inflight:null};
                const nodes=new Map(),calls=[];
                let finish;
                function $(name){if(!nodes.has(name))nodes.set(name,{hidden:false});return nodes.get(name);}
                function api(endpoint,o){calls.push(endpointUrl(endpoint,o.id,o.query));return new Promise(resolve=>{finish=resolve;});}
                function pollBuild(){calls.push('poll:'+DOC);}
                function lineNote(){calls.push('said');}
                (async()=>{
                  const old=rebuild();DOC='b';SWITCHSEQ++;
                  finish({status:200});await old;
                  console.log(JSON.stringify({hidden:$('#build-err').hidden,calls}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"hidden": False, "calls": ["/api/rebuild?async=1&doc=a"]},
        )

    def test_old_light_poll_failure_keeps_current_connection_status(self):
        """A failed poll from A cannot mark B disconnected after the user switches."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC='a',SWITCHSEQ=1,POLL_FAILS=1;
                const lost={hidden:true};
                let fail;
                function withDocQuery(path){return path;}function notifyQuery(){return '';}
                function api(){return new Promise((resolve,reject)=>{fail=reject;});}
                function $(name){return lost;}
                (async()=>{
                  const old=pollLightOnce();DOC='b';SWITCHSEQ++;
                  fail(Error('offline'));await old;
                  console.log(JSON.stringify({hidden:lost.hidden,fails:POLL_FAILS}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"hidden": True, "fails": 1})

    def test_rebuild_wait_does_not_poll_after_document_switch(self):
        """A rebuild waiting for an earlier build poll cannot poll a document opened meanwhile."""
        js = "\n".join(
            [
                extract_js_fn("withDocQuery"),
                extract_js_fn("rebuild"),
                extract_js_fn("endpointUrl"),
                """
                let DOC='a',SWITCHSEQ=1;
                let release;
                const calls=[];
                const BUILD={inflight:new Promise(resolve=>{release=resolve;})};
                function $(name){return {hidden:false};}
                function api(endpoint,o){calls.push(endpointUrl(endpoint,o.id,o.query));return Promise.resolve({status:200});}
                function pollBuild(){calls.push('poll:'+DOC);}
                (async()=>{
                  const old=rebuild();await Promise.resolve();
                  DOC='b';SWITCHSEQ++;release();await old;
                  console.log(JSON.stringify(calls));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), ["/api/rebuild?async=1&doc=a"])

    def test_old_light_poll_success_keeps_current_connection_status(self):
        """A successful old poll cannot clear the current document's disconnected banner."""
        js = "\n".join(
            [
                JS_UPDATE_STUBS + extract_js_fn("pollLightOnce"),
                js_seams_wired(DOCUMENT_SEAMS),  # what documents asks the features above it, wired as js/main.ts does
                "function isMarkdownDoc(){return false;} function rendersInBrowser(){return false;}",  # every document here has pages (documents/state.ts)
                """
                let DOC='a',SWITCHSEQ=1,POLL_FAILS=2;
                const lost={hidden:false};
                let finish;
                function withDocQuery(path){return path;}function notifyQuery(){return '';}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                function $(name){return lost;}
                function notifyHandle(){}
                (async()=>{
                  const old=pollLightOnce();DOC='b';SWITCHSEQ++;
                  finish({data:{}});await old;
                  console.log(JSON.stringify({hidden:lost.hidden,fails:POLL_FAILS}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"hidden": False, "fails": 2})


class VisitLocalContinuations(unittest.TestCase):
    """Completed requests keep their server effects while leaving a later visit's local UI alone."""

    def setUp(self):
        """Require Node to control promise and timer completion order."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def _save_result(self, scenario):
        """Run the real save continuation with a controlled POST and observable local effects."""
        js = "\n".join(
            [
                JS_OFFLINE_STUBS,
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("composeOwns"),
                extract_js_fn("composeFields"),
                extract_js_fn("syncComposeSaveButtons"),
                extract_js_fn("findAll"),
                "class HTMLButtonElement { disabled = false; }",
                "function renderVerdictRow(){}",  # no verdict words here (verdict/flow-line.ts)
                "function topPinId(){return 0;}",  # the mark a lost answer is looked for above (app/state.ts)
                js_seams_wired(COMPOSER_SEAMS),  # the composer's seams, wired as js/main.ts does
                extract_js_fn("isApiError"),
                extract_js_fn("isRefusal"),
                extract_js_fn("savedPin"),
                extract_js_fn("savePin"),
                """
                let DOC='a',SWITCHSEQ=1; const COMPOSE={current:{doc:'a',file:'a.tex',page:1,lo:1,hi:1},box:{remove(){removes++;}},saving:false,picking:false};
                let KIND_NEW='fix',PINS=[],removes=0,clears=0,drafts=0,loads=0,drops=0,restores=0;
                const SECTION_SEEN={open:new Set()},ASSIGN_NEW={v:'agent'};
                let finish,undo;
                function $(name){return name==='#note'?{value:'note'}:new HTMLButtonElement();}
                const document={querySelectorAll:()=>[$('#btn-save')]};
                function isRegion(){return false;}function kindFor(){return 'line';}function figureFields(b){return b;}function figureRung(){return null;}
                function mentionHints(){return [];}function renderAssignNew(){}
                function composeAsk(mode){return {mode};} function assignOutcome(){return {kind:KIND_NEW,assignee:ASSIGN_NEW.v};}
                function selectionSnapshot(){return {};}
                function cancelSelection(){clears++;COMPOSE.current=null;}
                function syncDraft(){drafts++;}
                function savedDraftSnapshot(){return null;} function restoredDraftOwns(){return false;} function clearSavedDraft(){}
                function sentKey(){return '';} function sentDraft(){return null;} function keepSentDraft(){}
                function removeDraft(){} function isRestoredDraft(){return false;}
                function restoreSelection(){restores++;}
                function dropPin(){drops++;}
                function focusRun(){return {away:()=>false,stop(){}};}   // a retry's own focus watch (platform/notices.ts)
                function translateTemplate(s){return s;}function translate(s){return s;}const SAVE_SOURCE='composer-save';function endFailedSaves(){}function endNotice(){}
                function undoNote(place,msg,act){undo=act.fn;return null;}function settleChip(){}
                function loadPins(){loads++;return Promise.resolve();}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                const SUGGEST_DRAFT={on:false,text:'',base:null}; let META=null;   // no suggested edit (composer/flow-suggest.ts)
                function suggestOff(){return null;} function suggestForSave(){return null;} function suggestPending(){return false;}
                """,
                scenario,
            ]
        )
        return json.loads(run_node(js))

    def test_saved_pin_does_not_clear_a_later_visits_selection(self):
        """A saved pin refreshes all pins but leaves a new document's composer and draft untouched."""
        result = self._save_result(
            """
            (async()=>{
              const old=savePin();DOC='b';SWITCHSEQ++;
              COMPOSE.current={doc:'b',file:'b.tex',page:2};COMPOSE.box={remove(){removes++;}};
              finish({data:{id:8}});await old;undo();
              console.log(JSON.stringify({doc:COMPOSE.current.doc,pending:!!COMPOSE.box,removes,clears,drafts,loads,drops,restores}));
            })();
            """
        )
        self.assertEqual(
            result,
            {
                "doc": "b",
                "pending": True,
                "removes": 0,
                "clears": 0,
                "drafts": 0,
                "loads": 1,
                "drops": 1,
                "restores": 0,
            },
        )

    def test_saved_pin_does_not_clear_or_restore_new_selection_in_same_visit(self):
        """Save completion and undo affect the saved pin but leave a newer selection in the same document intact."""
        result = self._save_result(
            """
            (async()=>{
              const old=savePin();COMPOSE.current={doc:'a',newSelection:true};COMPOSE.box={remove(){removes++;}};
              finish({data:{id:8}});await old;undo();
              console.log(JSON.stringify({newSelection:COMPOSE.current.newSelection,pending:!!COMPOSE.box,removes,clears,drafts,loads,drops,restores}));
            })();
            """
        )
        self.assertEqual(
            result,
            {
                "newSelection": True,
                "pending": True,
                "removes": 0,
                "clears": 0,
                "drafts": 0,
                "loads": 1,
                "drops": 1,
                "restores": 0,
            },
        )

    def test_saved_pin_does_not_remove_new_pending_box(self):
        """A replacement drag box belongs to the newer selection even before its pick updates COMPOSE.current."""
        result = self._save_result(
            """
            (async()=>{
              const old=savePin();COMPOSE.box={newBox:true,remove(){removes++;}};
              finish({data:{id:8}});await old;undo();
              console.log(JSON.stringify({newBox:COMPOSE.box.newBox,removes,clears,drafts,loads,drops,restores}));
            })();
            """
        )
        self.assertEqual(
            result,
            {"newBox": True, "removes": 0, "clears": 0, "drafts": 0, "loads": 1, "drops": 1, "restores": 0},
        )

    def test_append_response_does_not_clear_a_new_selection(self):
        """An append still announces and refreshes its pin while preserving a selection made during the POST."""
        js = "\n".join(
            [
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("composeOwns"),
                extract_js_fn("composeFields"),
                extract_js_fn("syncComposeSaveButtons"),
                extract_js_fn("findAll"),
                "class HTMLButtonElement { disabled = false; }",
                "function renderVerdictRow(){}",  # no verdict words here (verdict/flow-line.ts)
                extract_js_fn("isViewer"),
                extract_js_fn("viewerBlocked"),
                js_seams_wired(COMPOSER_SEAMS),  # the composer's seams, wired as js/main.ts does
                extract_js_fn("appendToPin"),
                """
                let DOC='a',SWITCHSEQ=1,PINS=[{id:7,note:'old'}]; const COMPOSE={current:{doc:'a'},box:{remove(){removed++;}}};
                const KIND_NEW='fix',ASSIGN_NEW={v:'agent',touched:false};
                function $(name){return name==='#note'?{value:'note'}:new HTMLButtonElement();}
                const document={querySelectorAll:()=>[$('#btn-save')]};
                let finish,removed=0,cleared=0,said=0,loads=0;
                function api(){return new Promise(resolve=>{finish=resolve;});}
                function cancelSelection(){cleared++;COMPOSE.current=null;}
                const META=null;
                function syncDraft(){} function savedDraftSnapshot(){return null;}
                function restoredDraftOwns(){return false;} function clearSavedDraft(){}
                function sentKey(){return '';} function sentDraft(){return null;} function keepSentDraft(){}
                function removeDraft(){} function isRestoredDraft(){return false;}
                function undoNote(){said++;return null;}function settleChip(){}function translateTemplate(s){return s;}function translate(s){return s;}
                function loadPins(){loads++;return Promise.resolve();}
                function undoAppend(){} function mentionHints(){return [];}
                const SUGGEST_DRAFT={on:false,text:'',base:null}; function suggestPending(){return false;}   // no suggested edit (composer/flow-suggest.ts)
                (async()=>{
                  const old=appendToPin(7,'new');COMPOSE.current={doc:'a',newSelection:true};
                  COMPOSE.box={remove(){removed++;}};
                  finish({data:{pin:{rev:2}}});await old;
                  console.log(JSON.stringify({newSelection:COMPOSE.current.newSelection,pending:!!COMPOSE.box,removed,cleared,said,loads}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"newSelection": True, "pending": True, "removed": 0, "cleared": 0, "said": 1, "loads": 1},
        )

    def test_failed_drop_restores_global_pin_without_restoring_old_document_rows(self):
        """A failed optimistic delete restores the pin globally and derives the active document's rows."""
        js = "\n".join(
            [
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("dropPin"),
                extract_js_fn("pinState"),
                "const DELETING=new Map(),API_WAIT={SAVE:10000};",
                extract_js_fn("isApiError"),
                extract_js_fn("endpointUrl"),
                """
                let DOC='a',SWITCHSEQ=1,PINS_APPLIED_SEQ=0,OPEN_ALL=[{id:1,doc:'a'},{id:2,doc:'b'}],PINS=[OPEN_ALL[0]]; const EDITOR={current:null,saving:false};
                let fail,draws=0,marksCount=0,loads=0;
                function pdoc(p){return p.doc;}
                function drawPins(){draws++;}function marks(){marksCount++;}function $(){return {};}function drawnBefore(){return null;}
                function markMine(){}function findAnyPin(){return null;}function sourceOk(){}const DROPPED=[];
                function api(){return new Promise((resolve,reject)=>{fail=reject;});}
                function loadPins(){loads++;return Promise.resolve(false);}
                (async()=>{
                  const old=dropPin(1,false);DOC='b';SWITCHSEQ++;PINS=[OPEN_ALL[0]];
                  fail(Error('offline'));await old;
                  console.log(JSON.stringify({all:OPEN_ALL.map(p=>p.id),here:PINS.map(p=>p.id),loads}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"all": [1, 2], "here": [2], "loads": 1})

    def test_failed_drop_restores_only_its_pin_when_another_drop_is_pending(self):
        """A failed optimistic delete leaves a concurrent successful delete hidden if refresh fails."""
        js = "\n".join(
            [
                extract_js_fn("dropPin"),
                extract_js_fn("pinState"),
                "const DELETING=new Map(),API_WAIT={SAVE:10000};",
                extract_js_fn("isApiError"),
                extract_js_fn("endpointUrl"),
                """
                let DOC='a',PINS_APPLIED_SEQ=0;
                let OPEN_ALL=[{id:1,doc:'a'},{id:2,doc:'a'},{id:3,doc:'a'}],PINS=OPEN_ALL; const EDITOR={current:null,saving:false};
                const pending={};let loads=0;
                function pdoc(p){return p.doc;}
                function drawPins(){}function marks(){}function markMine(){}function findAnyPin(){return null;}function sourceOk(){}const DROPPED=[];
                function translateTemplate(s){return s;}function undoNote(){}function quietNote(){}function restorePin(){}function $(){return {};}function drawnBefore(){return null;}
                function api(endpoint,o){const id=Number(endpointUrl(endpoint,o.id,o.query).split('/')[3]);return new Promise((resolve,reject)=>{pending[id]={resolve,reject};});}
                function loadPins(){loads++;return Promise.resolve(false);}
                (async()=>{
                  const first=dropPin(1,false),second=dropPin(2,false);
                  pending[1].reject(Error('offline'));await first;
                  const afterFailure=OPEN_ALL.map(p=>p.id);
                  pending[2].resolve({data:{}});await second;
                  console.log(JSON.stringify({afterFailure,all:OPEN_ALL.map(p=>p.id),here:PINS.map(p=>p.id),loads}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"afterFailure": [1, 3], "all": [1, 3], "here": [1, 3], "loads": 2},
        )

    def test_save_edit_result_does_not_replace_new_editor(self):
        """An edit POST still refreshes pins but cannot close a replacement editor."""
        js = "\n".join(
            [
                extract_js_fn("editorOwns"),
                extract_js_fn("editNote"),
                extract_js_fn("findElement"),
                "class HTMLTextAreaElement {}",
                extract_js_fn("editFields"),
                extract_js_fn("syncEditSaveButton"),
                extract_js_fn("findMaybe"),
                extract_js_fn("pinState"),
                "class HTMLElement {}",  # the save button's class (syncEditSaveButton checks it)
                extract_js_fn("isRefusal"),
                extract_js_fn("noteChanged"),
                extract_js_fn("saveEdit"),
                """
                let DOC='a',SWITCHSEQ=1;
                const first={id:1,base_rev:1,lo:1,hi:1,orig:{note:'old',lo:1,hi:1},sg:{on:false,text:'',base:null,had:null},el:{querySelector(){return Object.assign(new HTMLTextAreaElement(),{value:'changed'});}}};
                const EDITOR={current:first,saving:false};let finish,loads=0,said=0;
                function viewerBlocked(){return false;}
                function suggestForEdit(){return undefined;} function suggestOff(){return null;} function editDocKind(){return undefined;}
                function suggestOfPin(){return {on:false,text:'',base:null,had:null};}   // no suggested edit (composer/flow-suggest.ts)
                function mentionHints(){return [];}function quietNote(){said++;}function bannerNote(){said++;}function translateTemplate(s){return s;}
                function loadPins(){loads++;return Promise.resolve();}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                (async()=>{
                  const old=saveEdit();EDITOR.current={id:2,newEditor:true,el:first.el};
                  finish({status:200,data:{pin:{id:1}}});await old;
                  console.log(JSON.stringify({id:EDITOR.current.id,newEditor:EDITOR.current.newEditor,loads,said,saving:EDITOR.saving}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"id": 2, "newEditor": True, "loads": 1, "said": 1, "saving": False},
        )

    def test_save_edit_conflict_after_document_switch_refreshes_owned_editor(self):
        """A dirty card that survives A→B receives the conflict revision before another save."""
        js = "\n".join(
            [
                extract_js_fn("editorOwns"),
                extract_js_fn("editNote"),
                extract_js_fn("findElement"),
                "class HTMLTextAreaElement {}",
                extract_js_fn("editFields"),
                extract_js_fn("syncEditSaveButton"),
                extract_js_fn("findMaybe"),
                extract_js_fn("pinState"),
                "class HTMLElement {}",  # the save button's class (syncEditSaveButton checks it)
                extract_js_fn("isRefusal"),
                extract_js_fn("noteChanged"),
                extract_js_fn("cardBaseline"),
                extract_js_fn("takeStored"),
                extract_js_fn("editDirty"),
                extract_js_fn("isQuestion"),
                extract_js_fn("saveEdit"),
                """
                let DOC='a',SWITCHSEQ=1;
                const first={id:1,base_rev:1,lo:1,hi:1,orig:{note:'old',lo:1,hi:1},sg:{on:false,text:'',base:null,had:null},el:{querySelector(){return Object.assign(new HTMLTextAreaElement(),{value:'changed'});}}};
                const EDITOR={current:first,saving:false};let finish,loads=0,snips=0,said=0;
                function viewerBlocked(){return false;}
                function suggestForEdit(){return undefined;} function suggestOff(){return null;} function editDocKind(){return undefined;}
                function suggestOfPin(){return {on:false,text:'',base:null,had:null};}   // no suggested edit (composer/flow-suggest.ts)
                function mentionHints(){return [];}function quietNote(){said++;}function bannerNote(){said++;}function editTheirs(){said++;}
                function loadPins(){loads++;return Promise.resolve();}
                function assigneeOf(){return 'agent';}function editSnip(){snips++;}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                (async()=>{
                  const old=saveEdit();DOC='b';SWITCHSEQ++;
                  finish({status:409,data:{pin:{rev:2,lo:4,hi:5,file:'new.tex',note:'remote'}}});await old;
                  console.log(JSON.stringify({rev:EDITOR.current.base_rev,lo:EDITOR.current.lo,snips,loads,said}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"rev": 2, "lo": 4, "snips": 1, "loads": 1, "said": 1})

    def test_save_edit_success_after_same_document_revisit_closes_owned_editor(self):
        """A saved card that survives A→B→A closes when its successful POST completes."""
        js = "\n".join(
            [
                extract_js_fn("editorOwns"),
                extract_js_fn("editNote"),
                extract_js_fn("findElement"),
                "class HTMLTextAreaElement {}",
                extract_js_fn("editFields"),
                extract_js_fn("syncEditSaveButton"),
                extract_js_fn("findMaybe"),
                extract_js_fn("pinState"),
                "class HTMLElement {}",  # the save button's class (syncEditSaveButton checks it)
                extract_js_fn("isRefusal"),
                extract_js_fn("noteChanged"),
                extract_js_fn("saveEdit"),
                """
                let DOC='a',SWITCHSEQ=1;
                const card={id:1,base_rev:1,lo:1,hi:1,orig:{note:'old',lo:1,hi:1},sg:{on:false,text:'',base:null,had:null},el:{querySelector(){return Object.assign(new HTMLTextAreaElement(),{value:'changed'});}}};
                const EDITOR={current:card,saving:false};let finish,loads=0,said=0;
                function viewerBlocked(){return false;}
                function suggestForEdit(){return undefined;} function suggestOff(){return null;} function editDocKind(){return undefined;}
                function suggestOfPin(){return {on:false,text:'',base:null,had:null};}   // no suggested edit (composer/flow-suggest.ts)
                function mentionHints(){return [];}function quietNote(){said++;}function bannerNote(){said++;}function translateTemplate(s){return s;}
                function loadPins(){loads++;return Promise.resolve();}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                (async()=>{
                  const old=saveEdit();DOC='b';SWITCHSEQ++;DOC='a';SWITCHSEQ++;
                  finish({status:200,data:{pin:{id:1}}});await old;
                  console.log(JSON.stringify({kept:EDITOR.current===card,loads,said,saving:EDITOR.saving}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"kept": False, "loads": 1, "said": 1, "saving": False})

    def test_repick_result_does_not_cancel_new_repick(self):
        """A completed location change keeps global feedback and leaves a later repick in place."""
        js = "\n".join(
            [
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                js_seams_wired(COMPOSER_SEAMS),  # the composer's seams, wired as js/main.ts does
                extract_js_fn("isRefusal"),
                extract_js_fn("applyRepick"),
                extract_js_fn("lineRange"),
                """
                let DOC='a',SWITCHSEQ=1;
                const prior={id:1,cand:{file:'a.tex',page:1,lo:2,hi:3,kind:'line'}};
                let REPICK=prior,finish,loads=0,said=0,cancels=0,snips=0;
                const EDITOR={current:{id:1,base_rev:1,orig:{lo:1,hi:1}},saving:false};
                function levelOf(){return null;}function isRegion(){return false;}function figureFields(b){return b;}function repickElement(){return null;}function pinPlace(p){return {page:p.page};}
                function translateTemplate(s){return s;}function quietNote(){said++;}function bannerNote(){said++;}
                function cancelRepick(){cancels++;REPICK=null;}
                function editSnip(){snips++;}function loadPins(){loads++;return Promise.resolve();}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                (async()=>{
                  const old=applyRepick();REPICK={id:2,cand:{}};EDITOR.current={id:2,base_rev:1};
                  finish({status:200,data:{pin:{id:1,rev:2,lo:2,hi:3,file:'a.tex'}}});await old;
                  console.log(JSON.stringify({repick:REPICK.id,edit:EDITOR.current.id,cancels,snips,loads,said}));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"repick": 2, "edit": 2, "cancels": 0, "snips": 0, "loads": 1, "said": 1},
        )

    def test_repick_success_is_read_out_naming_the_page_the_mark_is_on_now(self):
        """A re-placed figure region whose element the server found on another page is read out with that page (pinPlace),
        not with the page it was first placed on; a pin without a found element keeps its own page."""
        for pin, expected_page in (
            ({"id": 1, "rev": 2, "page": 1, "mark": [0.1, 0.1, 0.2, 0.2], "mark_page": 3}, 3),
            ({"id": 1, "rev": 2, "page": 1}, 1),
        ):
            with self.subTest(pin=pin):
                js = "\n".join(
                    [
                        extract_js_fn("captureVisit"),
                        extract_js_fn("currentVisit"),
                        extract_js_fn("isFrac"),
                        extract_js_fn("hasMark"),
                        extract_js_fn("pinPlace"),
                        js_seams_wired(COMPOSER_SEAMS),  # the composer's seams, wired as js/main.ts does
                        extract_js_fn("isRefusal"),
                        extract_js_fn("applyRepick"),
                        extract_js_fn("lineRange"),
                        """
                        let DOC='a',SWITCHSEQ=1;
                        let REPICK={id:1,cand:{page:1,kind:'region',frac:[0,0,1,1]}};
                        const EDITOR={current:null,saving:false}; const SAID=[];
                        function levelOf(){return null;}function isRegion(){return true;}function figureFields(b){return b;}function repickElement(){return null;}
                        function translateTemplate(s,v){return s.replace(/\\{(\\w+)\\}/g,(m,k)=>v[k]);}function quietNote(m){SAID.push(m);}
                        function cancelRepick(){REPICK=null;}function editSnip(){}function loadPins(){return Promise.resolve();}
                        function api(){return Promise.resolve({status:200,data:{pin:PIN}});}
                        (async()=>{await applyRepick(); console.log(JSON.stringify(SAID));})();
                        """.replace("PIN", json.dumps(pin)),
                    ]
                )
                self.assertEqual(json.loads(run_node(js)), [f"핀 #1 위치를 쪽 {expected_page} 영역 로 바꿨습니다"])

    def test_repick_reply_updates_the_same_editor_after_document_switch(self):
        """A dirty editor kept across documents receives the relocation revision without reviving its banner, and after a
        refusal the pin as it is stored (takeStored)."""
        for status, pin, expected_lo, expected_snips in (
            (200, {"id": 1, "rev": 2, "lo": 2, "hi": 3, "file": "a.tex"}, 2, 1),
            (409, {"id": 1, "rev": 2, "lo": 4, "hi": 5, "file": "a.tex"}, 4, 1),
        ):
            with self.subTest(status=status):
                js = "\n".join(
                    [
                        extract_js_fn("captureVisit"),
                        extract_js_fn("currentVisit"),
                        js_seams_wired(COMPOSER_SEAMS),  # the composer's seams, wired as js/main.ts does
                        extract_js_fn("isRefusal"),
                        extract_js_fn("applyRepick"),
                        extract_js_fn("lineRange"),
                        """
                        let DOC='a',SWITCHSEQ=1;
                        const prior={id:1,cand:{file:'a.tex',page:1,lo:2,hi:3,kind:'line'}};
                        let REPICK=prior,finish,loads=0,said=0,cancels=0,snips=0;
                        const card={id:1,base_rev:1,lo:1,hi:1,orig:{lo:1,hi:1}};
                        const EDITOR={current:card,saving:false};
                        function levelOf(){return null;}function isRegion(){return false;}function figureFields(b){return b;}function repickElement(){return null;}function pinPlace(p){return {page:p.page};}
                        function translateTemplate(s){return s;}function quietNote(){said++;}function bannerNote(){said++;}
                        function cancelRepick(){cancels++;REPICK=null;}
                        function editSnip(){snips++;}function loadPins(){loads++;return Promise.resolve();}
                        function takeStored(card,pin){card.base_rev=pin.rev;card.lo=pin.lo;card.hi=pin.hi;}
                        function api(){return new Promise(resolve=>{finish=resolve;});}
                        (async()=>{
                          const pending=applyRepick();DOC='b';SWITCHSEQ++;cancelRepick();
                          finish(RESPONSE);await pending;
                          console.log(JSON.stringify({same:EDITOR.current===card,rev:card.base_rev,lo:card.lo,
                            banner:REPICK,cancels,snips,loads,said}));
                        })();
                        """.replace("RESPONSE", json.dumps({"status": status, "data": {"pin": pin}})),
                    ]
                )
                self.assertEqual(
                    json.loads(run_node(js)),
                    {
                        "same": True,
                        "rev": 2,
                        "lo": expected_lo,
                        "banner": None,
                        "cancels": 1,
                        "snips": expected_snips,
                        "loads": 1,
                        "said": 1,
                    },
                )

    def test_old_snippet_response_cannot_redraw_new_selection(self):
        """A snippet response after a document switch leaves the new selection's text and DOM unchanged."""
        js = "\n".join(
            [
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("shownBuild"),
                extract_js_fn("rangeRole"),
                extract_js_fn("stillOwns"),
                extract_js_fn("rangeKey"),
                extract_js_fn("awaitsAnswer"),
                extract_js_fn("sourceReads"),
                extract_js_fn("refetchSnip"),
                """
                const META={pages_build:'b1'}, REPICK=null, SNIPPET_TIMERS=new Map(), RANGE_ASKED=new WeakMap();
                let DOC='a',SWITCHSEQ=1; const COMPOSE={current:{doc:'a',file:'a.tex',lo:1,hi:1,snippet:'old'}}; const EDITOR={current:null,saving:false};
                let fire,finish,renders=0;
                function clearTimeout(){}function setTimeout(fn){fire=fn;return 1;}
                function withDocQuery(path){return path;}function api(){return new Promise(resolve=>{finish=resolve;});}
                (async()=>{
                  const prior=COMPOSE.current;refetchSnip(prior,()=>{renders++;});
                  const request=fire();DOC='b';SWITCHSEQ++;COMPOSE.current={doc:'b',file:'b.tex',lo:1,hi:1,snippet:'new'};
                  finish({data:{lo:1,hi:1,snippet:'stale'}});await request;
                  console.log(JSON.stringify({old:prior.snippet,current:COMPOSE.current.snippet,renders}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"old": "old", "current": "new", "renders": 0})

    def test_a_question_is_out_only_for_the_visit_that_will_take_its_answer(self):
        """While a range's question is out its redraws leave the range alone (awaitsAnswer). After leaving the document and
        coming back the answer will be dropped, so the range counts as not asked; and that dropped answer does not take
        the mark off the question the new visit has sent since."""
        js = "\n".join(
            [
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("shownBuild"),
                extract_js_fn("rangeRole"),
                extract_js_fn("stillOwns"),
                extract_js_fn("sameVersion"),
                extract_js_fn("rangeKey"),
                extract_js_fn("awaitsAnswer"),
                extract_js_fn("sourceReads"),
                extract_js_fn("refetchSnip"),
                """
                const META={pages_build:'b1'}, REPICK=null, SNIPPET_TIMERS=new Map(), RANGE_ASKED=new WeakMap();
                let DOC='a',SWITCHSEQ=1; const EDITOR={current:null,saving:false};
                const COMPOSE={current:{doc:'a',file:'a.tex',lo:1,hi:1,snippet:'old'}};
                const answers=[]; let fire;
                function clearTimeout(){}function setTimeout(fn){fire=fn;return 1;}function takeRangeBoxes(){}
                function withDocQuery(path){return path;}function api(){return new Promise(resolve=>{answers.push(resolve);});}
                (async()=>{
                  const pick=COMPOSE.current, due=()=>awaitsAnswer(pick,'b1'), answer={data:{lo:1,hi:1,snippet:'new'}};
                  const seen={before:due()};
                  refetchSnip(pick,()=>{});const first=fire();seen.out=due();
                  SWITCHSEQ+=2;seen.back=due();
                  refetchSnip(pick,()=>{});const second=fire();seen.again=due();
                  answers[0](answer);await first;seen.dropped=due();
                  answers[1](answer);await second;seen.answered=due();
                  console.log(JSON.stringify(seen));
                })();
                """,
            ]
        )
        self.assertEqual(
            json.loads(run_node(js)),
            {"before": False, "out": True, "back": False, "again": True, "dropped": True, "answered": False},
        )

    def test_nudged_snippet_updates_a_surviving_editor_after_document_switch(self):
        """A dirty edit card keeps its range snippet when the user switches documents during the read."""
        js = "\n".join(
            [
                extract_js_fn("captureVisit"),
                extract_js_fn("currentVisit"),
                extract_js_fn("shownBuild"),
                extract_js_fn("rangeRole"),
                extract_js_fn("stillOwns"),
                extract_js_fn("sameVersion"),
                extract_js_fn("rangeKey"),
                extract_js_fn("awaitsAnswer"),
                extract_js_fn("sourceReads"),
                extract_js_fn("refetchSnip"),
                """
                const META={pages_build:'b1'}, REPICK=null, SNIPPET_TIMERS=new Map(), RANGE_ASKED=new WeakMap();
                let DOC='a',SWITCHSEQ=1;
                const COMPOSE={current:null};
                const card={doc:'a',file:'a.tex',lo:2,hi:3,snippet:'old'};
                const EDITOR={current:card,saving:false};
                let fire,finish,renders=0;
                function clearTimeout(){}function setTimeout(fn){fire=fn;return 1;}
                function withDocQuery(path){return path;}
                function api(){return new Promise(resolve=>{finish=resolve;});}
                (async()=>{
                  refetchSnip(card,()=>{renders++;});const request=fire();
                  DOC='b';SWITCHSEQ++;
                  finish({data:{lo:2,hi:3,snippet:'new range'}});await request;
                  console.log(JSON.stringify({same:EDITOR.current===card,snippet:card.snippet,renders}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"same": True, "snippet": "new range", "renders": 1})

    def test_revision_import_finishing_after_switch_does_not_start_pdf(self):
        """A late PDF.js module import cannot attach a loading task to another document's revision view."""
        source, n = re.subn(
            r"await importPdfLibrary\(\)",
            "await delayedImport()",
            extract_js_fn("loadRevisionPdf"),
        )
        self.assertEqual(n, 1, "loadRevisionPdf no longer awaits the PDF.js import by that call")
        js = "\n".join(
            [
                source,
                extract_js_fn("revisionStart"),
                extract_js_fn("findElement"),
                """
                class HTMLElement{} class HTMLPreElement extends HTMLElement{}
                let DOC='a';const REVISION_VIEW={seq:1,commit:'head',target:null};
                const COMPARISON_SCOPE={whole:false,fallback:false},COMPARISON_PDF={loading:null};
                const VECTOR_PDF={lib:null},PDFJS_VERSION='test';
                let finishImport,opened=0;
                const statusBox={textContent:''},warningBox={hidden:true,open:false,querySelector(s){return s==='pre'?new HTMLPreElement():new HTMLElement();}};
                function $(name){return name==='#revision-status'?statusBox:warningBox;}
                function revisionPinFor(){return null;}
                function revisionCurrent(seq,k,id){return seq===REVISION_VIEW.seq&&k===DOC&&id===REVISION_VIEW.commit;}
                function api(){return Promise.resolve({data:{state:'ready',head:'head',warnings:[]}});}
                function withDocQuery(path){return path;}
                function fetch(){return Promise.resolve({ok:true,arrayBuffer:()=>Promise.resolve(new ArrayBuffer(1))});}
                function delayedImport(){return new Promise(resolve=>{finishImport=resolve;});}
                (async()=>{
                  const old=loadRevisionPdf('head',1,'a');
                  for(let i=0;i<8&&!finishImport;i++)await Promise.resolve();
                  DOC='b';REVISION_VIEW.seq++;
                  finishImport({GlobalWorkerOptions:{},getDocument(){opened++;return {promise:Promise.resolve({})};}});
                  await old;console.log(JSON.stringify({opened,loading:COMPARISON_PDF.loading}));
                })();
                """,
            ]
        )
        self.assertEqual(json.loads(run_node(js)), {"opened": 0, "loading": None})
