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

        for name, fake in (("pair_locate", locate_one), ("pair_printed", prints)):
            if fake is REAL or (name == "pair_locate" and locate is REAL):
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

    def test_an_answer_outside_every_block_is_probed_past(self):
        """A blank line, a comment line and a line of the preamble are in no block: the probe goes on to text."""
        kr = KR.replace("\n\n가나다", "\n\n% a comment\n\n가나다", 1)
        self.serve(kr, EN)
        asked = self.stub(locate=[located(KR_FILE, 4), located(KR_FILE, 5), located(KR_FILE, 1), located(KR_FILE, 7)])
        _, body = self.get("doc=ms&page=1&x=0.5&y=0.4")
        self.assertEqual(body["from"]["ranges"], [{"file": KR_FILE, "lo": 7, "hi": 7}])
        self.assertEqual(len(asked), 4)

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

    def measure(self, rebuild):
        """pair_printed for line 3 of en, where the build on screen is self.current[0] and a measurement's boxes say
        which build they were taken on (top 0.2 on the first build, 0.5 on any later one); rebuild(bound) is called as
        each asker has taken its build - it moves self.current on, as a rebuild that lands just then would."""
        first = self.current[0]
        current = self.current

        class Facts:
            """The build on screen, read now."""

            def pick_pages(self, name):
                """(folder, page sizes) of the build on screen."""
                return Path(current[0]), [(100.0, 140.0)]

        def line_boxes(key):
            """An asker bound to the build on screen now."""
            bound = current[0]
            rebuild(bound)
            top = 0.2 if bound == first else 0.5
            return lambda file, lo, hi, hold: ((1, (0.1, top, 0.8, 0.01)),)

        with (
            mock.patch.object(self.commands, "document_facts", return_value=Facts()),
            mock.patch.object(self.commands, "line_boxes", side_effect=line_boxes),
        ):
            return self.commands.pair_printed(ps.APP.docs[1], Span(FileRel(EN_FILE), LineNo(3), LineNo(3)))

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
