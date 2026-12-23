"""Reading a map pin after a figure reorder, an element rename or a deletion."""

from urllib.parse import urlparse

import helpers_figure
from helpers import blank_png, minimal_pdf, ps
from helpers_access import ALICE
from helpers_browser import BrowserBase, settle


class ReadingFigure(BrowserBase):
    """A new build swaps B2 and B3. The calendar's July cell has a new ID."""

    WHO = ALICE

    def setUp(self):
        super().setUp()
        _, fig, _ = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        self.fig = fig
        self.addCleanup(ps.APP.set_docs, None)
        new_map = helpers_figure.viewer_map()
        calendar, other = new_map["pages"]
        calendar["elements"][2]["id"] = "B2/calendar/july"
        calendar["elements"].append(
            {
                "id": "B2/chart/plot",
                "parent": "B2",
                "part": "Path",
                "frac": [0.3, 0.6, 0.4, 0.1],
                "src": {"file": "src/B2_calendar.py", "lo": 104, "hi": 105},
            }
        )
        calendar["page"], other["page"] = 2, 1
        new_map["pages"] = [other, calendar]
        helpers_figure.viewer_build(fig, helpers_figure.BUILD2, new_map)

    def route(self, route):
        """Let the real map resolve any requested pick."""
        path = urlparse(route.request.url).path
        if path == "/pdf" and getattr(self, "pdf_never_comes", False):
            return None
        if path == "/api/pick":
            return self.forward(route)
        return super().route(route)

    def test_a_lost_shape_is_shown_from_the_map_when_the_pdf_never_comes(self):
        """The element map places a renamed shape without the drawing's PDF, so a reader is not left waiting for it."""
        page = self.open(0)
        self.pdf_never_comes = True
        page.evaluate("() => switchDoc('fig')")
        page.wait_for_function("DOC === 'fig'")
        page.wait_for_timeout(300)
        page.evaluate("""() => {
          setReviewAll([{state:'review',doc:'fig',id:55,el_sync:'lost',page:1,est:true,frac:[0.48,0.2,0.04,0.08],
            el:{id:'old',path:['B2','B2/calendar','old'],part:'MonthCell',label:'7월',frac:[0.47,0.18,0.07,0.12]}}]);
          jumpPin(55);
        }""")
        page.wait_for_selector('#p2 .reading-passage[data-pin="55"]', timeout=6000)
        self.assertIsNone(page.evaluate("VECTOR_PDF.doc"))

    def test_renamed_cell_and_missing_cell_on_a_reordered_page(self):
        """A different label at the same box cannot stand in for a deleted cell."""
        page = self.open(0)
        page.evaluate("() => switchDoc('fig')")
        settle(page)
        answer = page.evaluate(
            """async () => {
              const old = {page:1,doc:'fig',est:true,el_sync:'lost',id:55,
                frac:[0.48,0.2,0.04,0.08],
                el:{id:'old',path:['B2','B2/calendar','old'],part:'MonthCell',
                    label:'7월',frac:[0.47,0.18,0.07,0.12]}};
              const read = (el, overrides={})=>readFigureElement(
                {...old,el:{...old.el,...el},...overrides},()=>true);
              return [await read({}),await read({label:'6월'}),await read({path:['gone','old']}),
                await read({}, {mark:[0.1,0.1,0.2,0.2],mark_page:1,el_sync:'moved'}),
                await read({}, {doc:'rv'})];
            }"""
        )
        match, *rest = answer
        self.assertEqual((match["kind"], match["page"]), ("element", 2))
        self.assertEqual(len(match["pieces"]), 1)
        self.assertEqual(match["pieces"][0]["page"], 2)
        for value, want in zip(match["pieces"][0]["frac"], helpers_figure.CELL_DRAG, strict=True):
            self.assertAlmostEqual(value, want)
        self.assertEqual(rest, [{"kind": "page", "page": 2, "pieces": []}, None, None, None])

    def test_unnamed_shape_requires_source_and_preserves_relative_selection(self):
        """The selection covers the right half of an old path, now wider and higher on its page."""
        page = self.open(0)
        page.evaluate("() => switchDoc('fig')")
        settle(page)
        answer = page.evaluate(
            """async () => {
              const pin = {page:1,doc:'fig',est:true,el_sync:'lost',id:55,
                frac:[0.45,0.65,0.15,0.1],
                el:{id:'old',path:['B2','old'],part:'Path',frac:[0.3,0.65,0.3,0.1]}};
              const read = (head,tail,visit=()=>true)=>readFigureElement(
                {...pin,anchor:{head,tail,head_off:0,tail_off:0}},visit);
              return [await read('step_104 = draw(104)','step_105 = draw(105)'),
                await read('step_104 = draw(104)','another call'),await read('',''),
                await read('step_104 = draw(104)','step_105 = draw(105)',()=>false)];
            }"""
        )
        match, *rest = answer
        self.assertEqual(match["kind"], "element")
        self.assertEqual(match["pieces"][0]["page"], 2)
        for value, want in zip(match["pieces"][0]["frac"], (0.5, 0.6, 0.2, 0.1), strict=True):
            self.assertAlmostEqual(value, want)
        fallback = {"kind": "page", "page": 2, "pieces": []}
        self.assertEqual(rest, [fallback, fallback, None])

    def test_missing_review_uses_only_the_verified_figure_page(self):
        page = self.open(0)
        page.evaluate("() => switchDoc('fig')")
        settle(page)
        page.evaluate("""() => {
          setReviewAll([{state:'review',doc:'fig',id:901,el_sync:'lost',page:1,est:true,
            frac:[0.1,0.5,0.4,0.3],el:{id:'B2/old',path:['B2','B2/old'],part:'Path'}}]);
          marks();
        }""")
        self.assertEqual(page.locator("#p2 ~ .review-unplaced button").all_text_contents(), ["#901"])
        self.assertEqual(page.locator('.mark[data-pin="901"]').count(), 0)
        self.assertEqual(page.evaluate("REVIEW_ALL[0].page"), 1)

    def test_moved_parent_projects_a_child_and_a_renamed_root_only_suggests_a_page(self):
        """An old page can now hold a different drawing. Only related map evidence can relocate a pin."""
        page = self.open(0)
        page.evaluate("() => switchDoc('fig')")
        settle(page)
        answer = page.evaluate(
            """async () => {
              const old = {page:1,doc:'fig',pdf_build:'old-build',est:true,el_sync:'lost',id:55,
                el:{id:'old',path:['B2','B2/calendar','old'],part:'MonthCell',
                    label:'7월',frac:[0.47,0.58,0.07,0.12]}};
              PINS.push({id:57,doc:'fig',page:1,pdf_build:'old-build',mark_page:2,
                mark:[0.06,0.18,0.88,0.12],el_sync:'moved',
                el:{id:'B2/calendar',path:['B2','B2/calendar'],frac:[0.06,0.58,0.88,0.12]}});
              return [await readFigureElement(old,()=>true),
                await readFigureElement({...old,el:{id:'B1',path:['B1'],label:'Deployment calendar'}},()=>true),
                await readFigureElement({...old,el:{...old.el,label:'6월'}},()=>true)];
            }"""
        )
        match, root, context = answer
        self.assertEqual(
            match, {"kind": "element", "page": 2, "pieces": [{"page": 2, "frac": list(helpers_figure.JULY)}]}
        )
        self.assertEqual(root, {"kind": "page", "page": 2, "pieces": []})
        self.assertEqual(
            context, {"kind": "context", "page": 2, "pieces": [{"page": 2, "frac": list(helpers_figure.STRIP_FRAC)}]}
        )

    def test_only_unique_visible_labels_suggest_a_context(self):
        """A label must identify one passage of the current figure and cannot be a prefix of a longer word."""
        folder = helpers_figure.write_build(self.fig, "pages-20260926120000", helpers_figure.b2_map())
        (folder / self.fig.pdf_name).write_bytes(minimal_pdf("Blue Cold Blue"))
        (folder / "page-1.png").write_bytes(blank_png(1275, 1650))
        page = self.open(0)
        page.evaluate("() => switchDoc('fig')")
        page.wait_for_function(
            "() => DOC==='fig' && VECTOR_PDF.doc?.numPages===1 && VECTOR_PDF.build===META.pages_build", timeout=5000
        )
        settle(page)
        answer = page.evaluate(
            """async () => {
              const read = label=>readFigureElement(
                {page:2,doc:'fig',est:true,el_sync:'lost',id:55,
                  el:{id:'old',path:['B2','old'],part:'Text',label}},()=>true);
              return [await read('Cold'),await read('Blue'),await read('Col')];
            }"""
        )
        match, *rest = answer
        self.assertEqual(match["kind"], "context")
        self.assertEqual(match["pieces"][0]["page"], 1)
        self.assertGreater(match["pieces"][0]["frac"][0], 0.17)
        self.assertEqual(rest, [{"kind": "page", "page": 1, "pieces": []}] * 2)
