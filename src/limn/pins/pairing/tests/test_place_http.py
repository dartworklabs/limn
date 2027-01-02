"""GET /api/pair-place (spec §4, §8): where a point or a line range of one document of a pair lies in the other.

The two run adapters that read a build - where a point traces to (pair_locate) and where lines print (pair_printed) -
are stubbed here, so these tests are about the request, the probing and the answer; the real-TeX test
(src/limn/pins/location/tests/test_pair_place_tex.py) runs them against a build.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_place_http.py
"""

import json
from pathlib import Path
from unittest import mock

from limn.pins.pairing.model import (
    BuildGone,
    BuildName,
    FileRel,
    LineNo,
    Located,
    NoSourceHere,
    NoTextHere,
    NotPrinted,
    PageNo,
    Piece,
    Printed,
    SourceUnreadable,
    Span,
)
from limn.platform import git as platform_git
from limn.runtime.documents import Doc

from helpers import Base, blank_png, ps, req, split_resp
from helpers_pairs import EN, HEAD, KR, TAIL, serve_pair, write, write_links

KR_FILE, EN_FILE = "kr/main.tex", "en/main.tex"
EN_BUILD = "pages-20261218093000"
BUILDS = {"ms": "pages", "en": EN_BUILD}
REAL = object()  # stub(): leave the run's own adapter in place
TODAY = ("Today's line.",)  # PairPrintedTest: the file as the build's asker reads it today


def located(file, lo, hi=None):
    """A point traced to lines lo..hi (hi: lo) of file."""
    return Located(FileRel(file), LineNo(lo), LineNo(lo if hi is None else hi))


def printed(doc, span):
    """The stand-in for where lines print: page 1 of the document's build (BUILDS), its top at lo/100 of the page."""
    y = span.lo / 100
    piece = Piece(PageNo(1), 0.1, y, 0.8, 0.01 * (span.hi - span.lo + 1))
    return Printed(PageNo(1), y, BuildName(BUILDS[doc.key]), (piece,))


def box(lo, hi):
    """The wire box printed() gives for lines lo..hi."""
    return {"page": 1, "frac": [0.1, lo / 100, 0.8, 0.01 * (hi - lo + 1)]}


def side(file, lo, hi, build):
    """An answer side for one range that printed() measured on build."""
    return {
        "ranges": [{"file": file, "lo": lo, "hi": hi}],
        "page": 1,
        "y": lo / 100,
        "pdf_build": build,
        "boxes": [box(lo, hi)],
    }


class PlaceHttpTest(Base):
    """ms=en served through the app (helpers_pairs: lines 3 and 7 pair one to one, 5 only by its place), with nt, a
    LaTeX document in no pair, after them. ms has a build on screen of one page, so a point can be asked on it."""

    def setUp(self):
        """The pair, nt, and a page of ms's build on screen."""
        super().setUp()
        self.serve()
        self.pages(ps.APP.docs[0], "pages")

    def serve(self, kr=KR, en=EN):
        """Serve the pair with kr and en, and nt after them."""
        nt = write(self.src, "nt/main.tex", HEAD + "Notes.\n" + TAIL)
        serve_pair(self, kr, en, extra=(Doc("nt", "Notes", "tex", nt.parent, nt, paths=ps.APP.C.paths),))

    def pages(self, doc, name):
        """A build folder `name` of doc with one page image."""
        folder = doc.dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "page-1.png").write_bytes(blank_png(100, 140))

    def get(self, query):
        """(status, decoded body) of GET /api/pair-place?<query>."""
        status, _, body = split_resp(self.talk(req("GET", "/api/pair-place?" + query)))
        return status, json.loads(body)

    def stub(self, locate=None, prints=printed):
        """Stand in for the run's pair_locate (a function of (doc, point), a list of answers in turn - then NoTextHere
        - or None: line 3 of kr/main.tex) and its pair_printed (a function of (doc, span)); REAL for either leaves the
        run's own. The points pair_locate was asked, as (doc key, page, x, y, pdf_build)."""
        commands = ps.APP.assembly.pins.commands
        asked = []
        answers = list(locate) if isinstance(locate, list) else None

        def locate_one(doc, point):
            """Record the ask; answer it."""
            asked.append((doc.key, point.page, round(point.x, 6), round(point.y, 6), point.pdf_build))
            if answers is not None:
                return answers.pop(0) if answers else NoTextHere()
            return locate(doc, point) if locate is not None else located(KR_FILE, 3)

        def prints_one(doc, span, *lines):
            """Answer as prints, whatever lines the service passes."""
            return prints(doc, span)

        for name, fake in (("pair_locate", locate_one), ("pair_printed", prints_one)):
            if (name == "pair_printed" and prints is REAL) or (name == "pair_locate" and locate is REAL):
                continue
            patch = mock.patch.object(commands, name, side_effect=fake)
            patch.start()
            self.addCleanup(patch.stop)
        return asked

    # ------------------------------------------------------------------ requests

    def test_a_point_request_and_a_line_request_are_both_answered(self):
        """The point traced to line 3 and the line request for line 3 give the same place."""
        asked = self.stub()
        point = self.get("doc=ms&page=1&x=0.4&y=0.3&pdf_build=pages")
        line = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
        self.assertEqual(point, line)
        self.assertEqual(point[0], 200, point)
        self.assertEqual(point[1]["to"]["ranges"], [{"file": EN_FILE, "lo": 3, "hi": 3}])
        self.assertEqual(asked, [("ms", 1, 0.4, 0.3, "pages")])

    def test_mixing_the_two_shapes_or_filling_neither_is_400_bad_pair_request(self):
        """A point key with a line key, half of one shape, or nothing at all."""
        self.stub()
        for query in (
            "doc=ms&page=1&x=0.4&y=0.3&file=kr/main.tex&lo=3&hi=3",
            "doc=ms&page=1&x=0.4&y=0.3&lo=3",
            "doc=ms&file=kr/main.tex&lo=3&hi=3&pdf_build=pages",
            "doc=ms&page=1&x=0.4",
            "doc=ms&file=kr/main.tex&lo=3",
            "doc=ms",
        ):
            with self.subTest(query=query):
                status, body = self.get(query)
                self.assertEqual((status, body["reason"]), (400, "bad_pair_request"), body)
                self.assertTrue(body["error"])

    def test_point_values_are_refused_with_the_existing_codes(self):
        """page, x, y and pdf_build are checked as the pick checks them."""
        self.stub()
        for query, reason in (
            ("page=x&x=0.4&y=0.3", "bad_page"),
            ("page=0&x=0.4&y=0.3", "bad_page"),
            ("page=2&x=0.4&y=0.3", "page_out_of_range"),
            ("page=1&x=a&y=0.3", "bad_frac"),
            ("page=1&x=0.4&y=nan", "bad_frac"),
            ("page=1&x=1.5&y=0.3", "frac_outside_page"),
            ("page=1&x=0.4&y=-0.1", "frac_outside_page"),
            ("page=1&x=0.4&y=0.3&pdf_build=../x", "bad_pdf_build"),
        ):
            with self.subTest(query=query):
                status, body = self.get("doc=ms&" + query)
                self.assertEqual((status, body["reason"]), (400, reason), body)

    def test_line_values_are_refused_with_the_existing_codes(self):
        """file, lo and hi are checked as a snippet checks them."""
        self.stub()
        for query, reason in (
            ("file=a%00b&lo=3&hi=3", "bad_file"),
            ("file=../outside.tex&lo=3&hi=3", "file_outside_manuscript"),
            ("file=kr/none.tex&lo=3&hi=3", "file_not_found"),
            ("file=kr/main.tex&lo=a&hi=3", "not_integer"),
            ("file=kr/main.tex&lo=3&hi=99", "range_outside_file"),
        ):
            with self.subTest(query=query):
                status, body = self.get("doc=ms&" + query)
                self.assertEqual((status, body["reason"]), (400, reason), body)

    def test_a_file_the_document_does_not_read_is_400_file_not_in_doc(self):
        """The other document's main file, and a file beside the main file that nothing reads."""
        self.stub()
        write(self.src, "kr/unread.tex", "Unread.\n")
        for file in (EN_FILE, "kr/unread.tex"):
            with self.subTest(file=file):
                status, body = self.get("doc=ms&file=%s&lo=1&hi=1" % file)
                self.assertEqual((status, body["reason"]), (400, "file_not_in_doc"), body)

    def test_a_document_in_no_pair_is_404_no_pair(self):
        """nt is served but in no pair."""
        self.stub()
        status, body = self.get("doc=nt&file=nt/main.tex&lo=3&hi=3")
        self.assertEqual((status, body["reason"]), (404, "no_pair"))

    # ------------------------------------------------------------------- answers

    def test_the_answer_shape(self):
        """The spec §4 example, key for key: the pair, the link, the precision, and both sides with where they print."""
        self.stub()
        status, body = self.get("doc=ms&page=1&x=0.4&y=0.3")
        self.assertEqual(status, 200, body)
        self.assertEqual(list(body), ["pair", "linked", "level", "how", "from", "to"])
        self.assertEqual(list(body["from"]), ["ranges", "page", "y", "pdf_build", "boxes"])
        self.assertEqual(list(body["to"]), ["ranges", "page", "y", "pdf_build", "boxes"])
        self.assertEqual(
            body,
            {
                "pair": "en",
                "linked": True,
                "level": "block",
                "how": "tokens",
                "from": side(KR_FILE, 3, 3, "pages"),
                "to": side(EN_FILE, 3, 3, EN_BUILD),
            },
        )

    def test_a_line_request_answers_from_page_y_pdf_build_and_boxes(self):
        """A line request has no point, yet from says where the leaving lines print on ms's build."""
        self.stub()
        status, body = self.get("doc=ms&file=kr/main.tex&lo=7&hi=7")
        self.assertEqual((status, body["from"]), (200, side(KR_FILE, 7, 7, "pages")))

    def test_each_sides_pdf_build_names_the_build_it_was_measured_on(self):
        """from is measured on the leaving document's build, to on the pair document's - here two names."""
        self.stub()
        _, body = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
        self.assertEqual((body["from"]["pdf_build"], body["to"]["pdf_build"]), ("pages", EN_BUILD))

    def test_leaving_lines_that_are_not_printed_answer_from_place_error(self):
        """No build on ms, then a build that does not print those lines: from has its ranges and place_error, and to
        is still answered."""
        for error in ("no_build", "not_in_build"):
            with self.subTest(error=error):

                def prints(doc, span, error=error):
                    """ms's lines do not print; en's do."""
                    return NotPrinted(error) if doc.key == "ms" else printed(doc, span)

                self.stub(prints=prints)
                status, body = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
                self.assertEqual(status, 200, body)
                self.assertEqual(body["from"], {"ranges": [{"file": KR_FILE, "lo": 3, "hi": 3}], "place_error": error})
                self.assertEqual(body["to"], side(EN_FILE, 3, 3, EN_BUILD))

    def test_from_translation_to_source_uses_the_same_rule(self):
        """doc=en: line 7 of the translation lies at line 7 of the source, and its group line 5 at line 5."""
        self.stub()
        _, block = self.get("doc=en&file=en/main.tex&lo=7&hi=7")
        self.assertEqual((block["pair"], block["level"], block["how"]), ("ms", "block", "tokens"))
        self.assertEqual(block["to"], side(KR_FILE, 7, 7, "pages"))
        self.assertEqual(block["from"], side(EN_FILE, 7, 7, EN_BUILD))
        _, group = self.get("doc=en&file=en/main.tex&lo=5&hi=5")
        self.assertEqual((group["level"], group["how"]), ("group", "between"))
        self.assertEqual(group["to"]["ranges"], [{"file": KR_FILE, "lo": 5, "hi": 5}])

    def test_ranges_of_one_file_join_and_more_than_eight_answer_more(self):
        """A group whose translation side is two paragraphs of one file answers one range; one whose source side
        lies in ten files answers the first eight ranges and more."""
        parts = "".join("\\input{p%d}\n" % k for k in range(1, 11))
        for k in range(1, 11):
            write(self.src, "kr/p%d.tex" % k, "단락 %s 입니다.\n" % ("가나다라마바사아자차"[k - 1]))
        kr = HEAD + "Gamma $x=1$ \\cite{k1} ref 42.\n\n" + parts + "\nEpsilon $w=5$ \\cite{k3}.\n" + TAIL
        en = (
            HEAD
            + "Gamma words $x=1$ \\cite{k1} 42.\n\nPlain one.\n\nPlain two.\n\nEpsilon too $w=5$ \\cite{k3}.\n"
            + TAIL
        )
        self.serve(kr, en)
        self.stub()
        _, joined = self.get("doc=ms&file=kr/p1.tex&lo=1&hi=1")
        self.assertEqual(joined["to"]["ranges"], [{"file": EN_FILE, "lo": 5, "hi": 7}])
        _, more = self.get("doc=en&file=en/main.tex&lo=5&hi=5")
        self.assertEqual(more["to"]["ranges"], [{"file": "kr/p%d.tex" % k, "lo": 1, "hi": 1} for k in range(1, 9)])
        self.assertIs(more["to"]["more"], True)
        self.assertEqual(list(more["to"])[:2], ["ranges", "more"])

    def test_an_empty_side_answers_after_or_before(self):
        """A source paragraph the translation lacks lies after the translation block before it; one at the head of
        the document, before any block of the other side, lies before the first block after it."""
        kr = HEAD + "머리 단락.\n\nGamma $x=1$ \\cite{k1} ref 42.\n\n빠진 단락.\n\nEpsilon $w=5$ \\cite{k3}.\n" + TAIL
        en = HEAD + "Gamma words $x=1$ \\cite{k1} 42.\n\nEpsilon too $w=5$ \\cite{k3}.\n" + TAIL
        self.serve(kr, en)
        self.stub()
        _, after = self.get("doc=ms&file=kr/main.tex&lo=7&hi=7")
        self.assertEqual((after["level"], after["how"]), ("group", "between"))
        self.assertEqual(after["to"]["ranges"], [])
        self.assertEqual(after["to"]["after"], {"file": EN_FILE, "line": 3})
        self.assertNotIn("before", after["to"])
        _, before = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
        self.assertEqual(before["to"]["ranges"], [])
        self.assertEqual(before["to"]["before"], {"file": EN_FILE, "line": 3})
        self.assertNotIn("after", before["to"])

    def test_an_empty_side_is_placed_at_its_after_or_before_line(self):
        """to's page, y and build are those of the after line, and its boxes are none."""
        kr = HEAD + "Gamma $x=1$ \\cite{k1} ref 42.\n\n빠진 단락.\n\nEpsilon $w=5$ \\cite{k3}.\n" + TAIL
        en = HEAD + "Gamma words $x=1$ \\cite{k1} 42.\n\nEpsilon too $w=5$ \\cite{k3}.\n" + TAIL
        self.serve(kr, en)
        self.stub()
        _, body = self.get("doc=ms&file=kr/main.tex&lo=5&hi=5")
        self.assertEqual(
            body["to"],
            {
                "ranges": [],
                "after": {"file": EN_FILE, "line": 3},
                "page": 1,
                "y": 0.03,
                "pdf_build": EN_BUILD,
                "boxes": [],
            },
        )

    def test_a_pair_document_without_a_build_answers_lines_and_place_error_no_build(self):
        """With the run's own pair_printed: en was never built, so to has its lines and no_build."""
        self.stub(prints=REAL)
        status, body = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["to"], {"ranges": [{"file": EN_FILE, "lo": 3, "hi": 3}], "place_error": "no_build"})

    def test_lines_the_build_does_not_print_answer_place_error_not_in_build(self):
        """en's build does not print line 3: to has its lines and not_in_build."""
        self.stub(prints=lambda doc, span: NotPrinted("not_in_build") if doc.key == "en" else printed(doc, span))
        _, body = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
        self.assertEqual(body["to"], {"ranges": [{"file": EN_FILE, "lo": 3, "hi": 3}], "place_error": "not_in_build"})

    def many_inputs(self):
        """ms reads 70 files after its first paragraph (one paragraph each), past the 64-file limit."""
        for k in range(1, 71):
            write(self.src, "kr/q%d.tex" % k, "쪽글 %s.\n" % chr(0xAC00 + k))
        inputs = "".join("\\input{q%d}\n" % k for k in range(1, 71))
        self.serve(HEAD + "Gamma $x=1$ \\cite{k1} ref 42.\n\n" + inputs + TAIL, EN)

    def test_partial_is_true_when_a_document_read_only_64_files(self):
        """A place in a pair one of whose documents was read to the file limit says partial, after how."""
        self.many_inputs()
        self.stub()
        status, body = self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")
        self.assertEqual(status, 200, body)
        self.assertIs(body["partial"], True)
        self.assertEqual(list(body)[:5], ["pair", "linked", "level", "how", "partial"])

    def test_a_file_past_the_64_file_limit_answers_none_pair_too_large(self):
        """q70 was not read: the server cannot tell whether ms reads it, so 200 none, not 400 file_not_in_doc."""
        self.many_inputs()
        self.stub()
        status, body = self.get("doc=ms&file=kr/q70.tex&lo=1&hi=1")
        self.assertEqual(
            (status, body), (200, {"pair": "en", "linked": True, "level": "none", "reason": "pair_too_large"})
        )
        status, body = self.get("doc=ms&file=kr/q1.tex&lo=1&hi=1")
        self.assertEqual(status, 200, body)
        self.assertNotEqual(body["level"], "none")

    # --------------------------------------------------------------- level none

    def none_of(self, query):
        """The level-none answer of GET /api/pair-place?doc=ms&<query>: (status, reason)."""
        status, body = self.get("doc=ms&" + query)
        self.assertEqual(body["level"], "none", body)
        self.assertEqual(list(body), ["pair", "linked", "level", "reason"])
        return status, body["reason"]

    def test_unlinked(self):
        """A pair switched off answers no place, and says so; nothing is traced."""
        write_links({"ms=en": {"linked": False}})
        asked = self.stub()
        self.assertEqual(self.none_of("page=1&x=0.4&y=0.3"), (200, "unlinked"))
        self.assertEqual(self.none_of("file=kr/main.tex&lo=3&hi=3"), (200, "unlinked"))
        self.assertEqual(self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")[1]["linked"], False)
        self.assertEqual(asked, [])

    def test_pdf_build_gone(self):
        """pair_locate says the build the point was asked on is gone."""
        self.stub(locate=[BuildGone()])
        self.assertEqual(self.none_of("page=1&x=0.4&y=0.3"), (200, "pdf_build_gone"))

    def test_pdf_build_gone_from_the_runs_own_locate(self):
        """The run's own pair_locate, asked on a build folder that is not there."""
        self.stub(locate=REAL)
        self.assertEqual(self.none_of("page=1&x=0.4&y=0.3&pdf_build=pages-20990101000000"), (200, "pdf_build_gone"))

    def test_no_text_here(self):
        """No probe finds text: all nine points are asked."""
        asked = self.stub(locate=lambda doc, point: NoTextHere())
        self.assertEqual(self.none_of("page=1&x=0.5&y=0.5"), (200, "no_text_here"))
        self.assertEqual(len(asked), 9)

    def test_no_source_here(self):
        """A probe whose lines are gone from today's manuscript, and none that finds text."""
        self.stub(locate=[NoSourceHere()])
        self.assertEqual(self.none_of("page=1&x=0.5&y=0.5"), (200, "no_source_here"))

    def test_source_unreadable(self):
        """A probe in a file that cannot be read, and none that finds text."""
        self.stub(locate=[NoSourceHere(), SourceUnreadable()])
        self.assertEqual(self.none_of("page=1&x=0.5&y=0.5"), (200, "source_unreadable"))

    def test_pair_too_large(self):
        """A source document over the 4 MiB text limit."""
        self.serve(HEAD + ("가나다 라마바.\n\n" * 300_000) + TAIL, EN)
        self.stub()
        self.assertEqual(self.none_of("file=kr/main.tex&lo=3&hi=3"), (200, "pair_too_large"))

    # ------------------------------------------------------------------- probing

    def test_a_point_in_the_margin_takes_the_first_text_to_its_left_then_right_then_below(self):
        """The nine points in order - the point, 0.2 of the page width left and right, then the same three 0.03 and
        0.06 of the page height lower - clamped to the page; the first with text wins."""
        asked = self.stub(locate=[NoTextHere()] * 6 + [located(KR_FILE, 7)])
        status, body = self.get("doc=ms&page=1&x=0.1&y=0.95&pdf_build=pages")
        self.assertEqual((status, body["from"]["ranges"]), (200, [{"file": KR_FILE, "lo": 7, "hi": 7}]))
        self.assertEqual(
            [(x, y) for _, _, x, y, _ in asked],
            [(0.1, 0.95), (0.0, 0.95), (0.3, 0.95), (0.1, 0.98), (0.0, 0.98), (0.3, 0.98), (0.1, 1.0)],
        )
        self.assertEqual({(doc, page, build) for doc, page, _, _, build in asked}, {("ms", 1, "pages")})

    def test_a_point_between_two_columns_takes_the_left_column(self):
        """The middle of a two-column page is the gap: the left column, asked before the right, wins."""

        def columns(doc, point):
            """Line 3 left of the middle, line 7 right of it, nothing in the gap."""
            if point.x < 0.45:
                return located(KR_FILE, 3)
            return located(KR_FILE, 7) if point.x > 0.55 else NoTextHere()

        self.stub(locate=columns)
        _, body = self.get("doc=ms&page=1&x=0.5&y=0.4")
        self.assertEqual(body["from"]["ranges"], [{"file": KR_FILE, "lo": 3, "hi": 3}])

    def test_a_figure_that_prints_elsewhere_is_probed_past(self):
        """SyncTeX answers the gap between two columns with the lines read last beside it, here a figure's, set at the
        top of the page: the text to the left of the point wins. A point on the figure, a point with nothing but the
        figure round it, and a figure the build does not print take the figure as before."""
        figure = "\\begin{figure}\n\\centering\n\\caption{가}\n\\end{figure}"
        self.serve(HEAD + figure + "\n\n가나다 $x=1$.\n" + TAIL, HEAD + figure + "\n\nOne $x=1$.\n" + TAIL)
        at_top = Printed(PageNo(1), 0.1, BuildName("pages"), (Piece(PageNo(1), 0.4, 0.1, 0.5, 0.2),))

        def first_lines(x, y, whole=at_top, text=8):
            """The first line of the block the point is answered with: the figure's lines (3-6) answer x from 0.45 on,
            line `text` answers left of it; the figure prints as whole says."""
            self.stub(
                locate=lambda doc, point: located(KR_FILE, 3 if point.x > 0.45 else text),
                prints=lambda doc, span: whole if span.lo == 3 else printed(doc, span),
            )
            return self.get("doc=ms&page=1&x=%s&y=%s&pdf_build=pages" % (x, y))[1]["from"]["ranges"][0]["lo"]

        self.assertEqual(first_lines(0.5, 0.6), 8)
        self.assertEqual(first_lines(0.5, 0.2), 3)
        self.assertEqual(first_lines(0.5, 0.6, text=7), 3)
        self.assertEqual(first_lines(0.5, 0.6, whole=NotPrinted("not_in_build")), 3)

    def test_an_answer_outside_every_block_is_probed_past(self):
        """A blank line, a comment line and a line of the preamble are in no block: the probe goes on to text."""
        kr = KR.replace("\n\n가나다", "\n\n% a comment\n\n가나다", 1)
        self.serve(kr, EN)
        asked = self.stub(locate=[located(KR_FILE, 4), located(KR_FILE, 5), located(KR_FILE, 1), located(KR_FILE, 7)])
        _, body = self.get("doc=ms&page=1&x=0.5&y=0.4")
        self.assertEqual(body["from"]["ranges"], [{"file": KR_FILE, "lo": 7, "hi": 7}])
        self.assertEqual(len(asked), 4)

    def test_the_leaving_side_is_the_block_asked_not_its_whole_group(self):
        """Spec §4: from is the block the request reached. The source's two paragraphs form one group with the
        translation's one: asking the second answers from = that paragraph alone, to = the whole group."""
        self.serve(HEAD + "가.\n\n나.\n" + TAIL, HEAD + "One.\n" + TAIL)
        self.stub()
        _, body = self.get("doc=ms&file=kr/main.tex&lo=5&hi=5")
        self.assertEqual((body["level"], body["how"]), ("group", "between"))
        self.assertEqual(body["from"]["ranges"], [{"file": KR_FILE, "lo": 5, "hi": 5}])
        self.assertEqual(body["to"]["ranges"], [{"file": EN_FILE, "lo": 3, "hi": 3}])

    def test_a_line_request_of_only_a_comment_line_inside_a_paragraph_is_no_text_here(self):
        """Spec §3: a comment line is in no block, even one a paragraph keeps whole."""
        self.serve(HEAD + "가 $x=1$ \\cite{k1}.\n% a note\n나.\n" + TAIL, EN)
        self.stub()
        self.assertEqual(self.none_of("file=kr/main.tex&lo=4&hi=4"), (200, "no_text_here"))
        self.assertEqual(self.get("doc=ms&file=kr/main.tex&lo=4&hi=5")[1]["level"], "block")

    def test_a_line_request_on_a_file_that_cannot_be_read_is_source_unreadable(self):
        """Spec §4 and the plan's review focus 3: a manuscript file that is not UTF-8 answers level none and
        source_unreadable, not a range check against no lines."""
        self.stub()
        (self.src / KR_FILE).write_bytes(b"\xff\xfe")
        self.assertEqual(self.none_of("file=kr/main.tex&lo=1&hi=1"), (200, "source_unreadable"))

    def test_a_point_traced_on_a_stale_build_without_a_line_record_is_no_source_here(self):
        """Spec §4: a build that kept no record of the lines it read uses SyncTeX's lines only while the manuscript is
        not newer than the build. Here it is newer: no_source_here, not today's line 3 read as the build's."""
        from limn.builds import freshness_queries
        from limn.pins.location import source

        self.stub(locate=REAL)
        kr = self.src / KR_FILE
        kr.write_text(HEAD + "새 문단.\n\n" + KR[len(HEAD) :], encoding="utf-8")
        with (
            mock.patch.object(freshness_queries, "source_newer", return_value=60),
            mock.patch.object(source, "by_synctex", return_value=(str(kr), 3, 3)),
            mock.patch.object(source, "region_text", return_value=""),
        ):
            self.assertEqual(self.none_of("page=1&x=0.4&y=0.3&pdf_build=pages"), (200, "no_source_here"))

    def test_a_manuscript_edit_between_aligning_and_tracing_is_answered_on_the_new_alignment(self):
        """The point is traced into today's lines after the pair was aligned; an edit in between (a paragraph put
        first) makes those lines the new file's. The answer is made again on the new alignment: line 5 of the new
        file is the old line 3, whose pair is the translation's line 3."""
        kr = self.src / KR_FILE
        edited = HEAD + "새 문단.\n\n" + KR[len(HEAD) :]
        traced = []

        def edit_once(doc, point):
            """The first trace finds the file edited; every trace answers line 5 of today's file."""
            if not traced:
                kr.write_text(edited, encoding="utf-8")
            traced.append(point)
            return located(KR_FILE, 5)

        self.stub(locate=edit_once)
        status, body = self.get("doc=ms&page=1&x=0.4&y=0.3")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["from"]["ranges"], [{"file": KR_FILE, "lo": 5, "hi": 5}])
        self.assertEqual(body["to"]["ranges"], [{"file": EN_FILE, "lo": 3, "hi": 3}])
        self.assertEqual(len(traced), 2)

    def test_a_manuscript_that_never_holds_still_is_no_source_here(self):
        """Every trace finds the file edited again: after the tries, no place."""
        kr = self.src / KR_FILE
        count = []

        def edit_each(doc, point):
            """Each trace edits the file once more."""
            count.append(point)
            kr.write_text(KR + "%% edit %d\n" % len(count), encoding="utf-8")
            return located(KR_FILE, 3)

        self.stub(locate=edit_each)
        self.assertEqual(self.none_of("page=1&x=0.4&y=0.3"), (200, "no_source_here"))

    # -------------------------------------------------------------------- guards

    def test_pair_place_writes_nothing_and_runs_no_git(self):
        """A point and a line request leave the manuscript and the state folder as they were, and run no git."""
        self.stub()

        def snapshot(root: Path):
            """Every file below root with its bytes and modification time."""
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(root.rglob("*")) if p.is_file()}

        ps.APP.assembly.pins.commands.pairs.refresh()
        before = snapshot(self.src), snapshot(ps.APP.C.state)
        with mock.patch.object(platform_git, "run_git", side_effect=AssertionError("git ran")):
            self.assertEqual(self.get("doc=ms&page=1&x=0.4&y=0.3")[0], 200)
            self.assertEqual(self.get("doc=ms&file=kr/main.tex&lo=3&hi=3")[0], 200)
        self.assertEqual((snapshot(self.src), snapshot(ps.APP.C.state)), before)


class PairPrintedTest(Base):
    """The run's own pair_printed (PinCommands): the boxes it gives and the build it names come from one build."""

    def setUp(self):
        """The pair served; the build on screen is a name in self.current that a test can move on."""
        super().setUp()
        serve_pair(self)
        self.current = ["pages-20261218090000"]
        self.commands = ps.APP.assembly.pins.commands

    def measure(self, rebuild, lines=None):
        """pair_printed for line 3 of en, where the build on screen is self.current[0] and a measurement's boxes say
        which build they were taken on (top 0.2 on the first build, 0.5 on any later one); rebuild(bound) is called as
        each asker has taken its build - it moves self.current on, as a rebuild that lands just then would. lines: the
        file as the alignment read it (TODAY by default), which the asker's hold compares with the file today."""
        lines = TODAY if lines is None else lines
        first = self.current[0]
        current = self.current

        class Facts:
            """The build on screen, read now."""

            def pick_pages(self, name):
                """(folder, page sizes) of the build on screen."""
                return Path(current[0]), [(100.0, 140.0)]

        def line_boxes(key):
            """An asker bound to the build on screen now; it measures only when hold accepts today's file."""
            bound = current[0]
            rebuild(bound)
            top = 0.2 if bound == first else 0.5
            return lambda file, lo, hi, hold: ((1, (0.1, top, 0.8, 0.01)),) if hold(TODAY) else ()

        with (
            mock.patch.object(self.commands, "document_facts", return_value=Facts()),
            mock.patch.object(self.commands, "line_boxes", side_effect=line_boxes),
        ):
            return self.commands.pair_printed(ps.APP.docs[1], Span(FileRel(EN_FILE), LineNo(3), LineNo(3)), lines)

    def test_a_rebuild_landing_while_measuring_does_not_name_the_new_build_for_the_old_boxes(self):
        """The asker takes the first build, then a rebuild lands: the answer is either build's boxes under that
        build's own name, never the first build's boxes under the new name."""

        def once(bound):
            """The rebuild lands once, just after the first asker took its build."""
            if bound == "pages-20261218090000":
                self.current[0] = "pages-20261218090500"

        got = self.measure(once)
        self.assertIsInstance(got, Printed)
        self.assertIn((got.pdf_build, got.y), {("pages-20261218090000", 0.2), ("pages-20261218090500", 0.5)})

    def test_a_build_that_never_holds_still_answers_not_in_build(self):
        """A rebuild lands after every asker: no measurement is known to belong to a named build."""
        count = [0]

        def always(bound):
            """Each asker's build is replaced at once."""
            count[0] += 1
            self.current[0] = "pages-2026121810%04d" % count[0]

        self.assertEqual(self.measure(always), NotPrinted("not_in_build"))

    def test_lines_changed_since_the_alignment_read_them_are_not_measured(self):
        """The build measures today's file; when that is not the file the alignment read, the lines asked are not the
        lines the alignment placed, so nothing is measured: not_in_build."""
        self.assertIsInstance(self.measure(lambda bound: None), Printed)
        self.assertEqual(self.measure(lambda bound: None, lines=("Yesterday's line.",)), NotPrinted("not_in_build"))


def test_a_sides_page_and_top_are_its_first_ranges_first_line():
    """Spec §4: page and y are where the first range's first line prints; boxes are the pieces of every range on that
    build. A first range too long to be marked gives its first line's place with the later ranges' boxes; a first
    line that does not print at all is not_in_build, though a later range prints."""
    from limn.pins.pairing.reading_service import ReadDoc
    from limn.pins.pairing.service import PairPlacing, _printed
    from limn.runtime.documents import RunPaths

    doc = Doc(
        "en",
        "English",
        "tex",
        Path("en"),
        Path("en/main.tex"),
        paths=RunPaths(Path("."), Path("en/main.tex"), Path("s")),
    )
    read = ReadDoc((), (), {FileRel(EN_FILE): ()}, False)
    spans = (Span(FileRel(EN_FILE), LineNo(3), LineNo(9)), Span(FileRel(EN_FILE), LineNo(20), LineNo(20)))
    later = Piece(PageNo(2), 0.1, 0.5, 0.8, 0.01)

    def prints(first_line):
        """The first range prints no piece; its first line prints when first_line; line 20 prints on page 2."""

        def answer(doc, span, lines):
            if span.lo == 20:
                return Printed(PageNo(2), 0.5, BuildName("b"), (later,))
            if span.hi == 3 and first_line:
                return Printed(PageNo(1), 0.3, BuildName("b"), (Piece(PageNo(1), 0.1, 0.3, 0.8, 0.01),))
            return NotPrinted("not_in_build")

        return PairPlacing(lambda doc, point: NoTextHere(), answer)

    assert _printed(prints(True), doc, spans, read) == Printed(PageNo(1), 0.3, BuildName("b"), (later,))
    assert _printed(prints(False), doc, spans, read) == NotPrinted("not_in_build")


def test_a_sides_top_is_its_first_line_even_when_the_first_range_prints_higher():
    """Spec §4: page and y are where the first range's first line prints, measured on that line alone - not the top of
    the range's first box, which a range running into the next column or page can hold above that line. A first line
    that does not print is not_in_build even when the rest of the first range prints."""
    from limn.pins.pairing.reading_service import ReadDoc
    from limn.pins.pairing.service import PairPlacing, _printed
    from limn.runtime.documents import RunPaths

    doc = Doc(
        "en",
        "English",
        "tex",
        Path("en"),
        Path("en/main.tex"),
        paths=RunPaths(Path("."), Path("en/main.tex"), Path("s")),
    )
    read = ReadDoc((), (), {FileRel(EN_FILE): ()}, False)
    spans = (Span(FileRel(EN_FILE), LineNo(3), LineNo(9)),)
    upper = Piece(PageNo(1), 0.55, 0.098, 0.4, 0.01)
    lower = Piece(PageNo(1), 0.1, 0.873, 0.4, 0.01)

    def prints(first_line):
        """Lines 3-9 print from 0.873 down the left column and on at 0.098 in the right one, so the range's first box
        (by top) is at 0.098; line 3 alone prints at 0.873 when first_line."""

        def answer(doc, span, lines):
            if span.hi == 3:
                if first_line:
                    return Printed(PageNo(1), 0.873, BuildName("b"), (lower,))
                return NotPrinted("not_in_build")
            return Printed(PageNo(1), 0.098, BuildName("b"), (upper, lower))

        return PairPlacing(lambda doc, point: NoTextHere(), answer)

    assert _printed(prints(True), doc, spans, read) == Printed(PageNo(1), 0.873, BuildName("b"), (upper, lower))
    assert _printed(prints(False), doc, spans, read) == NotPrinted("not_in_build")


def test_a_side_that_opens_with_a_float_is_placed_at_the_float():
    """TeX sets a figure where it finds room, and its \\begin line answers the paragraph it stands beside in the
    manuscript - or nothing: page and y are the figure's own first piece, on its page, either way, for the figure alone
    and for a range that goes on after it. A figure that does not print keeps its first line's place, and a block that
    does not float (line 20) its own."""
    from limn.pins.pairing.model import Block, EnvName
    from limn.pins.pairing.reading_service import ReadDoc
    from limn.pins.pairing.service import PairPlacing, _printed
    from limn.runtime.documents import RunPaths

    doc = Doc(
        "en",
        "English",
        "tex",
        Path("en"),
        Path("en/main.tex"),
        paths=RunPaths(Path("."), Path("en/main.tex"), Path("s")),
    )
    en, build = FileRel(EN_FILE), BuildName("b")
    figure = Block(en, LineNo(3), LineNo(9), "env", None, EnvName("figure"), True, ())
    listing = Block(en, LineNo(20), LineNo(24), "env", None, EnvName("quote"), False, ())
    read = ReadDoc((figure, listing), (), {en: ()}, False)
    beside, float_box = Piece(PageNo(1), 0.1, 0.7, 0.8, 0.1), Piece(PageNo(2), 0.1, 0.15, 0.8, 0.3)
    text = Piece(PageNo(1), 0.1, 0.85, 0.8, 0.1)

    def prints(first_line, whole):
        """Line 3 alone answers the paragraph beside it when first_line, lines 3-9 the figure when whole, and any
        longer range the figure and the text after it."""

        def answer(doc, span, lines):
            pieces = {3: (beside,) * first_line, 9: (float_box,) * whole}.get(span.hi, (text, float_box))
            if span.lo == 20:
                pieces = (text,)
            return Printed(pieces[0].page, pieces[0].y, build, pieces) if pieces else NotPrinted("not_in_build")

        return PairPlacing(lambda doc, point: NoTextHere(), answer)

    def place(first_line, whole, lo=3, hi=9):
        """The side of lines lo to hi of en."""
        return _printed(prints(first_line, whole), doc, (Span(en, LineNo(lo), LineNo(hi)),), read)

    at_the_figure = Printed(PageNo(2), 0.15, build, (float_box,))
    assert place(True, True) == at_the_figure
    assert place(False, True) == at_the_figure
    assert place(True, True, hi=14) == Printed(PageNo(2), 0.15, build, (text, float_box))
    assert place(True, False) == Printed(PageNo(1), 0.7, build, ())
    assert place(True, True, lo=20, hi=24) == Printed(PageNo(1), 0.85, build, (text,))
