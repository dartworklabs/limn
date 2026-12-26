"""A pin on a bibliography entry from the drag to its close (docs/handbook/domain.md §참고문헌 항목), with real TeX: the
build keeps its .bbl, the saved pin follows its entry through edits of the .bib, a rebuild finds the printed lines
again, and the pin is closed with the lines that changed.

Run: uv run pytest -q src/limn/pins/location/tests/test_entry_life.py
"""

import json
import threading
from dataclasses import replace
from unittest import mock

from limn.administration import serve_documents
from limn.builds.document_store import cur_pages
from limn.builds.values import BuildOk, BuildOkWithErrors
from limn.pins.location import resolve, source as pick_source
from limn.pins.location.entry_service import entry_marks
from limn.pins.location.source import PageGeometryCache, PageWordsCache

from helpers import Base, needs_tex, pick, ps, req, split_resp

ENTRY = (
    "@article{%s,\n  author = {%s},\n  title = {%s},\n  journal = {Energy},\n  volume = {%d},\n  year = {2024},\n}\n"
)
BIB = (
    ENTRY % ("Kim2024", "Kim, Ada", "Thermal storage of heat pumps in cold climates", 411)
    + ENTRY % ("Lee2024", "Lee, Bora", "Optimal control of district cooling networks", 522)
    + ENTRY % ("Park2024", "Park, Cho", "Robust scheduling of building envelopes", 633)
)
MAIN = "\\documentclass{article}\n\\begin{document}\nWorks.\n\\nocite{*}\n%s\n\\end{document}\n"
LEE = (8, 14)  # the lines of Lee2024 in BIB
TOOLS = ("latexmk", "bibtex", "pdftoppm", "pdftotext", "synctex")


class EntryLife(Base):
    """One document whose bibliography bibtex makes."""

    def setUp(self):
        """main.tex and refs.bib, not built yet."""
        super().setUp()
        self.D = ps.APP.docs[0]
        self.bib = self.src / "refs.bib"
        self.bib.write_text(BIB, encoding="utf-8")
        self.main.write_text(MAIN % "\\bibliographystyle{plain}\\bibliography{refs}", encoding="utf-8")

    def build(self):
        """Rebuild; the page folder on screen."""
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), (BuildOk, BuildOkWithErrors))
        return cur_pages(self.D)

    def words(self, pages, y0=0.0, y1=10_000.0):
        """The words of page 1 whose middle is between two heights."""
        found = PageWordsCache().read(pages / "main.pdf", 1, None)
        return [w for w in found if y0 <= (w.top + w.bottom) / 2 <= y1]

    def post(self, path, body):
        """The 200 answer to a POST of body."""
        raw = req("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        code, _, out = split_resp(self.talk(raw))
        self.assertEqual(code, 200, out)
        return json.loads(out)

    def pinned(self, pages):
        """Drag Lee2024's first line and save the answer, as the viewer does; the pin's id."""
        lee = next(w for w in self.words(pages) if w.text == "Lee.")
        body = pick({"page": 1, "x0": 100, "x1": 500, "y0": lee.top, "y1": lee.bottom, "frac": [0.2, 0.3, 0.6, 0.02]})
        self.assertEqual((body["file"], body["lo"], body["hi"], body["via"]), (str(self.bib), *LEE, "bib"))
        keep = ("file", "lo", "hi", "page", "frac", "via", "quote", "pdf_build")
        out = self.post("/api/pin", {**{k: body[k] for k in keep if k in body}, "note": "wrong year"})
        return out["id"]

    def listed(self, pid):
        """The pin as GET /api/pins answers it."""
        code, _, out = split_resp(self.talk(req("GET", "/api/pins?all=1")))
        self.assertEqual(code, 200, out)
        return next(p for p in json.loads(out) if p["id"] == pid)

    @needs_tex(*TOOLS)
    def test_a_build_keeps_the_bbl_it_read_also_when_bibtex_did_not_run_again(self):
        """The first build, and one after an edit of the text alone, whose run prints the last .bbl; a document without
        a bibliography keeps none."""
        first = self.build()
        kept = (first / "main.bbl").read_bytes()
        self.assertIn(b"\\bibitem{Lee2024}", kept)
        self.main.write_text(self.main.read_text().replace("Works.", "Other works."), encoding="utf-8")
        second = self.build()
        self.assertNotEqual(first, second)
        self.assertEqual((second / "main.bbl").read_bytes(), kept)
        self.main.write_text(MAIN % "No list.", encoding="utf-8")
        self.assertFalse((self.build() / "main.bbl").exists())

    @needs_tex(*TOOLS)
    def test_a_pin_follows_its_entry_and_finds_its_print_after_a_rebuild(self):
        """On the build it was dragged on the pin keeps its rectangle. A new entry above moves its lines, and the
        rebuild moves its print: the pin names the moved lines and carries the box of Lee2024 alone."""
        pid = self.pinned(self.build())
        before = self.listed(pid)
        self.assertFalse(before["est"])
        self.assertNotIn("boxes", before)
        self.bib.write_text(ENTRY % ("Abe2024", "Abe, Dai", "Leak detection", 344) + BIB, encoding="utf-8")
        pages = self.build()
        ps.APP.assembly.pins.startup.maintain()  # the server's own upkeep moves pins with their lines
        after = self.listed(pid)
        self.assertEqual((after["lo"], after["hi"]), (LEE[0] + 7, LEE[1] + 7))
        self.assertTrue(after["est"])
        (box,) = after["boxes"]
        self.assertEqual(box["page"], 1)
        _w, height = ps.APP.document_facts(self.D).pick_pages(None)[1][0]
        text = " ".join(
            w.text for w in self.words(pages, box["frac"][1] * height, (box["frac"][1] + box["frac"][3]) * height)
        )
        self.assertIn("522", text)
        self.assertNotRegex(text, "344|411|633")

    @needs_tex(*TOOLS)
    def test_an_entry_that_is_not_printed_any_more_falls_back_to_the_rectangle(self):
        """The text cites the others alone: the pin stands on its lines in the .bib and carries no box."""
        pid = self.pinned(self.build())
        self.main.write_text(
            self.main.read_text().replace("\\nocite{*}", "\\nocite{Kim2024,Park2024}"), encoding="utf-8"
        )
        self.build()
        after = self.listed(pid)
        self.assertEqual((after["lo"], after["hi"], after["est"]), (*LEE, True))
        self.assertNotIn("boxes", after)

    @needs_tex(*TOOLS)
    def test_every_entry_of_a_listing_reads_the_pdf_once_and_the_next_listing_not_at_all(self):
        """The words of the PDF are read by one process for all pins of an answer, and the places are kept."""
        pages = self.build()
        ids = [self.pinned(pages), self.pinned(pages)]
        self.main.write_text(self.main.read_text().replace("Works.", "Other works."), encoding="utf-8")
        self.build()
        with mock.patch.object(pick_source, "displayed_words", wraps=pick_source.displayed_words) as read:
            marks = [self.listed(pid)["boxes"] for pid in ids]
        self.assertEqual(marks[0], marks[1])
        self.assertEqual(read.call_count, 1)

    @needs_tex(*TOOLS)
    def test_a_pin_is_closed_with_the_lines_of_the_bib(self):
        """An agent edits the entry and closes the pin with `changes` that name the .bib's lines."""
        pid = self.pinned(self.build())
        self.bib.write_text(BIB.replace("volume = {522}", "volume = {523}"), encoding="utf-8")
        changes = [{"file": str(self.bib), "lo": 12, "hi": 12}]
        self.post("/api/pins/%d/close" % pid, {"reply": "Volume corrected.", "changes": changes})
        pin = self.listed(pid)
        self.assertEqual(pin["state"], "review")
        self.assertEqual([(c["file"], c["lo"], c["hi"]) for c in pin["changes"]], [(str(self.bib), 12, 12)])

    @needs_tex(*TOOLS)
    def test_a_range_of_a_bib_has_no_paragraph_rungs(self):
        """GET /api/snippet answers the lines asked for alone: two entries without a blank line are no paragraph."""
        query = "/api/snippet?file=%s&lo=%d&hi=%d&levels=1&boxes=1" % (self.bib, *LEE)
        self.build()
        body = json.loads(split_resp(self.talk(req("GET", query)))[2])
        self.assertEqual([(rung["level"], rung["lo"], rung["hi"]) for rung in body["levels"]], [("raw", *LEE)])

    def test_a_bib_that_is_a_document_of_its_own_keeps_its_ladder(self):
        """A .bib opened as a text document is read in the browser, where its lines and paragraphs are the ranges."""
        docs = serve_documents.make_docs(["ms=Paper:main.tex", "refs=References:refs.bib"], self.src, ps.APP.C.paths)
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        rungs = {}
        for doc in ("ms", "refs"):
            query = "/api/snippet?doc=%s&file=%s&lo=9&hi=9&levels=1" % (doc, self.bib)
            rungs[doc] = [r["level"] for r in json.loads(split_resp(self.talk(req("GET", query)))[2])["levels"]]
        self.assertEqual(rungs, {"ms": ["raw"], "refs": ["raw", "para"]})

    def test_entries_measured_at_once_all_wait_for_the_whole_text(self):
        """Two marks are measured beside each other (builds.mark_store.MarkBacklog) and share one reading of the PDF's
        words. The second is asked for while the first page alone is read; its entry is on the second page."""
        paper = "\\bibitem{Kim2024}\nAda Kim. Thermal storage.\n\\bibitem{Lee2024}\nBora Lee. Optimal control.\n"
        references = mock.Mock(text=paper, files=(), bbl=None)
        reads, late, answers = [], [], {}

        def printed(line, y=20.0):
            """One line of print as words side by side."""
            return [
                pick_source.PageWord(10.0 + 40 * i, y, 45.0 + 40 * i, y + 10, w) for i, w in enumerate(line.split())
            ]

        def words():
            """The pages one after another; after the first the other mark is asked for."""
            reads.append(1)
            yield resolve._boxed(printed("Ada Kim. Thermal storage."))
            late[0].start()
            late[0].join(0.3)
            yield resolve._boxed(printed("Bora Lee. Optimal control."))

        ask = entry_marks(references, words, [(200.0, 100.0)] * 2)

        def measure(key):
            """Keep the pages the entry of this key prints on."""
            found = ask(["@article{%s," % key, "}"], 1)
            answers[key] = [piece[0] for piece in found[1]()]

        late.append(threading.Thread(target=measure, args=("Lee2024",)))
        measure("Kim2024")
        late[0].join(10)
        self.assertEqual((answers, len(reads)), ({"Kim2024": [1], "Lee2024": [2]}, 1))

    def test_a_turned_page_answers_its_box_as_displayed(self):
        """The words come on the whole paper and the piece on the page as it is shown."""
        paper = "\\bibitem{Lee2024}\nBora Lee. Optimal control.\n"
        references = mock.Mock(text=paper, files=(), bbl=None)
        word = '<word xMin="%d" yMin="20" xMax="%d" yMax="30">%s</word>'
        page = "<page >" + "".join(word % at for at in ((10, 60, "Lee"), (62, 90, "Optimal"), (92, 120, "control")))
        with (
            mock.patch.object(pick_source, "run_text_tool", return_value=mock.Mock(returncode=0, stdout=page)),
            mock.patch.object(
                pick_source,
                "shown_words",
                lambda words, _turned: tuple(replace(w, left=w.left + 100, right=w.right + 100) for w in words),
            ),
        ):
            ask = resolve.entry_marks(references, self.main, [(200.0, 100.0)], geometry_cache=PageGeometryCache())
            key, pieces = ask(["@article{Lee2024,", "}"], 1)
            self.assertEqual((key, pieces()), ("Lee2024", ((1, (0.55, 0.2, 0.55, 0.1)),)))
