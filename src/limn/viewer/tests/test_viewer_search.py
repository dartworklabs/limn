"""In-document text search in the viewer (docs/handbook/viewer.md §본문 검색).

The pure parts - folding text for matching, grouping PDF.js text items into lines, joining a page's lines into the text a
query runs over, finding across line breaks, stepping, the field's width rule and a hit's box - run under node on the
served source. The rest runs primarily in Chromium; the hint's inner inset also runs in Firefox and WebKit. All use
the in-process server with hand-built PDFs (search_pdf): Latin in
Helvetica and Hangul in a CID font that only a ToUnicode map names, so PDF.js reads real text without any TeX tool.
Three fixtures: a three-page PDF with one case per matching rule (PAGES), a fourteen-page PDF with an outline
(long_pages) for the phone's navigation sheet, and five documents in the nav bar (five_docs) for a crowded bar.
The section strip over an outline out of page order (SectionStripOutlineOrder, docs/handbook/viewer.md §모바일 레이아웃
under 지금 절 표시) is here too, because its ten-page PDF (STATUS_OUTLINE) is built by the same search_pdf.

One group stands apart. SearchRealManuscripts builds the LaTeX of search_corpus with latexmk and reads it with the
vendored PDF.js under node, so the geometry is TeX's own rather than placed by hand, and its answers come from the
source sentences. It needs a TeX tool and so runs in the `tex` job (pytest -m tex).

The browser tests drive the search as a person does - the shortcut, typing, Enter, the buttons - and read what a person
sees (the count, the boxes on the page, where the focus is) or a screen reader reads (the live region, names and
roles). Three things have no such outcome and are read from the page's own state instead, each said where it is used:
how often PDF.js is asked for a page's text (the cache), that no text is read while a page is drawn, and the arrival of
a new build (refreshDoc(), which the build poll calls).

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_search.py
"""

import base64
import itertools
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from random import Random
from urllib.parse import parse_qs, urlsplit

from hypothesis import given, settings, strategies as st

from limn.viewer.tests import search_corpus

import helpers_figure
import helpers_js
from helpers import add_pin, blank_png, extract_js_fn, js_const, minimal_pdf, needs_tex, needs_tex_files, ps, run_node
from helpers_access import ALICE_ACTOR
from helpers_browser import (
    MISSES_44,
    VIEWPORTS,
    BrowserBase,
    booted,
    fonts_ready,
    ime_end_with,
    search_shortcut,
    settle,
    touch_drag,
    touch_line,
    until,
    watch_idle,
)
from helpers_csp import add_test_style
from helpers_outline import SHEET_ROWS

NBSP, SHY, FI, LSQ, RSQ, EN_DASH = chr(0xA0), chr(0xAD), chr(0xFB01), chr(0x2018), chr(0x2019), chr(0x2013)

# ---------------------------------------------------------------- the fixture PDFs

LETTER = (612, 792)
# The three-page fixture: each line is (x, baseline y, [(font, text)]) at 12pt on a US Letter page. F1 is Helvetica (Latin),
# F2 the CID font (anything; every character is its own glyph one em wide). What each line is for:
PAGES = [
    [
        (72, 700, [("F1", "Shore station notes")]),
        (72, 676, [("F1", "The tide turns twice a day and the Tide table hangs by the door.")]),  # two hits, one line
        (72, 652, [("F1", "A quiet dawn; the first")]),  # 'first reading' breaks across these two lines
        (72, 628, [("F1", "reading comes later.")]),
        (72, 604, [("F1", "Tide "), ("F2", "조류"), ("F1", " height")]),  # one line, three text items
        (72, 580, [("F2", "관측소의 조류 기록")]),
        (72, 556, [("F2", unicodedata.normalize("NFD", "한낮 관측"))]),  # stored as conjoining jamo
        (72, 532, [("F2", unicodedata.normalize("NFD", "résumé") + " of the day")]),  # e + combining acute
        (72, 508, [("F1", "A long ob-")]),  # 'observation' hyphenated across a line break
        (72, 484, [("F1", "servation")]),
        (72, 460, [("F2", "물때가 바뀌")]),  # Hangul breaks inside a word: '바뀌고'
        (72, 436, [("F2", "고 수위가 달라진다")]),
        (72, 412, [("F1", "This page ends with harbour")]),  # 'harbour master' breaks across pages
    ],
    [
        (72, 700, [("F1", "master of the quay. Midday: the tide is high.")]),
        (72, 676, [("F2", "조류는 하루에 두 번 바뀐다")]),
        (72, 652, [("F1", "wind   speed   4.1")]),  # runs of spaces (narrower than an em: one cell)
        (420, 628, [("F1", "the far lighthouse")]),  # at the page's right: off to the side once the page is zoomed
    ],
    [
        (72, 700, [("F1", "Evening tide. TIDE. tide")]),
        (72, 676, [("F2", "a long and narrow breakwater")], (330 / 336, 0, 0, 1)),  # a full line: 'breakwater shelters'
        (72, 661, [("F2", "shelters the boats.")]),  # crosses into the next one, near the page's top
        (72, 300, [("F1", "The last line of the fixture mentions the ebb once.")]),
    ],
]
N_LONG = 14


def long_pages(n=N_LONG):
    """n pages for the long fixture: page k has a heading 'Section k', one 'tide', one '조류', its own word 'markerK'
    and 'quayside' at its right edge."""
    return [
        [
            (72, 720, [("F1", "Section %d" % k)]),
            (72, 690, [("F1", "The tide table of section %d holds marker%d." % (k, k))]),
            (72, 666, [("F2", "구간의 조류 기록")]),
            (470, 520, [("F1", "quayside")]),
            (72, 300, [("F1", "Foot of page %d." % k)]),
        ]
        for k in range(1, n + 1)
    ]


# A figure set's outline grouped by status, as a figure repository writes it (issue #279): the figures in the manuscript
# first, then the adopted one, then every candidate in page order - so the outline goes back to page 1 after page 9. Page 5
# is listed twice, as adopted and among the candidates, both at its top. Every entry is (title, page).
STATUS_PAGES = 10
STATUS_OUTLINE = [
    ("[본문] FP1", 3),
    ("[본문] P2", 8),
    ("[본문] P4", 9),
    ("[채택] A5", 5),
    ("[후보] C1", 1),
    ("[후보] D4-scale", 2),
    ("[후보] C4", 4),
    ("[후보] A5", 5),
    ("[후보] C6", 6),
    ("[후보] FP5-three-decisions", 7),
    ("[후보] C10", 10),
]
# What the section strip names on each page while the reader scrolls, stated by hand: the page's own entry; on page 5, of
# the two at the same spot, the one the outline lists first.
STATUS_OWN = {
    1: "[후보] C1",
    2: "[후보] D4-scale",
    3: "[본문] FP1",
    4: "[후보] C4",
    5: "[채택] A5",
    6: "[후보] C6",
    7: "[후보] FP5-three-decisions",
    8: "[본문] P2",
    9: "[본문] P4",
    10: "[후보] C10",
}


def search_pdf(pages=PAGES, outline=False, *, references=False, drawings=None, links=None):
    """A PDF of `pages` (the PAGES shape; a line may carry a fourth item, the text matrix's a b c d - (0, 1, -1, 0) runs it
    upward) that PDF.js reads as text: F1 is the standard Helvetica, F2 an unembedded CID
    font whose ToUnicode map gives each code its character, so Hangul - composed or as jamo - and combining marks come
    back from getTextContent() exactly as written here. With outline True, one top-level outline entry per page, named by the
    page's first line; outline may instead list the top-level entries in their outline order, in any page order, as
    (title, page) - pointing at the top of its page (1-based) - or (title, page, top), top being the destination's top
    edge in points from the page's bottom (XYZ at x 72), or None for the whole page (Fit). drawings holds the operators
    that draw on a page besides its text, by page number, and links each page's own internal links by page number, as
    (rectangle, page, x, y) of where they lead, with the destination's name as a fifth item where it has one."""
    chars = sorted({c for page in pages for line in page for font, text in line[2] if font == "F2" for c in text})
    cid = {c: i + 1 for i, c in enumerate(chars)}

    def utf16(c):
        """The character as UTF-16BE hex, a ToUnicode map's target."""
        return c.encode("utf-16-be").hex().upper()

    def show(font, text):
        """The operators that set `font` at 12pt and show `text` in it."""
        if font == "F2":
            return "/F2 12 Tf <%s> Tj" % "".join("%04X" % cid[c] for c in text)
        return "/F1 12 Tf (%s) Tj" % text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    maps = ["<%04X> <%s>" % (n, utf16(c)) for c, n in cid.items()]
    blocks = [maps[i : i + 100] for i in range(0, len(maps), 100)]
    cmap = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        + "".join("%d beginbfchar\n%s\nendbfchar\n" % (len(b), "\n".join(b)) for b in blocks)
        + "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
    ).encode("ascii")

    def stream(data):
        """A stream object's body for `data`."""
        return b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"

    n = len(pages)
    root = 8 + 2 * n  # the outline's root object, after the pages and their contents
    kids = " ".join("%d 0 R" % (8 + 2 * i) for i in range(n))
    if outline is True:
        outline = [("".join(text for _, text in page[0][2]), i + 1) for i, page in enumerate(pages)]
    entries = list(outline or [])
    catalog = "<< /Type /Catalog /Pages 2 0 R%s >>" % (" /Outlines %d 0 R" % root if entries else "")
    if references:
        catalog = catalog[:-2] + " /Names << /Dests << /Names [(cite.sample) [10 0 R /XYZ 72 410 null]] >> >> >>"
    places = {
        (link[4] if len(link) > 4 else ""): "[%d 0 R /XYZ %d %d null]" % (6 + 2 * link[1], *link[2:4])
        for page in (links or {}).values()
        for link in page
    }
    named = " ".join("(%s) %s" % (name, places[name]) for name in sorted(places) if name)
    if named:
        catalog = catalog[:-2] + " /Names << /Dests << /Names [%s] >> >> >>" % named
    objs = [
        catalog.encode(),
        ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n)).encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /LimnFixture /Encoding /Identity-H"
        b" /DescendantFonts [5 0 R] /ToUnicode 7 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /LimnFixture"
        b" /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >>"
        b" /FontDescriptor 6 0 R /DW 1000 /CIDToGIDMap /Identity >>",
        b"<< /Type /FontDescriptor /FontName /LimnFixture /Flags 4 /FontBBox [0 -200 1000 900]"
        b" /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >>",
        stream(cmap),
    ]
    for i, page in enumerate(pages):
        body = "\n".join(
            "BT %s %d %d Tm %s ET"
            % (
                " ".join(map(str, line[3] if len(line) > 3 else (1, 0, 0, 1))),
                line[0],
                line[1],
                " ".join(show(f, t) for f, t in line[2]),
            )
            for line in page
        )
        body += "\n" + (drawings or {}).get(i + 1, "")
        objs.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R"
                " /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>" % (*LETTER, 9 + 2 * i)
            ).encode()
        )
        if references and not i:
            annotations = (
                b" /Annots [<< /Subtype /Link /Rect [72 716 110 732] /Dest (cite.sample) >>"
                b" << /Subtype /Link /Rect [112 716 168 732] /Dest [12 0 R /XYZ 72 690 null] >>"
                b" << /Subtype /Link /Rect [180 716 225 732] /A << /S /URI /URI (https://example.com/) >> >>] >>"
            )
            objs[-1] = objs[-1][:-2] + annotations
        elif links and links.get(i + 1):
            annotations = " ".join(
                "<< /Subtype /Link /Rect [%s] /Dest %s >>"
                % (rect, "(%s)" % name[0] if name else "[%d 0 R /XYZ %d %d null]" % (6 + 2 * at, x, y))
                for rect, at, x, y, *name in links[i + 1]
            )
            objs[-1] = objs[-1][:-2] + (" /Annots [%s] >>" % annotations).encode("ascii")
        objs.append(stream(body.encode("ascii")))
    if entries:
        m = len(entries)
        objs.append(("<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>" % (root + 1, root + m, m)).encode())
        for i, (title, at, *rest) in enumerate(entries):
            links = "".join(
                " /%s %d 0 R" % (k, root + 1 + j) for k, j in (("Prev", i - 1), ("Next", i + 1)) if 0 <= j < m
            )
            # An ASCII title as a literal string, any other as UTF-16BE with its byte order mark (PDF 1.7 §7.9.2.2).
            name = "(%s)" % title if title.isascii() else "<FEFF%s>" % title.encode("utf-16-be").hex().upper()
            top = rest[0] if rest else 740
            view = "/Fit" if top is None else "/XYZ 72 %s 0" % top
            objs.append(
                ("<< /Title %s /Parent %d 0 R%s /Dest [%d 0 R %s] >>" % (name, root, links, 6 + 2 * at, view)).encode(
                    "ascii"
                )
            )
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return bytes(out)


# ---------------------------------------------------------------- the pure parts, under node


def node_json(test, js):
    """Run js under node and return what it printed as JSON; skip the calling test when node is missing."""
    if not shutil.which("node"):
        test.skipTest("node not available")
    return json.loads(run_node(js))


def fns(*names):
    """The served source of the named viewer functions, joined."""
    return "\n".join(extract_js_fn(n) for n in names)


def consts(*names):
    """The statements of pdf/flow.ts that declare the named constants, whole and as written, joined."""
    src = helpers_js.module_text(Path(__file__).resolve().parents[1] / "js" / "pdf" / "flow.ts")
    return "\n".join(dict.fromkeys(helpers_js.module_declaration(src, n) for n in names))


# What searchLines needs of pdf/flow.ts: its constants and the functions it calls.
LINE_CONSTANTS = (
    "SEARCH_NUMBER",
    "SEARCH_UNSPACED",
    "SEARCH_MARK",
    "SEARCH_WORDS",
    "SEARCH_DIGITS",
    "SEARCH_STACK",
    "SLANT_MAX",
    "TURN_MIN",
)
LINE_FUNCTIONS = (
    "searchFold",
    "searchHeight",
    "searchNumbers",
    "searchReading",
    "searchTurned",
    "searchColumns",
    "searchStand",
    "searchIsLevel",
    "searchIsPart",
    "searchStacks",
    "searchStretches",
    "searchLines",
)


def line_item(text, x0, x1, y, size=11, eol=True, turned=False):
    """A PDF.js text item: text from x0 to x1 on the baseline y - with turned, on a page set sideways."""
    matrix = [0, size, -size, 0, -y, x0] if turned else [size, 0, 0, size, x0, y]
    return {"str": text, "dir": "ltr", "transform": matrix, "width": x1 - x0, "hasEOL": eol}


def margin_numbered(text, x0, x1, y, number, right_end, turned=False):
    """A line of text and its number, as the lineno package writes them: the number after the text, on its baseline, in a
    6pt face, its right end at right_end."""
    digits = str(number)
    return [
        line_item(text, x0, x1, y, eol=False, turned=turned),
        line_item(digits, right_end - 3.2 * len(digits), right_end, y, 6, turned=turned),
    ]


def numbered(words, x0, x1, right_end, first=1, every=1, turned=False):
    """A paragraph's lines from x0 to x1, 13.6pt apart, numbered from first in the margin - only every so many of them, as
    \\modulolinenumbers does."""
    out = []
    for k, text in enumerate(words):
        y, number = 700 - 13.6 * k, first + k
        if number % every:
            out.append(line_item(text, x0, x1, y, turned=turned))
        else:
            out += margin_numbered(text, x0, x1, y, number, right_end, turned)
    return out


def stacked(before, top, bottom, after, x0, x1, y, rise=3.6, drop=2.5):
    """A printed line from x0 to x1 in 10pt whose formula sets `top` over `bottom`, both 7pt, as PDF.js gives it: it ends
    a line after `top`, where the pen goes back to the left. A letter is 5pt wide, and 3.5pt in the formula."""
    at = x0 + 5 * len(before)
    wide = 3.5 * max(len(top), len(bottom))
    items = [line_item(before, x0, at, y, 10, eol=False)] if before else []
    for text, up, eol in ((top, rise, True), (bottom, -drop, not after)):
        left = at + (wide - 3.5 * len(text)) / 2
        items.append(line_item(text, left, left + 3.5 * len(text), y + up, 7, eol=eol))
    return items + ([line_item(after, at + wide, x1, y, 10)] if after else [])


class SearchLogic(unittest.TestCase):
    """The search's pure functions on the served source: what counts as the same text, what a line is, what a query
    finds across line breaks, how the hits wrap, how wide the field is, which key is the shortcut and where a hit's box
    lies."""

    def test_fold_ignores_case_width_composition_and_runs_of_spaces(self):
        """Upper case, a non-breaking space and a run of spaces, Hangul stored as jamo, a letter with a combining
        accent, the fi ligature and curly quotes or an en dash all fold to what a person types; a soft hyphen goes."""
        samples = [
            "The  TIDE" + NBSP + "\t turns",
            unicodedata.normalize("NFD", "한낮 관측"),
            unicodedata.normalize("NFD", "Résumé"),
            "de" + FI + "ne " + LSQ + "it" + RSQ + " 2009" + EN_DASH + "2010",
            "soft" + SHY + "hyphen",
        ]
        js = fns("searchFold") + "\nconsole.log(JSON.stringify(%s.map(s=>searchFold(s).t)));" % json.dumps(samples)
        self.assertEqual(
            node_json(self, js),
            ["the tide turns", "한낮 관측", "résumé", "define 'it' 2009-2010", "softhyphen"],
        )

    def test_the_places_of_a_t1_font_are_read_as_its_letters(self):
        """What a PDF with a font of bitmaps gives for the letters of TeX's T1 encoding that ASCII has no code for. Text
        without one stays the string it was, and so does a place that prints no letter."""
        samples = ["\x1crst e\x1ecient \x1dow o\x1b \x1f \x10x\x11 1\x152", "plain \t\n text", "a\x17b"]
        js = (
            js_const("PLACED")
            + "\n"
            + fns("placedLetters")
            + "\nconsole.log(JSON.stringify(%s.map(placedLetters)));" % json.dumps(samples)
        )
        self.assertEqual(
            node_json(self, js),
            ["first efficient flow off ffl \u201cx\u201d 1\u20132", *samples[1:]],
        )

    def test_fold_maps_every_folded_character_back_to_its_source(self):
        """at[i] is where the source cluster of folded character i starts, and at ends with the source's length: the
        syllable built from three jamo points at the first, and both letters of a ligature at the ligature."""
        src = "A " + unicodedata.normalize("NFD", "한") + FI + "  x"
        js = fns("searchFold") + "\nconsole.log(JSON.stringify(searchFold(%s)));" % json.dumps(src)
        self.assertEqual(node_json(self, js), {"t": "a 한fi x", "at": [0, 1, 2, 5, 5, 6, 8, 9]})

    @settings(max_examples=25, deadline=None)
    @given(st.lists(st.text(), min_size=1, max_size=30))
    def test_fold_keeps_its_map_in_step_for_any_text(self, values):
        """For any strings: the map has one entry per folded UTF-16 unit plus the end, never steps back and stays inside
        the source, and the folded text has no run of spaces."""
        js = fns("searchFold") + (
            "\nconsole.log(JSON.stringify(%s.map(s=>{const f=searchFold(s);return [f.t,f.at];})));" % json.dumps(values)
        )
        for value, (text, at) in zip(values, node_json(self, js), strict=True):
            units = len(value.encode("utf-16-le")) // 2
            self.assertEqual(len(at), len(text.encode("utf-16-le")) // 2 + 1, value)
            self.assertEqual(at, sorted(at), value)
            self.assertEqual(at[-1], units, value)
            self.assertTrue(all(0 <= i <= units for i in at), value)
            self.assertNotIn("  ", text)

    def test_lines_join_the_items_of_a_line_and_end_at_its_break(self):
        """Items up to one marked hasEOL are one line - whatever their fonts - with where each item's text starts; an
        empty item that only carries the mark ends the line too, and marked content (no str) is skipped."""
        items = [
            {"str": "Tide ", "hasEOL": False},
            {"type": "beginMarkedContent"},
            {"str": "조류", "hasEOL": False},
            {"str": " height", "hasEOL": True},
            {"str": "first", "hasEOL": False},
            {"str": "", "hasEOL": True},
            {"str": "reading", "hasEOL": False},
        ]
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + ("\nconsole.log(JSON.stringify(searchLines(%s).map(l=>[l.t,l.parts])));" % json.dumps(items))
        )
        self.assertEqual(
            node_json(self, js),
            [
                ["tide 조류 height", [{"i": 0, "from": 0}, {"i": 2, "from": 5}, {"i": 3, "from": 7}]],
                ["first", [{"i": 4, "from": 0}]],
                ["reading", [{"i": 6, "from": 0}]],
            ],
        )

    def test_a_text_turned_from_the_one_before_it_starts_a_line(self):
        """PDF.js marks no line end between a plot's upright axis title and the caption after it. Each is a line with a
        place of its own, so the caption is found where it stands. Letters set along a curve, each turned a little
        from the last, stay one line."""

        def item(text, degrees, x, y, width):
            turn = math.radians(degrees)
            across, up = 10 * math.cos(turn), 10 * math.sin(turn)
            return {"str": text, "transform": [across, up, -up, across, x, y], "width": width, "hasEOL": False}

        items = [item("error", 90, 69, 600, 25), item("Figure 1:", 0, 72, 560, 40), item(" ", 0, 112, 560, 3)]
        items += [item("Growth", 0, 115, 560, 30), item("time", -90, 300, 500, 20)]
        items += [item(letter, 30 * at, 100 + 9 * at, 400, 5) for at, letter in enumerate("arc")]
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + (
                "\nconsole.log(JSON.stringify(searchLines(%s).map(l=>[l.t,l.plain,l.box&&l.box.ang])));"
                % json.dumps(items)
            )
        )
        self.assertEqual(
            node_json(self, js),
            [
                ["error", True, 90],
                ["figure 1: growth", True, 0],
                ["time", True, -90],
                ["arc", True, None],
            ],
        )

    def test_a_line_jumping_back_before_its_piece_is_cut_there(self):
        """The lineno package writes a line's number after the line's text, in the margin to its left: an item that
        ends before the piece began starts a piece of its own, so the text keeps running left to right. An item that
        steps back but ends inside the piece stays in it: an accent over the letter before it, a letter wider than the
        accent TeX wrote first, and such a letter at the start of a line, which begins left of its accent."""

        def item(text, x, width, eol=False):
            return {"str": text, "transform": [10, 0, 0, 10, x, 700], "width": width, "hasEOL": eol}

        items = [item("tide height", 72, 55), item("297", 50, 15, True)]
        items += [item("re", 72, 10), item("'", 80, 3), item("sume", 82, 20, True)]
        items += [item("of ", 260, 10), item("^", 270.3, 4.98), item("A", 267.7, 7.47, True)]
        items += [item("`", 134.7, 4.98), item("Ecole", 133.8, 30, True)]
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + (
                "\nconsole.log(JSON.stringify(searchLines(%s).map(l=>[l.t,l.plain,l.box&&l.box.x0])));"
                % json.dumps(items)
            )
        )
        self.assertEqual(
            node_json(self, js),
            [
                ["tide height", False, 72],
                ["297", False, 50],
                ["re'sume", True, 72],
                ["of ^a", True, 260],
                ["`ecole", True, 133.8],
            ],
        )

    def test_a_line_holding_right_to_left_text_is_cut_only_at_a_wide_jump_back(self):
        """LuaLaTeX sets Hebrew and Arabic as one item a word or a kern, each left of the last, so a cut at every jump
        back would take a word apart. Where a line holds an rtl item, a jump back is a cut only when it is wider than the
        font, as a jump ahead is. PDF.js calls the digits and the full stop in Hebrew text ltr, and a stretched word space
        comes close to the font's size: neither is a cut. A number further out in the margin than that is one, after an
        English line that holds a Hebrew word too. What stands apart is read as a word of its own, so the number is not
        run into the word before it."""

        def item(text, x, width, direction="ltr", eol=False):
            transform = [10, 0, 0, 10, x, 700]
            return {"str": text, "dir": direction, "transform": transform, "width": width, "hasEOL": eol}

        reads = "\u05e7\u05d5\u05e8\u05d0"
        items = [item(reads[:3], 387.5, 14, "rtl"), item(reads[3:], 381.9, 5, "rtl")]
        items += [item("12", 362, 10), item(".", 358, 2.5), item("5", 342.9, 5, eol=True)]
        items += [item("the word ", 72, 40), item(reads[:2], 125, 10, "rtl"), item(reads[2:], 115, 9, "rtl")]
        items += [item(" stands", 135, 30), item("7", 57, 5, eol=True)]
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + (
                "\nconsole.log(JSON.stringify(searchLines(%s).map(l=>[l.t,l.plain,l.box&&l.box.x0])));"
                % json.dumps(items)
            )
        )
        self.assertEqual(
            node_json(self, js),
            [
                [reads + " 12.", False, 358],
                ["5", False, 342.9],
                ["the word ", False, 72],
                [reads + " stands", False, 115],
                ["7", False, 57],
            ],
        )

    def pieces(self, items):
        """The pieces of the lines of these PDF.js items: each one's text, whether its line is in one piece, and its box
        as [left, right, baseline, font size]."""
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + "\nconsole.log(JSON.stringify(searchLines(%s).map(l=>[l.t,l.plain,l.box&&[l.box.x0,l.box.x1,l.box.y,l.box.size]])));"
            % json.dumps(items)
        )
        return [tuple(piece) for piece in node_json(self, js)]

    def test_a_printed_line_that_sets_a_part_of_a_formula_over_another_is_one_line(self):
        """PDF.js ends a line between a superscript and the subscript under it, and between a numerator and its
        denominator. The printed line is one all the same, with a space between what stood apart, and it stands on the
        baseline of its text in its text's size: with a fraction inside it, before its text - where it starts at the
        wider of the two - or after it, over something far wider, with two formulas, with a sum, whose sign is as large
        as the text and hangs off it and makes no word with the limits beside it, with a fraction in the text's size, with
        one as large whose numerator stands off the text by as much as its denominator is wider, with one that starts the
        line and whose numerator has a superscript of its own, with its word spaces stretched nearly as wide as its font,
        with most of it in small capitals, with a subscript drawn back under a slanted letter, with the text behind the
        formula a little lower than the text before it, with a line of its own under a letter, with a root's sign, which
        hangs as far above what follows it as the line before would, and with a function or a sum in both parts of a
        fraction, whose spaces part no columns."""
        whole = [72, 300, 700, 10]
        two = stacked("tide ", "2", "i", " at ", 72, 120, 700) + stacked("", "a", "b", " noon", 120, 300, 700)
        two[3]["hasEOL"] = False
        total = [
            line_item("go", 72, 82, 700, 10, eol=False),
            line_item("P", 82, 92.5, 707.5, 10, eol=False),
            line_item("n", 92.5, 96, 704.5, 7),
            line_item("i=1", 92.5, 105, 697, 7, eol=False),
            line_item("at", 107, 117, 700, 10),
        ]
        scripted = [
            line_item("x", 72, 76, 705.9, 7, eol=False),
            line_item("2", 76, 79, 708.5, 5.5),
            line_item("y", 72, 76, 695.3, 7),
            line_item(" of the tide", 82, 300, 700, 10),
        ]
        scripted[2]["hasEOL"] = False
        full = [
            line_item("half ", 72, 97, 700, 10),
            line_item("a", 97, 102, 706.8, 10),
            line_item("b", 97, 102, 693.2, 10, eol=False),
            line_item(" a tide", 103, 300, 700, 10),
        ]
        wider = [
            line_item("half ", 72, 97, 700, 10, eol=False),
            line_item("a", 117, 122, 706.8, 10),
            line_item("b + c + d", 97, 142, 693.2, 10, eol=False),
            line_item(" a tide", 142, 300, 700, 10),
        ]
        indexed = [
            line_item("half ", 72, 97, 700, 10, eol=False),
            line_item("x", 97, 102, 706.8, 10, eol=False),
            line_item("i", 102, 105, 705.3, 7),
            line_item("n", 98.5, 103.5, 693.2, 10, eol=False),
            line_item(" a tide", 106, 300, 700, 10),
        ]
        root = [
            line_item("so 2", 72, 92, 700, 10, eol=False),
            line_item("\u221a", 92, 102, 710.5, 10),
            line_item("s of the tide", 102, 300, 700, 10),
        ]
        last = [
            line_item("the tide ", 72, 117, 700, 10, eol=False),
            line_item("a", 117, 122, 706.8, 10),
            line_item("b", 117, 122, 693.2, 10),
        ]
        stretched = [line_item("the", 72, 87, 700, 10, eol=False), line_item(" ", 87, 96, 700, 10, eol=False)]
        stretched += stacked("tide x", "2", "i", " of it", 96, 300, 700)
        capitals = [
            line_item("T", 72, 77, 700, 10, eol=False),
            line_item("HE KEEPER READS", 77, 150, 700, 8, eol=False),
        ]
        capitals += stacked(" x", "2", "i", " too", 150, 180, 700)
        slanted = stacked("ions N", "+", "a", " at noon", 72, 300, 700)
        slanted[2]["transform"][4] -= 2
        lower = stacked("the x", "2", "i", " of the tide", 72, 300, 700)
        lower[-1]["transform"][5] -= 0.7
        underlined = [
            line_item("b", 72, 77, 700, 10),
            line_item("_", 72, 77, 698, 10, eol=False),
            line_item(" is the tide", 77, 300, 700, 10),
        ]
        cases = {
            "over something far wider": (
                stacked("half ", "a", "bcdefghij", " a tide", 72, 300, 700, 3.9, 3.5),
                "half a bcdefghij a tide",
                whole,
            ),
            "scripts": (stacked("the x", "2", "i", " of the tide", 72, 300, 700), "the x2 i of the tide", whole),
            "a wide script over a narrow one": (
                stacked("the x", "(r+1)s", "i", " of the tide", 72, 300, 700),
                "the x(r+1)s i of the tide",
                whole,
            ),
            "a fraction": (stacked("half ", "ab", "c", " a tide", 72, 300, 700, 3.9, 3.5), "half ab c a tide", whole),
            "at the start": (stacked("", "a", "bcd", " of it", 72, 300, 700, 3.9, 3.5), "a bcd of it", whole),
            "at the end": (stacked("the tide ", "a", "b", "", 72, 300, 700), "the tide a b", [72, 120.5, 700, 10]),
            "two of them": (two, "tide 2 i at a b noon", whole),
            "a sum": (total, "gopn i=1at", [72, 117, 700, 10]),
            "a fraction as large as the text": (full, "half a b a tide", whole),
            "one as large over a wider part": (wider, "half a b + c + d a tide", whole),
            "one as large with an index": (indexed, "half xi n a tide", whole),
            "a root": (root, "so 2\u221a s of the tide", whole),
            "one as large at the end": (last, "the tide a b", [72, 122, 700, 10]),
            "a word for a subscript": (
                stacked("the x", "2", "max", "", 72, 0, 700),
                "the x2 max",
                [72, 107.5, 700, 10],
            ),
            "functions in a fraction": (
                stacked("half ", "log n", "\u2202 t", " a tide", 72, 300, 700, 3.9, 3.5),
                "half log n \u2202 t a tide",
                whole,
            ),
            "a function over a function": (
                stacked("half ", "log n", "log t", " a tide", 72, 300, 700, 3.9, 3.5),
                "half log n log t a tide",
                whole,
            ),
            "two letters over one": (
                stacked("half ", "a b", "c", " a tide", 72, 300, 700, 3.9, 3.5),
                "half a b c a tide",
                whole,
            ),
            "one letter over two": (
                stacked("half ", "a", "b c", " a tide", 72, 300, 700, 3.9, 3.5),
                "half a b c a tide",
                whole,
            ),
            "sums in a fraction": (
                stacked("half ", "a + b", "c + d", " a tide", 72, 300, 700, 3.9, 3.5),
                "half a + b c + d a tide",
                whole,
            ),
            "a superscript in a numerator": (scripted, "x2 y of the tide", whole),
            "stretched word spaces": (stretched, "the tide x2 i of it", whole),
            "small capitals": (capitals, "the keeper reads x2 i too", [72, 180, 700, 10]),
            "a subscript drawn back": (slanted, "ions n+ a at noon", whole),
            "text a little lower": (lower, "the x2 i of the tide", [72, 300, 699.3, 10]),
            "an underlined letter": (underlined, "b _ is the tide", whole),
        }
        for name, (items, text, box) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.pieces(items), [(text, True, box)])

    def test_rows_of_ink_that_are_no_part_of_one_printed_line_stay_lines(self):
        """What stands under or beside a line as a formula's part could, but is none, is a line of its own: the next line
        of a footnote, a large letter at the start of a paragraph and the lines beside it, a short line with a display
        beside it half a line lower, a sign further up or down than any script, two labels of a figure on one baseline
        or nearly on one, of one size or two, close to each other or not, a column of small text and a larger one beside
        it, a cell a gap away, and a line set the other way. So are the lines of small text beside a label in large type,
        the numbers over two bars that touch, a label set lower than a line's text ever is, and a fraction in a table with the
        row under it. A word of letters from right to left is left as PDF.js gave it."""
        reads = "\u05e7\u05d5\u05e8\u05d0"
        hebrew = [line_item(reads, 72, 100, 700, 10), line_item("2", 100, 103.5, 703.6, 7)]
        hebrew[0]["dir"] = "rtl"
        cases = {
            "a footnote": [line_item("one line of it", 72, 300, 700, 8), line_item("and the next", 72, 280, 690.5, 8)],
            "a large letter": [
                line_item("T", 72, 95, 676, 30),
                line_item("he keeper reads", 97, 300, 697, 10),
                line_item("the gauge", 97, 300, 685, 10),
            ],
            "a large letter two lines deep": [
                line_item("T", 72, 87, 688, 20.66),
                line_item("he keeper reads", 89, 300, 700, 9.96),
                line_item("the gauge", 89, 300, 688, 9.96),
            ],
            "a large letter twice the text's size": [
                line_item("T", 72, 87, 688, 19.92),
                line_item("he keeper reads", 88, 300, 700, 9.96),
                line_item("the gauge", 88, 300, 688, 9.96),
            ],
            "a large letter beside short lines": [
                line_item("T", 72, 87, 688, 20.66),
                line_item("he keeper", 88, 133, 700, 9.96),
                line_item("the gauge", 88, 133, 688, 9.96),
            ],
            "a display beside a line": [line_item("so that", 72, 107, 700, 10), line_item("E = mc", 112, 150, 694, 10)],
            "a sign above the line": [line_item("tide", 72, 92, 700, 10), line_item("2", 92, 95.5, 712, 7)],
            "a sign below the line": [line_item("tide", 72, 92, 700, 10), line_item("2", 92, 95.5, 691, 7)],
            "labels": [line_item("10", 72, 82, 700, 10), line_item("20", 88, 98, 700, 10)],
            "labels close to each other": [line_item("7", 72, 77, 700, 10), line_item("8", 80, 85, 700, 10)],
            "columns of two sizes": [
                line_item("the northern shore", 72, 172, 700, 8),
                line_item("east end of the bay", 180, 280, 700, 10),
            ],
            "labels nearly on one baseline": [
                line_item("North", 72, 96, 700, 10),
                line_item("East", 104, 124, 700.1, 10),
            ],
            "labels of two sizes": [line_item("North", 72, 96, 700, 10), line_item("East", 104, 122, 700, 9)],
            "a label and a larger one close to it": [
                line_item("North", 72, 92, 700, 8),
                line_item("East", 96, 116, 700, 10),
            ],
            "a label and a smaller one": [line_item("North", 72, 96, 700, 10), line_item("East", 101, 116, 700, 7)],
            "a cell": [line_item("tide", 72, 92, 700, 10), line_item("2", 104, 107.5, 703.6, 7)],
            "another direction": [line_item("tide", 72, 92, 700, 10), line_item("2", 92, 95.5, 703.6, 7, turned=True)],
            "another direction before it": [
                line_item("2", 72, 75.5, 703.9, 7, turned=True),
                line_item("tide", 75.5, 95.5, 700, 10),
            ],
            "right to left": hebrew,
            "small lines beside a label in large type": [
                line_item("Tide", 72, 100, 700, 14),
                line_item("kept by the harbour", 103, 170, 706, 9),
                line_item("since last spring", 103, 160, 695, 9),
            ],
            "small Hangul lines beside a label in large type": [
                line_item("\uc870\uc704", 72, 100, 700, 14),
                line_item("\uac12\uc744 \uc7b0 \ub4a4\uc5d0", 103, 170, 706, 9),
                line_item("\uacf3\uc744 \ub5a0\ub098", 103, 160, 695, 9),
            ],
            "a label a little lower": [
                line_item("so that", 72, 107, 700, 10),
                line_item("E = mc", 108, 140, 698.5, 10),
            ],
            "the numbers over two bars": [line_item("12", 72, 82, 700, 10), line_item("31", 81.5, 91.5, 705, 10)],
            "a fraction over the next row": [
                line_item("1", 72, 75.5, 703.9, 7),
                line_item("b", 72, 75.5, 696.5, 7),
                line_item("height", 76, 106, 688, 10),
            ],
        }
        for name, items in cases.items():
            with self.subTest(name):
                lines = [(text, plain) for text, plain, _ in self.pieces(items)]
                self.assertEqual(lines, [(item["str"].lower(), True) for item in items])

    def test_a_line_put_together_again_is_cut_where_any_line_is(self):
        """A row of a table is left in the pieces PDF.js and the gaps between the cells cut it into, where the gap is wider
        than the formula's small letters alone, or narrower than they are and wider than a word space, too, beside a cell in
        small type as well, and where PDF.js ends a line at the gap and where it does not, so that no phrase runs from cell
        to cell. A number in the margin, on either side, stays a piece of its own with its own size beside a line that
        starts or ends with a fraction or starts with a sum, whose sign hangs off the baseline, and keeps no line that
        ends in text from being put together."""
        row = [
            *stacked("q", "2", "i", "", 72, 0, 700),
            *stacked("", "a", "b", " b", 120, 135, 700),
            line_item("7", 170, 175, 700, 10),
        ]
        row[2]["hasEOL"] = row[-2]["hasEOL"] = False  # the pen goes on to the right
        self.assertEqual(
            [(text, plain) for text, plain, _ in self.pieces(row)],
            [("q2", True), ("i", False), ("a", False), ("b b", False), ("7", False)],
        )
        page = []
        for k, (before, after) in enumerate((("", " of the tide"), ("the tide is ", ""), ("so ", " it is"))):
            y = 700 - 14 * k
            page += stacked(before, "a", "b", after, 126, 484, y)
            page[-1]["hasEOL"] = False
            page.append(line_item(str(k + 1), 110, 113, y, 6))
        self.assertEqual(self.read(page, [])[0], ["1", "2", "3"])
        for number in page[-1:0:-1]:
            if number["str"].isdigit() and number["transform"][0] == 6:
                number["transform"] = [*number["transform"][:4], 500, number["transform"][5]]
        numbers, hits = self.read(page, ["a b of the tide the tide is", "so a b it is"])
        self.assertEqual((numbers, [len(found) for found in hits]), (["1", "2", "3"], [1, 1]))
        boxes = [box for text, _, box in self.pieces(page) if text in "123"]
        self.assertEqual(boxes, [[500, 503, 700 - 14 * k, 6] for k in range(3)])
        page[0:0] = [
            line_item("P", 126, 136.5, 721.5, 10, eol=False),
            line_item("n", 136.5, 140, 718.5, 7),
            line_item("i=1", 136.5, 149, 711, 7, eol=False),
            line_item(" the tide", 149, 484, 714, 10, eol=False),
            line_item("0", 110, 113, 714, 6),
        ]
        self.assertEqual(self.read(page, [])[0], ["0", "1", "2", "3"])
        formulas = (("scripts", "x", 3.6, 2.5), ("fractions", "", 3.9, 3.5))
        gaps = ((8.5, 10), (6.5, 10), (8.5, 8))  # and the size of the first row's second cell
        for (name, x, rise, drop), (gap, size), ends in itertools.product(formulas, gaps, (False, True)):
            table = []
            for k, cell in enumerate(("height", "depth")):
                table += stacked(x, "2", "i", "", 72, 0, 700 - 12 * k, rise, drop)
                table[-1]["hasEOL"] = ends
                left = 75.5 + 5 * len(x) + gap
                table.append(line_item(cell, left, left + 25, 700 - 12 * k, 10 if k else size))
            with self.subTest(name, gap=gap, size=size, ends=ends):
                # a cell that is a line of its own reads on into the line under it, as any short line set in does
                queries = ["i height", "2 height"] + ([] if ends else ["height 2", "height " + (x or "2")])
                self.assertEqual(self.read(table, queries)[1], [[]] * len(queries))
        # The next cell starts with small letters of its own: a footnote's mark, or a fraction, whose numerator is in the
        # row of the first cell's last part and whose denominator is in the row of the text behind it. Narrow cells join
        # nothing as it is.
        for name, x, rise, drop in formulas:
            for over, right in itertools.product(("", "p", "ps"), (120, 250)):
                table = []
                for k, cell in enumerate(("height", "depth")):
                    y, left = 700 - 12 * k, 75.5 + 5 * len(x) + 6.5
                    table += stacked(x, "2", "i", "", 72, 0, y, rise, drop)
                    table[-1]["hasEOL"] = False
                    if not over:
                        table.append(line_item("3", left, left + 3.5, y + 3.6, 7, eol=False))
                        table.append(line_item(cell, left + 3.5, right, y, 10))
                    else:
                        table += stacked("", over, "q", cell, left, right, y, 3.9, 3.5)
                with self.subTest(name, over=over, right=right):
                    self.assertEqual(self.read(table, ["height " + (x or "2")])[1], [[]])

    def test_two_cells_beside_one_that_is_two_rows_high_are_no_fraction(self):
        """A table may set one cell in the middle of two rows, and its neighbours stand over each other beside it as a
        numerator and a denominator do. PDF.js runs the one into the row it writes it next to. The other one is no part of
        that line where it stands as far off as a table's next row does, whatever the two hold, nor in a table set wider
        where it holds a word or a number of three digits, a decimal too, whichever side it stands on."""
        cells = ((12, "1", "2"), (12, "12", "34"), (10, "12", "34"))
        cells += tuple((14.5, *pair) for pair in (("noon", "dusk"), ("104", "208"), ("57.1", "47.9")))
        for (pitch, upper, lower), side in itertools.product(cells, ("behind", "before")):
            tall, left = (72, 106) if side == "behind" else (96, 72)
            rows = [line_item(text, left, left + 20, 700 - pitch * k, 10) for k, text in enumerate((upper, lower))]
            middle = line_item("harbour", tall, tall + 30, 700 - pitch / 2, 10)
            items = [middle, *rows] if side == "behind" else [*rows, middle]
            items[0 if side == "behind" else 1]["hasEOL"] = False
            alone = lower if side == "behind" else upper
            with self.subTest(upper=upper, pitch=pitch, side=side):
                self.assertIn(alone, [text for text, _, _ in self.pieces(items)])

    def test_the_rows_of_a_matrix_in_a_line_are_no_fraction(self):
        """A matrix between two stretches of text stands as a fraction as large as the text does, but for its rows, which
        are as near to each other as two lines. Its columns are no wider apart than words, and a phrase from the end of
        one row to the start of the next is none. A small matrix stands in a line as a fraction or two scripts do, but
        for the columns both its rows have: behind a superscript or not, and with PDF.js's end of a line behind its last
        row or not."""
        line = [
            line_item("the map (", 72, 117, 700, 10, eol=False),
            *(line_item(sign, x, x + 5, 706.2, 10, eol=x > 120) for sign, x in (("1", 117), ("0", 127))),
            *(line_item(sign, x, x + 5, 693.8, 10, eol=False) for sign, x in (("0", 117), ("1", 127))),
            line_item(") is kept", 132, 300, 700, 10),
        ]
        self.assertEqual(self.read(line, ["1 0 0 1", "10 01", ") is kept"])[1], [[], [], [[") is kept"]]])
        for (upper, lower), ends, scripts in itertools.product(
            (("1 0", "0 \u22121"), ("a b", "c d")), *[(False, True)] * 2
        ):
            small = [line_item("the map", 72, 107, 700, 10, eol=False)]
            if scripts:
                small += [line_item("2", 107, 110.5, 703.6, 7), line_item("i", 107, 110.5, 697.5, 7, eol=False)]
            small += [
                line_item(upper, 112, 123, 703.3, 7),
                line_item(lower, 112, 123, 697.3, 7, eol=ends),
                line_item(" is kept", 125, 300, 700, 10),
            ]
            with self.subTest(upper, ends=ends, scripts=scripts):
                self.assertEqual(self.read(small, [upper + " " + lower, upper[-1] + " " + lower[0]])[1], [[], []])

    def test_a_short_line_put_together_joins_no_other_short_line(self):
        """A cell that holds a formula reaches its column's right edge as any cell may, over or under the next one: no
        phrase runs from cell to cell, where the cell with the formula is put together from rows. A paragraph's lines are
        wider than a cell, and one does."""
        for wide, found in ((60, []), (140, []), (160, ["mean", "depths"])):
            cell, other = (
                stacked("x", "2", "i", " mean", 72, 72 + wide, 700),
                line_item("depths", 72, 72 + wide, 688, 10),
            )
            over = line_item("height", 72, 72 + wide, 712, 10)
            with self.subTest(wide=wide):
                hits = self.read([over, *cell, other], ["mean depths", "height x2"])[1]
                self.assertEqual(hits, [[found], [["height", "x2"]]] if found else [[], []])

    def test_a_cells_second_line_is_no_numerator_of_the_cell_under_its_gap(self):
        """A cell of two lines stands in the middle of its row, so its first line is as far above the row's text as a
        numerator, and what PDF.js writes next starts under it and to its left, as a wider denominator does. The gap
        before the cell, which is wider than the font, is measured to the cell all the same, for it holds a word, or a
        number, in the text's size."""
        for first in ("run", "104"):
            head = [
                line_item("Sensor", 80, 113, 700, 12, eol=False),
                line_item(first, 126, 143.5, 708, 12),
                line_item("mean", 121, 148.3, 700, 12, eol=False),
                line_item(" unit", 148.3, 179.5, 700, 12),
            ]
            with self.subTest(first):
                self.assertEqual([text for text, _, _ in self.pieces(head)], ["sensor", first, "mean unit"])

    def test_a_rows_number_takes_up_no_denominator_of_the_row_above(self):
        """A table numbers its rows, and the formula beside each number is a fraction as large as the text. PDF.js runs the
        number into the row of the numerator, and the denominator of the formula above stands just over that, where a
        numerator of it might, but to the right of the number: it is no part of this row."""
        table = []
        for k, (over, under, wide) in enumerate((("m", "n", 9), ("xy", "m + n", 27), ("w", "z", 7))):
            y, middle = 655 - 18 * k, 183 + wide / 2
            table.append(line_item(str(k + 1), 160, 165, y, 10, eol=False))
            table += [
                line_item(text, middle - width / 2, middle + width / 2, y + up, 10)
                for text, width, up in ((over, 5.3 * len(over), 6.7), (under, 5.4 * len(under), -6.8))
            ]
        self.assertEqual(self.read(table, ["n 2", "n xy", "2 xy"])[1], [[], [], []])

    def test_a_part_is_measured_with_all_that_was_put_together_with_it(self):
        """What goes on with a line stands right of all its text, behind the formula too. And a line in small type, itself
        put together from a letter with two scripts and the words around it, is a part of larger text beside it only where
        all of it may be: its words together, its smallest letter, and its lowest and highest one. So may a row as large
        as the text that holds a number behind a letter with two scripts. A letter as large as the text is no part of
        smaller text it stands under."""
        self.assertEqual(
            [
                text
                for text, _, _ in self.pieces(
                    [*stacked("the x", "2", "i", " of the tide", 72, 300, 700), line_item("3", 150, 153.5, 694, 7)]
                )
            ],
            ["the x2 i of the tide", "3"],
        )
        small = [
            line_item("tides x", 72, 97, 704, 7, eol=False),
            line_item("2", 97, 99.5, 706.5, 5),
            line_item("i", 97, 99.5, 702.5, 5, eol=False),
            line_item(" noon", 99.5, 115, 704, 7),
        ]
        cases = {
            "words": ([*small, line_item("height", 117, 147, 700, 10)], ["tides x2 i noon", "height"]),
            "its smallest letter": (
                [
                    line_item("sun x", 72, 97, 705, 10),
                    line_item("i", 97, 99.5, 703, 5),
                    line_item("T", 101, 115, 700, 20),
                ],
                ["sun x i", "t"],
            ),
            "its lowest letter": (
                [
                    line_item("sun x", 72, 92, 694, 7),
                    line_item("i", 92, 94.5, 691.9, 5),
                    line_item("tide", 95, 115, 700, 10),
                ],
                ["sun x i", "tide"],
            ),
            "its highest letter": (
                [
                    line_item("sun x", 72, 92, 707, 7),
                    line_item("i", 92, 94.5, 709.5, 5),
                    line_item("tide", 95, 115, 700, 10),
                ],
                ["sun x i", "tide"],
            ),
            "its number": (
                [
                    *stacked("x", "2", "i", " + 104", 72, 108, 704),
                    line_item("b", 88, 91.5, 695, 7, eol=False),
                    line_item(" tide", 108, 130, 700, 10),
                ],
                ["x2 i + 104", "b", " tide"],
            ),
            "a larger letter": (
                [
                    line_item("x", 72, 75.5, 700, 7, eol=False),
                    line_item("2", 75.5, 80, 702.5, 5),
                    line_item("E", 76, 83, 698, 10),
                ],
                ["x2", "e"],
            ),
            "a sign between a part and the text": (
                [
                    line_item("2", 81, 84, 703.9, 7),
                    line_item("b", 75, 78, 696.5, 7),
                    line_item("tide", 84, 105, 700, 10),
                ],
                ["2", "b tide"],
            ),
        }
        for name, (items, texts) in cases.items():
            with self.subTest(name):
                self.assertEqual([text for text, _, _ in self.pieces(items)], texts)

    def test_scripts_a_cell_away_from_the_text_before_them_are_no_part_of_its_line(self):
        """A numerator may stand far from the text before it, in the middle of a wider denominator, which then starts
        right behind that text. A cell whose symbol has two scripts stands as far off, and so does what is under it: the
        rows are left apart. What stands under the gap itself is no denominator either."""
        for under, left, right in (("i", 112, 115.5), ("i+1", 108.5, 119), ("i", 100, 103.5)):
            items = [
                line_item("tide ", 72, 97, 700, 10, eol=False),
                line_item("2", 112, 115.5, 703.6, 7),
                line_item(under, left, right, 697.5, 7),
            ]
            with self.subTest(under, left=left):
                self.assertEqual([text.strip() for text, _, _ in self.pieces(items)], ["tide", "2", under])

    def test_a_row_left_apart_for_a_gap_joins_no_line_put_together(self):
        """In a narrow table of formulas one row may hold a gap no text has, for it holds the widest cell of its column,
        and the next one none: the one is left as PDF.js gives it and the other is one line. No phrase runs from row to
        row, whichever comes first and wider than a cell or not. In a paragraph, whose lines are wider than such a table,
        one does: there a word space stretched wide leaves the line above in pieces."""
        for x, (first, second), right in itertools.product(("x", ""), ((8.5, 5), (5, 8.5)), (120, 250)):
            table = []
            for k, (gap, cell) in enumerate(((first, "height"), (second, "depths"))):
                y, end = 700 - 12 * k, 75.5 + 5 * len(x)
                table += [*stacked(x, "2", "i", "", 72, 0, y, 3.9, 3.5), line_item(cell, end + gap, right, y, 10)]
            with self.subTest(x=x, first=first, right=right):
                rows = [table[: len(table) // 2], table[len(table) // 2 :]]
                self.assertEqual(sorted(len(self.pieces(row)) for row in rows), [1, 2 if x else 3])
                queries = ["height " + (x or "2"), "height " + x + "2 i depths"]
                self.assertEqual(self.read(table, queries)[1], [[], []])
        text = [
            *stacked("x", "2", "i", "", 72, 0, 700),
            line_item("is the height of the tide at noon and", 89, 300, 700, 10),
            *stacked("at dusk x", "2", "i", " is the depth", 72, 300, 688),
        ]
        self.assertEqual([plain for _, plain, _ in self.pieces(text)], [True] * 3)
        self.assertEqual(self.read(text, ["noon and at dusk"])[1], [[["noon and", "at dusk"]]])

    def test_a_short_last_line_is_read_on_from_a_line_cut_at_a_tall_formula(self):
        """A bracket too tall for its line leaves the line in pieces, side by side. The last one ends at the column's edge
        and the phrase runs on from it into the next line, as short as that may be, for both start at one edge: the
        piece is no cell of a table, whose next row starts far to the left of it."""
        line = [
            line_item("the height", 72, 145, 700, 10),
            line_item("(", 147, 153, 711, 10),
            line_item("N", 153, 161, 700, 10),
            line_item(")", 161, 167, 711, 10),
            line_item("of the tide and", 170, 300, 700, 10),
        ]
        last = line_item("ends.", 72, 97, 688, 10)
        self.assertEqual([text for text, _, _ in self.pieces(line)], ["the height", "(", "n", ")", "of the tide and"])
        self.assertEqual(self.read([*line, last], ["tide and ends"])[1], [[["tide and", "ends"]]])
        cells = [line_item("height", 72, 102, 700, 10), line_item("of the tide and", 200, 300, 700, 10)]
        self.assertEqual(self.read([*cells, last], ["tide and ends"])[1], [[]])
        # A line elsewhere on the page that ends where a figure's label starts makes no line with it.
        labels = [
            line_item(*label, 10)
            for label in (("the height", 72, 300, 700), ("noon", 305, 345, 500), ("dusk", 150, 200, 488))
        ]
        self.assertEqual(self.read(labels, ["noon dusk"])[1], [[]])

    def test_a_page_of_signs_without_end_is_read(self):
        """A drawing may set more small signs in a row than a call takes arguments, and a letter behind them all. It may
        also set as many pairs of a sign and the letter under it in one place, each pair a line that takes up the one
        before it; they are read in a time that grows with their number, not with its square."""
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + "\nconst sign=(str,x,size)=>({str,transform:[size,0,0,size,x,700],width:3,hasEOL:true});"
            + "const items=Array.from({length:150000},(_,i)=>sign('a',3*i,7));items.push(sign('T',450000,10));"
            + "console.log(JSON.stringify(searchLines(items).map(l=>l.parts.length)));"
        )
        self.assertEqual(node_json(self, js), [150001])
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + "\nconst sign=(str,x,y,size,hasEOL)=>({str,transform:[size,0,0,size,x,y],width:2,hasEOL});"
            + "const items=Array.from({length:150000},()=>[sign('a',0,73.5,7,false),sign('T',4,70,10,true)]).flat();"
            + "console.log(JSON.stringify(searchLines(items).map(l=>l.parts.length)));"
        )
        self.assertEqual(node_json(self, js), [300000])

    def test_a_formulas_parts_are_no_letters_of_one_word(self):
        """Single letters with a space between each are a word set wide, and found with the spaces or without. The letters
        of a fraction and the article behind it are not: the space between them is typed. A word set wide in front of a
        formula is still one."""
        items = stacked("Let ", "a", "b", " a day be it", 72, 300, 700, 3.9, 3.5)
        self.assertEqual(self.read(items, ["ab", "aba day", "let a b a day"])[1], [[], [], [["let a b a day"]]])
        wide = stacked("t i d e ", "a", "b", " of it", 72, 300, 700, 3.9, 3.5)
        self.assertEqual(self.read(wide, ["tide", "tide a b of"])[1], [[["t i d e"]], [["t i d e a b of"]]])

    def test_what_the_pen_goes_on_to_elsewhere_on_the_page_has_no_say_in_a_line(self):
        """PDF.js marks no line end where the pen goes on to the right, however far up: a footnote's last line and a
        figure's label in larger type, or the last line of a column and the first of the next, are one row. The footnote's
        lines stay lines and a phrase is found over the end of one; and a line with a formula that goes on in the next column
        is left as PDF.js gives it, for the line over it still runs on into its first piece."""
        note = [
            line_item("the keeper of the gauge reads", 72, 300, 700, 8),
            line_item("the tide twice a day and sends", 72, 300, 691, 8),
            line_item("word by the post.", 72, 200, 682, 8, eol=False),
            line_item("10 mm", 324, 352, 760, 10),
        ]
        self.assertEqual(self.read(note, ["reads the tide"])[1], [[["reads", "the tide"]]])
        columns = [
            line_item("the keeper reads the gauge of the harbour and", 72, 300, 112, 10),
            *stacked("the tide x", "2", "i", " ends", 72, 300, 100),
            line_item("Notes", 312, 332, 700, 8),
        ]
        columns[-2]["hasEOL"] = False
        self.assertEqual(
            self.pieces(columns)[1:],
            [
                ("the tide x2", True, [72, 125.5, 100, 10]),
                ("i ends", False, [122, 300, 97.5, 10]),
                ("notes", False, [312, 332, 700, 8]),
            ],
        )
        self.assertEqual(self.read(columns, ["harbour and the tide"])[1], [[["harbour and", "the tide"]]])

    def test_every_sign_of_a_page_is_in_one_line_once_and_in_the_order_it_was_written(self):
        """Putting rows together loses no ink and reads none twice, wherever it stands and whatever its size: on pages of
        signs strewn at random, near enough to each other to be taken for formulas, the pieces hold every item once, and
        each piece holds its items in the order of the page's text."""
        random = Random(722)
        pages = []
        for _ in range(600):
            x, y, page = 72.0, 700.0, []
            for _ in range(random.randint(1, 14)):
                wide = random.choice((3, 5, 20, 60))
                size = random.choice((5, 7, 7, 8, 10, 10, 10, 12, 30))
                page.append(
                    line_item(
                        random.choice(("a", "2", " ", "tide", "")), x, x + wide, y, size, eol=random.random() < 0.5
                    )
                )
                x += random.choice((wide, wide, wide + 3, wide + 12, 0, -2, -wide - 30))
                y += random.choice((0, 0, 0, 3.6, -3.6, 3.9, -7.4, 7.4, -12))
            pages.append(page)
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + "\nconsole.log(JSON.stringify(%s.map(items=>searchLines(items).map(l=>l.parts.map(p=>p.i)))));"
            % json.dumps(pages)
        )
        together = 0
        for page, lines in zip(pages, node_json(self, js), strict=True):
            inked = [index for index, item in enumerate(page) if item["str"].strip()]
            held = [index for line in lines for index in line if page[index]["str"].strip()]
            self.assertEqual(sorted(held), inked)
            self.assertTrue(all(line == sorted(line) for line in lines), lines)
            ends = {index for index, item in enumerate(page) if item["hasEOL"]}
            together += sum(any(index in ends for index in line[:-1]) for line in lines)
        self.assertGreater(together, 50)  # or the pages held nothing to put together

    def read(self, items, queries):
        """What a page of these PDF.js items gives: the text of each piece it holds to be a line's number in the margin,
        and for each query its hits, each as the text of the pieces it lies on, in the order the search steps through."""
        js = (
            consts(
                "SEARCH_BREAK",
                "SEARCH_CJK",
                "SEARCH_LATIN",
                "SEARCH_EDGE_POINTS",
                "SEARCH_GUTTER",
                "SEARCH_PITCH",
                "SEARCH_ACCENTS",
                "SEARCH_RAGGED",
                *LINE_CONSTANTS,
            )
            + "\n"
            + fns(
                *LINE_FUNCTIONS,
                "searchBlocks",
                "searchGutter",
                "searchEdges",
                "searchWide",
                "searchRagged",
                "searchIsMended",
                "searchHeads",
                "searchJoin",
                "searchSpaced",
                "searchFlow",
                "searchCharacter",
                "searchPattern",
                "searchFind",
            )
            + "\nconst L=searchLines(%s),F=searchFlow(L);" % json.dumps(items)
            + "const hits=q=>searchFind(F,searchPattern(searchFold(q).t.trim())).map(h=>h.map(([i,a,b])=>L[i].t.slice(a,b)));"
            + "console.log(JSON.stringify([L.filter(l=>l.margin).map(l=>l.t.trim()),%s.map(hits)]));"
            % json.dumps(queries)
        )
        return node_json(self, js)

    def test_a_phrase_runs_over_a_line_end_past_the_numbers_in_the_margin(self):
        """The lineno package writes each line's number after the line's text, in the margin to its left or right, set
        smaller. The number is no part of the text: a phrase is found over the end of a numbered line without it, whether
        every line has one or every fifth, a Hangul line too, and in two columns whose gutter is no wider than LaTeX's
        default, where the right column's numbers stand over the ends of the left one's lines. A wide number a font size
        from the text, which no gap cuts off, is none either."""
        words = [
            "the keeper reads the gauge",
            "twice a day and sends word",
            "by the evening post so that",
            "all is logged",
        ]
        cases = {
            "left": numbered(words, 126, 484, right_end=116),
            "right": numbered(words, 126, 484, right_end=504),
            "right, four digits": numbered(words, 126, 484, right_end=504, first=1200),
            "every fifth": numbered(words * 3, 126, 484, right_end=116, every=5),
            "two columns": numbered(words * 3, 72, 300, right_end=62)
            + numbered(words * 3, 310, 540, right_end=300, first=13),
            "sideways": numbered(words, 126, 484, right_end=116, turned=True),
        }
        for name, items in cases.items():
            with self.subTest(name):
                marked, (over, glued) = self.read(items, ["the gauge twice a day", "gauge 1 twice"])
                copies = sum(item["str"] == words[0] for item in items)
                self.assertEqual(over, [["the gauge", "twice a day"]] * copies)
                self.assertEqual(glued, [])
                self.assertEqual(marked, [item["str"] for item in items if item["str"].isdigit()])
        hangul = numbered(["관측소의 조류 기록은 바뀌", "고 수위가 달라진다 그리고", "끝난다"], 126, 484, right_end=116)
        self.assertEqual(self.read(hangul, ["바뀌고"])[1], [[["바뀌", "고"]]])

    def test_a_phrase_runs_over_the_end_of_a_line_that_holds_a_formula(self):
        """A paragraph is read on over the ends of its lines wherever a fraction or a symbol with two scripts stands in
        them - inside a line, at its start or at its end - and the phrase over the formula itself is found with a space
        between its parts. The next paragraph's line is still none of it."""
        for name, rise, drop in (("scripts", 3.6, 2.5), ("fractions", 3.9, 3.5)):
            items = [
                *stacked("the keeper reads x", "2", "i", " twice and then", 72, 300, 700, rise, drop),
                *stacked("", "2", "i", " again before he", 72, 300, 688, rise, drop),
                line_item("sends the height of the tide by", 72, 300, 676, 10),
                *stacked("the post of y", "2", "i", " at noon.", 72, 200, 664, rise, drop),
                *stacked("Another keeper has x", "2", "i", " too, and the", 72, 300, 628, rise, drop),
            ]
            queries = [
                "and then 2 i again",
                "before he sends the height",
                "tide by the post",
                "reads x2 i twice",
                "at noon. another",
                "the 2 i again",
            ]
            with self.subTest(name):
                self.assertEqual([len(hits) for hits in self.read(items, queries)[1]], [1, 1, 1, 1, 0, 0])

    def test_a_phrase_runs_over_the_end_of_a_line_that_holds_scripts_in_a_fraction(self):
        """The scripts of a fraction's own letters are half as large as the text, and the word space behind them is as wide
        as the text's other spaces, not as theirs."""
        items = [line_item("the keeper reads ", 72, 154, 700, 10, eol=False)]
        for letter, y in (("x", 705), ("y", 696.5)):
            items.append(line_item(letter, 154, 158.5, y, 7, eol=False))
            items.append(line_item("2", 158.5, 162, y + 3, 5))
            items.append(line_item("i", 158.5, 161, y - 2, 5))
        items[-1]["hasEOL"] = False
        items.append(line_item(" ", 161, 167.5, 700, 10, eol=False))
        items += [line_item("of the tide", 167.5, 300, 700, 10), line_item("at the station.", 72, 200, 688, 10)]
        queries = ["reads x2 i y2 i of the tide at the station"]
        self.assertEqual([len(hits) for hits in self.read(items, queries)[1]], [1])

    def test_a_list_item_whose_mark_is_a_symbol_with_scripts_runs_on(self):
        """In a list of symbols the mark in front of the text may hold scripts set over each other. The text clear of it
        runs on into the line under it, as behind any other mark, and not behind an expression: a table's cell."""
        for mark, low, want in (("x", "i", 1), ("x", "i+1", 0), ("", "b+1", 0)):
            items = stacked(mark, "2", low, "", 72, 0, 700)
            items[-1]["hasEOL"] = False
            items += [line_item("height of the", 120, 300, 700, 10), line_item("tide at noon", 120, 200, 688, 10)]
            with self.subTest(mark + low):
                self.assertEqual(len(self.read(items, ["of the tide"])[1][0]), want)

    def test_a_chinese_or_japanese_letter_meets_a_latin_one_with_a_space_or_none(self):
        """TeX sets a narrow space of its own between a Chinese or Japanese letter and a Latin one or a digit, and a PDF
        gives it as a space where it is wide enough. No one types it, and some do: each way finds both. Between two Latin
        words, two Chinese ones and beside Hangul, whose words have spaces, a space is what it was."""
        items = [line_item("第 3 章 Python の型と numpyの配列 を読む", 72, 484, 700)]
        items += [line_item("표 3 의 값 the pier", 72, 484, 600)]
        queries = [
            "第3章python",
            "第 3 章 Python の",
            "型とnumpyの配",
            "型と numpy の配",
            "配列を",
            "表 3",
            "표3의",
            "thepier",
        ]
        found = [len(hits) for hits in self.read(items, queries)[1]]
        self.assertEqual(found, [1, 1, 1, 1, 0, 0, 0, 0])

    def test_a_line_of_japanese_with_latin_words_goes_on_in_one_without(self):
        """The Japanese classes set the Latin letters a twelfth larger than the kana beside them. A line that holds both
        is of the size of its kana, so its paragraph goes on in a line of kana alone, and one after it. A heading whose
        kana are larger is still no part of the paragraph below it, nor is a line of Latin words alone."""

        def mixed(kana, latin, y):
            """A full line at y: its kana in 9.2, the Latin word that ends it in 9.96."""
            return [line_item(kana, 72, 400, y, 9.2, eol=False), line_item(latin, 400, 484, y, 9.96)]

        items = [line_item("表記の見出し", 72, 484, 715.5, 9.96)]
        items += [
            *mixed("この節では型の名前と", "Python", 700),
            line_item("を並べて書く場合の規則", 72, 484, 684.5, 9.2),
        ]
        items += [
            *mixed("を説明する。次の例は", "numpy", 669),
            line_item("only latin words here", 72, 484, 653.5, 9.96),
        ]
        queries = ["名前とPythonを並べ", "場合の規則を説明", "見出しこの節", "numpy only"]
        found = [len(hits) for hits in self.read(items, queries)[1]]
        self.assertEqual(found, [1, 1, 0, 0])

    def test_a_name_in_chinese_does_not_part_a_line_of_another_writing_from_the_next(self):
        """A line of Latin or Korean words that names a place in Chinese letters, which another font sets smaller, is of
        the size of its words, so its paragraph goes on in the next line."""
        for before, after, following, query in (
            ("the term ", " flows across the end of", "the first line into the second", "end of the first"),
            ("이 논문은 ", " 에서 수행된 실험의 첫 줄이", "다음 줄로 이어지는 경우를 본다", "줄이 다음"),
        ):
            with self.subTest(query=query):
                items = [
                    line_item(before, 72, 122, 700, 10, eol=False),
                    line_item("東京", 122, 140.4, 700, 9.2, eol=False),
                    line_item(after, 140.4, 484, 700, 10),
                    line_item(following, 72, 484, 688, 10),
                ]
                self.assertEqual([len(hits) for hits in self.read(items, [query])[1]], [1])

    def test_a_number_in_the_margin_is_still_found_at_its_line(self):
        """Someone who looks for a line's number finds it, and the hits step down the page: the number stands between the
        words of the lines around it."""
        items = numbered(
            ["pier 3 is closed until noon", "and the boats wait outside", "of pier 3 for the tide"],
            126,
            484,
            right_end=116,
        )
        self.assertEqual(self.read(items, ["3", "2"])[1], [[["3"], ["3"], ["3"]], [["2"]]])
        order = self.read(numbered(["one", "two", "3 three"], 126, 484, right_end=116, first=3), ["3"])[1][0]
        self.assertEqual(order, [["3"], ["3"]])

    def test_digits_that_belong_to_the_text_stay_in_it(self):
        """Digits that stand under each other and count up are text wherever they are a part of it: a table's first and
        last column, the page numbers of a contents page, a numbered equation, the labels of a list, of a bibliography and
        of its entries set without brackets, an axis, a page number, footnote marks at the ends of lines, and the years
        that end right-to-left lines."""

        def row(y, *cells):
            """One line of a page: each cell is (text, x, width[, size, up, direction])."""
            whole = [(*cell, *(10, 0, "ltr")[len(cell) - 3 :]) for cell in cells]
            return [
                {"str": text, "dir": direction, "transform": [size, 0, 0, size, x, y + up], "width": width, "hasEOL": k == len(whole) - 1}
                for k, (text, x, width, size, up, direction) in enumerate(whole)
            ]  # fmt: skip

        def rows(build):
            """Six lines, a pitch apart, from build(n) for n from 1."""
            return [item for n in range(1, 7) for item in row(700 - 12 * n, *build(n))]

        names = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]
        cases = {
            "a table's first and last column": rows(lambda n: [(str(n), 72, 5), (names[n - 1], 90, 30), (str(n), 200, 5)]),
            "a full-width table with a small last column": rows(lambda n: [(names[n - 1], 72, 30), (str(n), 480, 4, 7)]),
            "a contents page": rows(lambda n: [("%d Part . . . . . . . ." % n, 72, 390), (str(n), 479, 5)]),
            "equations": rows(lambda n: [("a = b", 250, 30), ("(%d)" % n, 470, 14)]),
            "a list": rows(lambda n: [("%d." % n, 80, 8), ("entry of the list", 95, 90)]),
            "a bibliography": rows(lambda n: [("[%d]" % n, 72, 12), ("A. Author, a title", 90, 90)]),
            "a bibliography without brackets": rows(lambda n: [(str(n), 72, 5), ("A. Author, a title", 90, 90)]),
            "an axis": rows(lambda n: [(str(n), 100, 5)]),
            "a page number": row(700, ("the last line of the page", 72, 400)) + row(40, ("7", 300, 5)),
            "footnote marks": rows(lambda n: [("a line of text that ends in a note", 72, 400), (str(n), 472.5, 4, 7, 3.6)]),
            "years in Hebrew": rows(lambda n: [("\u05d1\u05e9\u05e0\u05ea", 100, 380, 10, 0, "rtl"), (str(2000 + n), 72, 20)]),
        }  # fmt: skip
        for name, items in cases.items():
            with self.subTest(name):
                self.assertEqual(self.read(items, [])[0], [])

    def test_numbers_inside_a_column_are_not_in_its_margin(self):
        """Small numbers beside short lines count up like a margin's, but the paragraphs above and below run over the
        strip they stand in: they are a figure's or a list's, inside the column. A title over both columns runs over the
        numbers in the gutter too, and is one line against a column of them."""
        prose = [line_item("a full line of the paragraph", 72, 500, 700 - 12 * n) for n in range(4)]
        inside = [item for n in range(3) for item in margin_numbered("a label", 90, 130, 640 - 12 * n, n + 1, 136)]
        self.assertEqual(self.read(prose + inside, [])[0], [])
        title = [line_item("a title over both columns", 100, 510, 760)]
        columns = numbered(["words of the column"] * 6, 72, 290, right_end=62) + numbered(
            ["words of the column"] * 6, 322, 540, right_end=312, first=7
        )
        self.assertEqual(self.read(title + columns, [])[0], [str(n) for n in range(1, 13)])

    def found(self, lines, queries):
        """What each query finds in a page of these lines: each line is its text - a full line of a 12pt paragraph at
        x 72-500, each 14pt below the one before - or (text, x0, x1, baseline y[, size, plain]) standing there. The hits
        as lists of [line, from, to] pieces, one piece a line the hit lies on."""
        segs = []
        for i, line in enumerate(lines):
            text, x0, x1, y, size, plain = (
                (line, 72, 500, 700 - 14 * i, 12, True) if isinstance(line, str) else (*line, 12, True)[:6]
            )
            segs.append({"text": text, "plain": plain, "box": {"x0": x0, "x1": x1, "y": y, "size": size, "ang": 0}})
        js = (
            consts(
                "SEARCH_BREAK",
                "SEARCH_CJK",
                "SEARCH_LATIN",
                "SEARCH_UNSPACED",
                "SEARCH_EDGE_POINTS",
                "SEARCH_GUTTER",
                "SEARCH_PITCH",
                "SEARCH_MARK",
                "SEARCH_ACCENTS",
                "SEARCH_RAGGED",
            )
            + "\n"
            + fns(
                "searchFold",
                "searchBlocks",
                "searchGutter",
                "searchEdges",
                "searchWide",
                "searchRagged",
                "searchIsMended",
                "searchHeads",
                "searchJoin",
                "searchSpaced",
                "searchStretches",
                "searchFlow",
                "searchCharacter",
                "searchPattern",
                "searchFind",
            )
            + (
                "\nconst F=searchFlow(%s.map(s=>({t:searchFold(s.text).t,end:s.text.trimEnd().slice(-1),plain:s.plain,box:s.box,parts:[]})));"
                "console.log(JSON.stringify(%s.map(q=>searchFind(F,searchPattern(searchFold(q).t.trim())))));"
                % (json.dumps(segs), json.dumps(queries))
            )
        )
        return node_json(self, js)

    def counts(self, lines, queries):
        """How many hits each query finds on a page of these lines (found)."""
        return dict(zip(queries, [len(h) for h in self.found(lines, queries)], strict=True))

    def test_pdf_rounding_at_indent_limits(self):
        """The PDF can round an indent at either limit, 0.9 and 2.5 font sizes. A genuinely different indent still breaks
        the match."""
        for indent, expected in [(8.94, 0), (8.96, 1), (24.91, 1), (24.93, 0)]:
            with self.subTest(indent=indent):
                lines = [
                    ("first", 306.604 + indent, 557.659, 714.642, 9.9626),
                    ("next", 306.604, 557.662, 702.687, 9.9626),
                ]
                self.assertEqual(self.counts(lines, ["first next"]), {"first next": expected})

    def test_two_short_paragraphs_at_a_hangul_line_pitch_are_read_over_their_line_ends(self):
        """A Korean page at 1.6 font sizes a line whose paragraphs are two or three lines long holds no two full lines that
        start together. A line that ends where another of the page does, at the furthest right edge, within a sentence,
        runs on. One that ends a sentence there, one that stops short of the edge and one that no other line ends with
        do not."""
        short = [
            ("축열조의 온도를 좁은 범위에서 일정하게 유", 100, 400, 700, 10),
            ("지하여 난방 부하를 줄인다", 90, 250, 684, 10),
            ("제어기는 외기 온도에 따라 목표를 스스로 바", 100, 400, 640, 10),
            ("꾸며 사람의 조작을 기다리지 않는다", 90, 300, 624, 10),
        ]
        queries = ["유지하여", "바꾸며"]
        self.assertEqual(self.counts(short, queries), {"유지하여": 1, "바꾸며": 1})
        ended = [(text.replace("일정하게 유", "일정하게 둔다."), *box) for text, *box in short]
        self.assertEqual(self.counts(ended, ["둔다. 지하여", "바꾸며"]), {"둔다. 지하여": 0, "바꾸며": 1})
        lists = [(text, x0, x1 - 3 * at, y, size) for at, (text, x0, x1, y, size) in enumerate(short)]
        self.assertEqual(self.counts(lists, queries), {"유지하여": 0, "바꾸며": 0})

    def test_a_paragraph_that_ends_at_the_edge_is_not_read_on_over_the_space_between_two(self):
        """The page shows its line pitch, 1.3 font sizes, and the next paragraph stands further below than that."""
        apart = [
            ("축열조의 온도를 좁은 범위에서 일정하게 두고", 100, 400, 700, 10),
            ("남은 열은 밤에 쓰도록 모아 두는 방법을 유", 100, 400, 687, 10),
            ("지하는 데 드는 비용을 겨울과 여름으로 나누", 100, 400, 668, 10),
            ("어 살핀 다음에 두 값을 서로 견주어 본다", 100, 380, 655, 10),
        ]
        queries = ["유지하는", "나누어", "두고 남은"]
        self.assertEqual(self.counts(apart, queries), {"유지하는": 0, "나누어": 1, "두고 남은": 1})
        even = [(*line[:3], y, 10) for line, y in zip(apart, (700, 681, 662, 643), strict=True)]
        self.assertEqual(self.counts(even, queries), {"유지하는": 1, "나누어": 1, "두고 남은": 1})

    def test_a_line_break_between_latin_letters_is_a_word_space_and_beside_hangul_may_be_none(self):
        """Between full lines of a paragraph: TeX never breaks a Latin word without a hyphen, so a break between two Latin
        letters or digits is a word space - 'first reading' crosses it, 'firstreading' and 'into' (in / to) do not. With
        Hangul on either side the break may be a space or nothing ('바뀌고', '바뀌 고', and 'tide조류' across tide /
        조류). A line-final hyphen may be typed or left out ('observation', 'ob-servation'); a line-final dash (en dash,
        folded to -) must be typed and stands with no space ('2009-2010', not '20092010'). A hit that crosses a break is
        one hit with a piece on each line. A space inside a line is not optional."""
        lines = [
            "the first",
            "reading of ob-",
            "servation in",
            "to 2009" + EN_DASH,
            "2010 물때가 바뀌",
            "고 달라진다 tide",
            "조류 기록",
        ]
        queries = [
            "first reading",
            "firstreading",
            "into",
            "in to",
            "observation",
            "ob-servation",
            "2009-2010",
            "20092010",
            "2009 2010",
            "바뀌고",
            "바뀌 고",
            "tide조류",
            "tide 조류",
            "the  first",
            "of ob",
        ]
        got = dict(zip(queries, self.found(lines, queries), strict=True))
        self.assertEqual(got["first reading"], [[[0, 4, 9], [1, 0, 7]]])
        self.assertEqual((got["firstreading"], got["into"]), ([], []))
        self.assertEqual(got["in to"], [[[2, 10, 12], [3, 0, 2]]])
        self.assertEqual(got["observation"], [[[1, 11, 14], [2, 0, 9]]])
        self.assertEqual(got["ob-servation"], got["observation"])
        self.assertEqual(got["2009-2010"], [[[3, 3, 8], [4, 0, 4]]])
        self.assertEqual((got["20092010"], got["2009 2010"]), ([], []))
        self.assertEqual(got["바뀌고"], [[[4, 9, 11], [5, 0, 1]]])
        self.assertEqual(got["바뀌 고"], got["바뀌고"])
        self.assertEqual(got["tide조류"], [[[5, 7, 11], [6, 0, 2]]])  # Latin on one side, Hangul on the other
        self.assertEqual(got["tide 조류"], got["tide조류"])
        self.assertEqual(got["the  first"], [[[0, 0, 9]]])  # a query is folded first: its runs of spaces are one
        self.assertEqual(got["of ob"], [[[1, 8, 13]]])

    def test_a_hyphen_u2010_or_a_soft_hyphen_ending_a_line_may_be_left_out(self):
        """A line that ends in U+2010 (a typeset hyphen) or in a soft hyphen was hyphenated, as one ending in '-': the
        word is found with the hyphen left out ('wellknown', 'email'); a line ending in an en dash is not hyphenated
        ('20092010' finds nothing)."""
        lines = ["a well" + chr(0x2010), "known pier and an e" + SHY, "mail from 2009" + EN_DASH, "2010 on"]
        self.assertEqual(
            self.counts(lines, ["wellknown", "email", "20092010", "2009-2010"]),
            {"wellknown": 1, "email": 1, "20092010": 0, "2009-2010": 1},
        )

    def test_only_consecutive_lines_of_a_wrapped_paragraph_are_joined(self):
        """Each pair below is a full line (it reaches the column's right edge at 500) and a line under it that would
        continue it, but for one thing - and so is not joined: the next line 2 font sizes lower (a looser pitch than one
        line), of another font size, starting further in than a list's margin (3 font sizes: a centred line, not a
        wrapped one), or above; the first line short (ends at 400, a paragraph's last line), starting mid-column (a
        right-aligned line), or cut in pieces (a table row, an \\hfill line). Joined: the control pair - 14pt lower, at
        the left edge - one with a paragraph indent of 1.25 font sizes, and a list item's second line at the margin its
        lines stand at (a hanging indent of 2.5 font sizes, \\leftmargini), which a reader reads on from the first."""
        cases = {
            "control": ([("alpha one", 72, 500, 700), ("beta", 72, 300, 686)], 1),
            "indent": ([("alpha one", 72, 500, 700), ("beta", 87, 300, 686)], 1),
            "two sizes lower": ([("alpha one", 72, 500, 700), ("beta", 72, 300, 676)], 0),
            "another size": ([("alpha one", 72, 500, 700), ("beta", 72, 300, 686, 10)], 0),
            "hanging indent": ([("alpha one", 72, 500, 700), ("beta", 102, 300, 686)], 1),
            "further in than a list's margin": ([("alpha one", 72, 500, 700), ("beta", 108, 300, 686)], 0),
            "above": ([("alpha one", 72, 500, 700), ("beta", 72, 300, 714)], 0),
            "short first": ([("alpha one", 72, 400, 700), ("beta", 72, 500, 686)], 0),
            "right-aligned": ([("alpha one", 300, 500, 700), ("beta", 72, 500, 686), ("gamma", 72, 500, 600)], 0),
            "cut in pieces": (
                [("alpha one", 300, 500, 700, 12, False), ("beta", 72, 500, 686), ("gamma", 72, 500, 600)],
                0,
            ),
        }
        for name, (lines, want) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.counts(lines, ["one beta"])["one beta"], want)

    def test_a_line_wholly_beside_the_next_is_never_of_one_paragraph_with_it(self):
        """PDF.js gives the cells of a table with wrapped columns as lines of their own, each as wide as its column: the
        last cell of a row reaches its column's edge and the first cell of the next row starts at its own, a line's pitch
        lower, but the one stands wholly to the right of the other. So may a line stand to the left of the next, as the
        labels of a figure do. A paragraph's short last line under a full one, an indent in or out, is none of these."""
        table = [
            ("quay", 72, 110, 686),
            ("four metres", 330, 400, 686),
            ("pier", 72, 110, 672),
            ("five metres", 330, 400, 672),
        ]
        self.assertEqual(self.counts(table, ["metres pier"]), {"metres pier": 0})
        steps = [("quay", 72, 110, 686), ("noon", 330, 400, 672)]
        self.assertEqual(self.counts(steps, ["quay noon"]), {"quay noon": 0})
        for left in (72, 72 + 2 * 12):
            lines = [("one full line of it", 72, 400, 700), ("ends", left, left + 20, 686)]
            with self.subTest(left=left):
                self.assertEqual(self.counts(lines, ["it ends"]), {"it ends": 1})

    def test_a_bullet_items_first_line_runs_on_into_its_second(self):
        """An itemize list stands in a block of its own, whose left edge is its bullets: an item's wrapped lines start a
        bullet and a \\labelsep further in, which is 1 font size at 10pt, 0.999 at 11pt and 0.975 at 12pt - as measured in
        what pdfLaTeX sets. A phrase runs from an item's first line into its second at every size, and still not from a
        full last line into a line that starts half a font size in."""
        for size, hang in ((9.963, 9.963), (10.909, 10.9), (11.955, 11.66)):
            pitch = 1.2 * size
            lines = [
                ("- the gauge is", 72, 500, 700, size),
                ("read twice a", 72 + hang, 500, 700 - pitch, size),
                ("day", 72 + hang, 120, 700 - 2 * pitch, size),
            ]
            with self.subTest(size=size):
                self.assertEqual(self.counts(lines, ["is read", "a day"]), {"is read": 1, "a day": 1})
        off = [("alpha one", 72, 500, 700), ("beta", 78, 300, 686)]
        self.assertEqual(self.counts(off, ["one beta"]), {"one beta": 0})

    def test_a_paragraph_set_wide_is_read_on_over_its_line_ends(self):
        """A review copy at double spacing, or a Hangul report at 160%, sets every line of a paragraph as far apart as
        other pages set a heading from its text. Two pairs of full lines at one pitch show that the column is set so, and
        then a phrase runs over each line's end: from an indented first line, into a short last one, and in a list item
        whose first line stands out to the left, further in on the page than the pairs that show the pitch."""
        for pitch in (18.6, 24, 34):
            lines = [
                ("first line runs", 87, 500, 700),
                ("on to the second", 72, 500, 700 - pitch),
                ("and the third one", 72, 500, 700 - 2 * pitch),
                ("where the fourth", 72, 500, 700 - 3 * pitch),
                ("ends", 72, 100, 700 - 4 * pitch),
                ("- an item whose", 100, 500, 400),
                ("text hangs", 112, 200, 400 - pitch),
            ]
            queries = ["runs on", "second and", "one where", "fourth ends", "whose text"]
            with self.subTest(pitch=pitch):
                self.assertEqual(self.counts(lines, queries), dict.fromkeys(queries, 1))

    def test_lines_far_apart_are_not_joined_unless_the_page_shows_their_pitch(self):
        """Each pair below stands 2 font sizes apart, on a page whose paragraph is set at that pitch, and is not joined
        for one thing: the first line ends short of the paragraph's right edge, as a heading and a list's items do, though
        it is the longest of its list; the next one starts further in than a list's margin, or runs on past the edge into
        the next column; or it stands at a pitch of its own. Nor does a page join them that shows the pitch only once, only
        in labels a few letters long, only between lines that do not start and end together or are not of one size, or at
        more than three font sizes."""
        shown = [("full line %d" % n, 72, 500, 700 - 24 * n) for n in range(3)]
        cases = {
            "control": (shown, ("alpha one", 72, 500, 400), ("beta", 72, 300, 376), 1),
            "a heading": (shown, ("alpha one", 72, 300, 400), ("beta", 72, 500, 376), 0),
            "the longest item of a list": (shown, ("alpha one", 72, 200, 400), ("beta", 72, 180, 376), 0),
            "a centred line": (shown, ("alpha one", 72, 500, 400), ("beta", 200, 370, 376), 0),
            "a line across the columns": (shown, ("alpha one", 72, 500, 400), ("beta", 72, 560, 376), 0),
            "a pitch of its own": (shown, ("alpha one", 72, 500, 400), ("beta", 72, 300, 375.5), 0),
            "shown once": (shown[1:], ("alpha one", 72, 500, 400), ("beta", 72, 300, 376), 0),
            "shown by labels": (
                [("label", 440, 500, 700 - 24 * n) for n in range(3)],
                ("alpha one", 72, 500, 400),
                ("beta", 72, 300, 376),
                0,
            ),
            "shown twice by lines that end apart": (
                [("a line", 72, 500 - 20 * (n % 2), 700 - 24 * n) for n in range(3)],
                ("alpha one", 72, 500, 400),
                ("beta", 72, 300, 376),
                0,
            ),
            "shown by lines that start apart": (
                [("a line", 72 + 20 * (n % 2), 500, 700 - 24 * n) for n in range(4)],
                ("alpha one", 72, 500, 400),
                ("beta", 72, 300, 376),
                0,
            ),
            "shown by lines of two sizes": (
                [("a line", 72, 500, 700 - 24 * n, 12 - 3 * (n % 2)) for n in range(4)],
                ("alpha one", 72, 500, 400),
                ("beta", 72, 300, 376),
                0,
            ),
            "too far apart": (
                [("full line", 72, 500, 700 - 37 * n) for n in range(3)],
                ("alpha one", 72, 500, 400),
                ("beta", 72, 300, 363),
                0,
            ),
        }
        for name, (page, first, second, want) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.counts([*page, first, second], ["one beta"]), {"one beta": want})

    def test_a_paragraph_set_flush_left_is_read_on_where_the_next_word_had_no_room(self):
        """Word, Typst and many Hangul documents set a paragraph flush left: its lines stop short of the column's edge, each
        where the next word did not fit. The phrase runs on there, at a line's usual pitch and at a wider one that three
        pairs of lines show. It does not where the word would have fitted (an address, a list of names), after a short line
        (a title), after a line that ends its sentence, before a list's mark or number, or where only two pairs show the wide
        pitch."""
        text = "the keepers read the gauges twice a day and wrote"
        body = [(text, 72, 500, 640), ("in the ledger what they had found there", 72, 420, 625)]
        cases = {
            "control": (body, (text, 72, 470, 610), ("harbour log for the tide", 72, 250, 595), 1),
            "a word that had room": (body, (text, 72, 440, 610), ("harbour log for the tide", 72, 250, 595), 0),
            "a short line": (body, (text, 72, 240, 610), ("harbour" * 6 + " log", 72, 500, 595), 0),
            "a sentence's end": (body, (text + ".", 72, 470, 610), ("harbour log for the tide", 72, 250, 595), 0),
            "a list's number": (body, (text, 72, 470, 610), ("2. harbour log for the tide", 72, 250, 595), 0),
            "a list's bullet": (body, (text, 72, 470, 610), ("\u2022 harbour log for the tide", 72, 250, 595), 0),
        }
        for name, (page, first, second, want) in cases.items():
            with self.subTest(case=name):
                queries = ["wrote harbour", "wrote. harbour", "wrote 2. harbour", "wrote \u2022 harbour"]
                self.assertEqual(sum(self.counts([*page, first, second], queries).values()), want)
        for lines, want in ((5, 1), (3, 0)):
            page = [(text, 72, 500 - 25 * (n % 2), 700 - 24 * n) for n in range(lines)]
            pair = [(text, 72, 470, 400), ("harbour log for the tide", 72, 250, 376)]
            with self.subTest(wide_pairs=lines - 1):
                self.assertEqual(self.counts(page + pair, ["wrote harbour"]), {"wrote harbour": want})

    def test_a_line_of_formulas_past_the_edge_moves_no_edge_of_text_set_flush_left(self):
        """TeX runs a line of formulas over the column's edge where it finds no place to break it. The words of the text
        set flush left around it still wrap at the edge its lines of words show, and where no such line shows one the
        text is not read on. Nor is it another line that ends at a wide-set line's very edge. A line of formulas itself is
        held to the edge of its like: where another one goes further and the next word had room, a new paragraph as easily
        begins."""
        text = "the keepers read the gauges twice a day and wrote"
        pair = [line_item(text, 72, 470, 615, 10), line_item("harbour log for the tide", 72, 250, 602.5, 10)]
        body = [line_item(text, 72, 500, 640, 10), line_item("in the ledger what they had", 72, 420, 627.5, 10)]
        over = stacked("the keepers read x", "2", "i", " twice and wrote", 72, 530, 560)
        formulas = [
            item
            for k, end in enumerate((470, 300, 490))
            for item in stacked("harbour log of x", "2", "i", " as they wrote", 72, end, 640 - 12.5 * k)
        ]
        whole = line_item(text, 72, 530, 560, 10)
        after = [line_item("harbour log for the tide", 72, 250, 627.5, 10)]
        for name, page, want in (
            ("control", body + pair, 1),
            ("a line of formulas", body + pair + over, 1),
            ("a line of words", [*body, *pair, whole], 0),
            ("nothing but formulas", formulas, 0),
            ("a line of formulas that stops short", body + formulas[:4] + after + over, 0),
            ("a line of formulas at the edge", body + formulas[:4] + after, 1),
        ):
            with self.subTest(name):
                self.assertEqual(len(self.read(page, ["wrote harbour"])[1][0]), want)
        cells = [
            line_item(
                "\u7b2c\u4e00\u7ae0\u6d77\u6d0b\u89b3\u6e2c\u6a5f\u5668\u8a2d\u7f6e\u5834\u6240\u4e00\u89a7\u8868",
                72,
                232,
                700,
                10,
            ),
            line_item("\u7b2c\u4e8c\u7ae0\u6e2f\u6e7e\u6c34\u4f4d", 72, 142, 684, 10),
            line_item("\u6cbf\u5cb8", 72, 92, 400, 10),
        ]
        for name, last, want in (("past the edge", over, 0), ("at the edge", [line_item(text, 72, 232, 560, 10)], 1)):
            with self.subTest(name):
                self.assertEqual(len(self.read(cells + last, ["\u89a7\u8868\u7b2c\u4e8c"])[1][0]), want)

    def test_a_letter_is_found_under_an_accent_printed_as_a_sign_of_its_own(self):
        """TeX's default fonts have no accented letters: the PDF holds the accent and the letter as two items, the letter
        over the accent, a dotless i, or a cedilla over the letter before it. The word is found as it is typed, inside a
        word and at its start, and as the PDF has it, which is how a pin's quote was kept. The bare letter is not the
        accented one, nor another accent."""

        def line(*strings):
            return [
                {
                    "str": string,
                    "transform": [12, 0, 0, 12, 72 + 20 * n, 700],
                    "width": 20,
                    "hasEOL": n == len(strings) - 1,
                }
                for n, string in enumerate(strings)
            ]

        for strings, found, missed in (
            (
                ("in M\u00a8", "unchen"),
                ["M\u00fcnchen", "Mu\u0308nchen", "in M\u00a8unchen"],
                ["Munchen", "M\u00fanchen"],
            ),
            (("Sammlung \u00a8", "uber"), ["Sammlung \u00fcber", "\u00dcber"], ["Sammlunguber"]),
            (("crucif\u00b4", "\u0131xi"), ["crucif\u00edxi"], ["crucifixi"]),
            (("franc", "\u00b8ais"), ["fran\u00e7ais"], ["francais"]),
            (("atrav", "\u02c6", "es `", "a"), ["atrav\u00eas \u00e0"], ["atraves"]),
            (("S\u02dc", "ao x^", "y"), ["S\u00e3o x\u0177"], ["Sao"]),
            (("H\u02c7", "acek \u02dd", "o"), ["H\u01cecek", "\u0151"], ["Hacek"]),
        ):
            for query, want in [(query, 1) for query in found] + [(query, 0) for query in missed]:
                with self.subTest(strings=strings, query=query):
                    self.assertEqual(len(self.read(line(*strings), [query])[1][0]), want)

    def test_a_word_set_with_space_between_its_letters_is_found_as_the_word(self):
        """A heading set wide comes from PDF.js as letters with a space between each. It is found as the word and as it
        stands: three letters or more on their own, or a whole line of Hangul letters; two letters inside a line are two
        words."""
        lines = [
            ("\ubcf4 \ub3c4 \uc790 \ub8cc \ubc30\ud3ec", 72, 300, 700),
            ("\ubaa9 \ucc28", 72, 100, 600),
            ("A B S T R A C T", 72, 300, 500),
            ("\uadf8 \uc218 \uac00\ub2a5", 72, 300, 400),
        ]
        want = {
            "\ubcf4\ub3c4\uc790\ub8cc": 1,
            "\ubcf4 \ub3c4 \uc790 \ub8cc": 1,
            "\ub3c4\uc790\ub8cc \ubc30\ud3ec": 1,
            "\ubaa9\ucc28": 1,
            "abstract": 1,
            "\uadf8\uc218": 0,
            "\uc790\ub8cc\ubc30\ud3ec": 0,
        }
        self.assertEqual(self.counts(lines, list(want)), want)

    def test_a_right_to_left_line_written_from_its_left_end_is_read_from_its_right(self):
        """LibreOffice writes the words of an Arabic or Hebrew line from the left end to the right: the last word first. A
        phrase is found in the order it is read, over a number of two items and a Latin name that keep their own order; so
        is one on a line LuaLaTeX wrote from its right end. The words are not found the other way round."""
        one, two, three = "\u05d0\u05d1\u05d2", "\u05d3\u05d4\u05d5", "\u05d6\u05d7\u05d8"

        def item(text, x, width, direction="ltr", eol=False):
            transform = [12, 0, 0, 12, x, 700]
            return {"str": text, "dir": direction, "transform": transform, "width": width, "hasEOL": eol}

        line = [item(three, 100, 30, "rtl"), item(" ", 130, 5), item("Limn ", 135, 25), item("2.1", 160, 15)]
        line += [item(" ", 175, 5), item(two, 180, 30, "rtl"), item(" ", 210, 5), item(one, 215, 30, "rtl")]
        for name, items in (("LibreOffice", line), ("LuaLaTeX", [*line[:4:-1], line[4], *line[2:4], *line[1::-1]])):
            items = [{**each, "hasEOL": n == len(items) - 1} for n, each in enumerate(items)]
            with self.subTest(name):
                queries = [one + " " + two, two + " Limn 2.1 " + three, two + " " + one]
                self.assertEqual([len(hits) for hits in self.read(items, queries)[1]], [1, 1, 0])

    def test_right_to_left_text_set_letter_by_letter_is_found_by_its_words(self):
        """LuaLaTeX sets each letter of Hebrew or Arabic by itself, and PDF.js tells no space between two words of it. A
        phrase is found as it is typed, from one line into the next - the first set in from the right edge, the last short
        of the left one - and a word's points need not be typed."""
        first, second = "\u05d0\u05d1\u05d2 \u05d3\u05d4\u05d5\u05d6", "\u05d7\u05d8\u05d9\u05da \u05db\u05dc"
        lines = [(480, first), (500, second), (500, first), (500, second)]

        def letters(number, right, text):
            """A line of full words from its right end to x 100, but for the last one, each letter an item."""
            out, x = [], right
            words = text.split()
            while x > (100 if number < 3 else 300):
                for word in words:
                    for letter in word:
                        x -= 5
                        out.append((letter, x))
                    x -= 2.5
            low = min(x for _, x in out)
            pull = (low - 100) / (len(out) - 1) if number < 3 else 0
            return [
                {
                    "str": letter + ("\u05b8" if letter == "\u05d3" else ""),
                    "dir": "rtl",
                    "transform": [10, 0, 0, 10, x - pull * at, 700 - 12 * number],
                    "width": 5 + min(pull, 0),
                    "hasEOL": at == len(out) - 1,
                }
                for at, (letter, x) in enumerate(out)
            ]

        items = [item for number, (right, text) in enumerate(lines) for item in letters(number, right, text)]
        queries = [first, first + " " + second, second + " " + first, first.replace(" ", "")]
        within, over, back, joined = (len(hits) for hits in self.read(items, queries)[1])
        self.assertGreater(within, 3)
        self.assertEqual((over, back, joined), (2, 1, 0))

    def test_a_line_read_from_the_right_runs_on_into_the_next_one(self):
        """A paragraph of two lines of Hebrew, and an item's second line under its text: each reaches the left edge or
        starts at the right one as an English line does at the other side. A line that starts further in, and one below a
        line that ends short, begins something else. The page's letters alone tell from which side it is read."""
        first, second = "\u05d0\u05d1\u05d2 \u05d3\u05d4\u05d5", "\u05d6\u05d7\u05d8 \u05d9\u05db\u05dc"
        query = "\u05d3\u05d4\u05d5 \u05d6\u05d7\u05d8"
        for case, (one, two), want in (
            ("two full lines", ((72, 500), (72, 500)), 1),
            ("a short last line", ((72, 500), (300, 500)), 1),
            ("a first line set in", ((72, 488), (72, 500)), 1),
            ("a line set in further", ((72, 500), (72, 440)), 0),
            ("below a short line", ((300, 500), (72, 500)), 0),
        ):
            with self.subTest(case=case):
                self.assertEqual(self.counts([(first, *one, 700), (second, *two, 686)], [query]), {query: want})
        # The spaces between the signs of a formula are no letters of a page that is read from the left.
        page = [(first, 72, 500, 700), (second, 300, 500, 686), ("x y z u v w p q r s", 72, 300, 500)]
        self.assertEqual(self.counts(page, [query]), {query: 1})

    def test_a_word_set_wide_is_found_where_a_kern_brings_two_of_its_letters_together(self):
        """A pair among single letters is part of the word; where pairs are many, or the letters few enough to be words
        of a sentence, they are words of their own."""
        lines = [
            ("wa l l s o f s t o n e", 72, 300, 700),
            ("it is a no go", 72, 300, 600),
            ("i am a b test in a b c", 72, 300, 500),
        ]
        want = {"walls of stone": 1, "walls": 1, "wall sof": 1, "itis": 0, "it is a no go": 1, "iama": 0, "inab": 0}
        self.assertEqual(self.counts(lines, list(want)), want)

    def test_the_text_after_a_lists_mark_runs_on_into_the_line_under_it(self):
        """A mark that stands clear of its item's text - [12], 3., (b), a bullet - makes the line two pieces, as a table's
        row is. The text still runs on into a line that starts right under it, and not into one that starts elsewhere, nor
        when what stands before it is a word: a row's first cell."""
        for mark, x, want in (
            ("[12]", 110, 1),
            ("3.", 110, 1),
            ("(b)", 110, 1),
            ("\u2022", 110, 1),
            ("3.", 72, 0),
            ("Gauge", 110, 0),
        ):
            items = [
                {"str": string, "transform": [12, 0, 0, 12, left, y], "width": right - left, "hasEOL": end}
                for string, left, right, y, end in (
                    (mark, 72, 90, 700, False),
                    ("Smith on the tide", 110, 500, 700, True),
                    ("tables of the coast", x, 300, 685, True),
                )
            ]
            with self.subTest(mark=mark, x=x):
                self.assertEqual(len(self.read(items, ["tide tables"])[1][0]), want)

    def test_a_line_reaching_into_a_column_leaves_that_columns_joins_alone(self):
        """A two-column page - the left column x 72-290, the right x 322-540, every line full and 15pt apart - with
        one more line on it: a page number between the columns, one wide enough to reach into the left column or into
        both, a full-width title, a full-width figure caption, a line of its own wider than the left column, or a
        full-width line one line pitch under the columns. None of them is a line of either column, so in every case a
        query still crosses the line break inside each column ('in to' on the left, 'cat alog' on the right), and still
        does not cross from the left column's last line into the right column's first ('harbour master': another
        column). The last case is the one the block alone cannot hold: that line is a neighbour of both columns' last
        lines, so all of them share one block whose edges span the page. The page's gutter gives each column's lines
        that column's measure back (ADR-0038)."""
        left = [("the boats wait and we stand in", 72, 290, 700), ("to the cold water and do not", 72, 290, 685)]
        left += [("ice the hull near the quay and", 72, 290, 670), ("watch the keeper of the harbour", 72, 290, 655)]
        right = [("master of the quay sees the", 322, 540, 700), ("keeper of the gauge write cat", 322, 540, 685)]
        right += [("alog of the boats at anchor", 322, 540, 670), ("and the tide in the ledger", 322, 540, 655)]
        cases = {
            "nothing else": (None, 1),
            "a page number between the columns": (("12", 300, 312, 60), 1),
            "a page number reaching into the left column": (("12", 288, 312, 60), 1),
            "a page number reaching into both": (("12", 288, 324, 60), 1),
            "a full-width title": (("Tidal observations", 72, 540, 740, 18), 1),
            "a full-width figure caption": (("Figure 1 the gauge and its housing", 72, 540, 120), 1),
            "a line wider than the left column": (("Table 1 the tide", 72, 300, 400), 1),
            "a full-width line one pitch under the columns": (("Figure 1 the gauge", 72, 540, 640), 1),
        }
        for name, (extra, want) in cases.items():
            with self.subTest(case=name):
                lines = left + right + ([extra] if extra else [])
                self.assertEqual(
                    self.counts(lines, ["in to", "cat alog", "harbour master"]),
                    {"in to": want, "cat alog": want, "harbour master": 0},
                )

    def test_a_full_width_line_under_the_columns_joins_no_column_but_runs_on_into_its_own_last_line(self):
        """The same page with the full-width line one pitch under both columns. Each column's last line reaches that
        column's right edge, and the full-width line starts at the page's left edge one pitch lower - but it starts in
        the other column or across both, so neither column runs into it, whichever column the page reads it after
        ('ledger figure', 'harbour figure'). A two-line caption across the page still runs on into its short last line,
        which stands in one column ('gauge housing'): a pair not both on one column's measure is held to its blocks'
        edges, as before the gutter was read."""
        left = [("the boats wait and we stand in", 72, 290, 700), ("to the cold water and do not", 72, 290, 685)]
        left += [("ice the hull near the quay and", 72, 290, 670), ("watch the keeper of the harbour", 72, 290, 655)]
        right = [("master of the quay sees the", 322, 540, 700), ("keeper of the gauge write cat", 322, 540, 685)]
        right += [("alog of the boats at anchor", 322, 540, 670), ("and the tide in the ledger", 322, 540, 655)]
        caption = [("Figure 1 the gauge", 72, 540, 640)]
        queries = ["in to", "cat alog", "ledger figure", "harbour figure", "gauge housing"]
        want = {"in to": 1, "cat alog": 1, "ledger figure": 0, "harbour figure": 0, "gauge housing": 0}
        self.assertEqual(self.counts(left + right + caption, queries), want)
        self.assertEqual(self.counts(left + caption + right, queries), want)
        two = caption + [("housing by the door", 72, 200, 625)]
        self.assertEqual(self.counts(left + right + two, queries), {**want, "gauge housing": 1})

    def gutter(self, boxes):
        """searchGutter on a page of these line boxes, each (x0, x1[, ang]) at its own height."""
        lines = [
            {"box": {"x0": b[0], "x1": b[1], "y": 700 - 15 * i, "size": 12, "ang": (*b, 0)[2]}}
            for i, b in enumerate(boxes)
        ]
        js = consts("SEARCH_GUTTER") + "\n" + fns("searchGutter") + "\nconsole.log(JSON.stringify(searchGutter(%s)));"
        return node_json(self, js % json.dumps(lines))

    def test_a_block_is_every_line_reached_from_neighbour_to_neighbour(self):
        """A page's blocks are what its definition says: two lines that run the same way, overlap sideways and stand
        within one and a half sizes of the larger are neighbours, and a block is all that neighbours reach, numbered in the
        order the lines come. Held against that definition, followed here line by line, on random crowded pages of mixed
        sizes, with lines set sideways and lines without geometry among them."""
        random = Random(664)

        def line():
            """A random line's box, or None for one without geometry."""
            x0 = random.randrange(60)
            sizes = {
                "y": random.randrange(60),
                "size": random.choice([4, 10, 24]),
                "ang": random.choice([0] * 9 + [90]),
            }
            return None if random.random() < 0.05 else {"x0": x0, "x1": x0 + random.randrange(1, 25), **sizes}

        def neighbours(one, other):
            """The definition of two neighbouring lines."""
            return (
                one["ang"] == other["ang"]
                and one["x0"] < other["x1"]
                and other["x0"] < one["x1"]
                and abs(one["y"] - other["y"]) <= 1.5 * max(one["size"], other["size"]) + 0.01
            )

        def blocks(boxes):
            """Each line's block, by walking from neighbour to neighbour."""
            block, count = [-1] * len(boxes), 0
            for first, box in enumerate(boxes):
                if box is None or block[first] >= 0:
                    continue
                block[first], waiting = count, [first]
                while waiting:
                    here = boxes[waiting.pop()]
                    for index, other in enumerate(boxes):
                        if other and block[index] < 0 and neighbours(here, other):
                            block[index] = count
                            waiting.append(index)
                count += 1
            return block

        pages = [[line() for _ in range(random.randrange(1, 40))] for _ in range(300)]
        js = fns("searchBlocks") + (
            "\nconsole.log(JSON.stringify(%s.map(p=>searchBlocks(p.map(box=>({box}))))));" % json.dumps(pages)
        )
        self.assertEqual(node_json(self, js), [blocks(page) for page in pages])

    def test_the_work_for_a_page_grows_with_its_letters_not_with_their_square(self):
        """A plot can put twenty thousand labels on a page. Four times the labels, as densely set, take about four times
        the work to put in blocks - counted in how often a label's height on the page is read, which no clock disturbs."""
        js = (
            fns("searchBlocks")
            + """
        const reads = count => {
          let read = 0;
          const label = i => {
            const height = Math.floor(i / 50) * 3;
            return {box: {x0: (i % 50) * 9, x1: (i % 50) * 9 + 4, size: 4, ang: 0, get y() { read++; return height; }}};
          };
          searchBlocks(Array.from({length: count}, (_, i) => label(i)));
          return read;
        };
        console.log(JSON.stringify([reads(1000), reads(4000)]));"""
        )
        small, large = node_json(self, js)
        self.assertLess(large, 6 * small)

    def test_the_work_for_a_row_grows_with_its_letters_not_with_their_square(self):
        """A text set along a slope, a letter at a time in two fonts in turn, is one row whose letters stand on as many
        baselines. Four times the letters take about four times the work - counted in how often two places on the page
        are set against each other, which no clock disturbs."""
        js = (
            consts(*LINE_CONSTANTS)
            + "\n"
            + fns(*LINE_FUNCTIONS)
            + """
        const abs = Math.abs;
        const work = count => {
          let compared = 0;
          Math.abs = value => (compared++, abs(value));
          searchLines(Array.from({length: count}, (_, i) => (
            {str: 'x', dir: 'ltr', transform: [0.05, 0, 0, 0.05, 10 + 0.03 * i, 10 + 0.003 * i], width: 0.03, hasEOL: false})));
          return compared;
        };
        console.log(JSON.stringify([work(1000), work(4000)]));"""
        )
        small, large = node_json(self, js)
        self.assertLess(large, 6 * small)

    def test_a_page_of_two_hundred_thousand_labels_is_laid_out(self):
        """The search reads every page, two scatter plots side by side too, one of 130000 labels and one of 65000, no two
        of them at the same place across the page: every label comes into the page's text."""
        js = (
            consts(
                "SEARCH_BREAK",
                "SEARCH_CJK",
                "SEARCH_LATIN",
                "SEARCH_UNSPACED",
                "SEARCH_EDGE_POINTS",
                "SEARCH_GUTTER",
                "SEARCH_PITCH",
                "SEARCH_MARK",
                "SEARCH_ACCENTS",
                "SEARCH_RAGGED",
            )
            + "\n"
            + fns(
                "searchBlocks",
                "searchGutter",
                "searchEdges",
                "searchWide",
                "searchRagged",
                "searchIsMended",
                "searchHeads",
                "searchJoin",
                "searchSpaced",
                "searchStretches",
                "searchFlow",
            )
            + """
        const label = i => {
          const x0 = (i % 3 === 2 ? 230 : 0) + (i % 199) + i * 1e-6;
          return {t: '7', end: '7', plain: true, margin: false, parts: [], box: {x0, x1: x0 + 3, y: i / 10, size: 1, ang: 0}};
        };
        console.log(searchFlow(Array.from({length: 195000}, (_, i) => label(i))).order.length);"""
        )
        self.assertEqual(node_json(self, js), 195000)

    def test_the_gutter_is_the_white_band_between_two_columns_of_one_page(self):
        """Full lines in two columns, the left x 72-290 and the right x 322-540: the gutter is the band between them,
        as wide as it is, and a full-width caption crossing it does not hide it. Each threshold on its own: a band
        crossed by 2 of 20 lines a column is still the gutter and by 3 is not (a tenth of the peak, 22 or 23); a gap
        of 8pt is one and of 7pt is not; a right column of 3 lines against 20 on the left holds less than a quarter of
        the line length; a band whose middle stands 140pt from the text's middle is further than a fifth of the text
        width (93.6pt) though each side holds about half the line length. Not a gutter either: a page of full
        single-column lines, a page of seven lines (too few to tell), a band against the text's edge (a column of line
        numbers beside one column of text), and a two-column page set sideways (only upright lines are read)."""
        two = [(72, 290)] * 4 + [(322, 540)] * 4
        many = [(72, 290)] * 20 + [(322, 540)] * 20
        self.assertEqual(self.gutter(two), [290, 322])
        self.assertEqual(self.gutter(two + [(72, 540)]), [290, 322])
        self.assertEqual(self.gutter(many + [(72, 540)] * 2), [290, 322])
        self.assertEqual(self.gutter(many + [(72, 540)] * 3), None)
        self.assertEqual(self.gutter([(72, 290)] * 4 + [(298, 540)] * 4), [290, 298])
        self.assertEqual(self.gutter([(72, 290)] * 4 + [(297, 540)] * 4), None)
        self.assertEqual(self.gutter([(72, 290)] * 20 + [(322, 540)] * 3), None)
        self.assertEqual(self.gutter([(72, 150)] * 20 + [(182, 540)] * 4), None)
        self.assertEqual(self.gutter([(72, 540)] * 8), None)
        self.assertEqual(self.gutter(two[:3] + two[4:]), None)
        self.assertEqual(self.gutter([(40, 50)] * 4 + [(72, 540)] * 4), None)
        self.assertEqual(self.gutter([(*b, 90) for b in two]), None)

    def test_short_entries_under_a_full_width_line_keep_the_columns_measure(self):
        """A two-column page whose left column holds prose, then - a clear space below - a list of short entries with a
        full-width line one pitch under the last. That line joins the entries' block to both columns, and on the
        gutter's side the entries take the column's measure (its full lines end at 290), not the longest entry's: so no
        entry reaches the right edge and none runs into the next ('conductivity expansion'), as with no full-width line
        at all, while both columns' prose still joins ('in to', 'cat alog'). A measure taken from the block's own lines
        on that side would end at the longest entry and join it to the one below (ADR-0017's rejected candidate D)."""
        lines = [("the boats wait and we stand in", 72, 290, 700), ("to the cold water and do not", 72, 290, 685)]
        lines += [("ice the hull near the quay and", 72, 290, 670), ("watch the keeper of the harbour", 72, 290, 655)]
        lines += [("single stage", 72, 130, 600), ("thermal conductivity", 72, 180, 585)]
        lines += [("expansion valve", 72, 150, 570), ("Downloaded from the archive", 72, 540, 555)]
        lines += [("master of the quay sees the", 322, 540, 700), ("keeper of the gauge write cat", 322, 540, 685)]
        lines += [("alog of the boats at anchor", 322, 540, 670), ("and the tide in the ledger", 322, 540, 655)]
        lines += [("so the trust keeps the record", 322, 540, 640), ("of the winter near the door", 322, 540, 625)]
        lines += [("where the boats come home to", 322, 540, 610), ("land the catch of the bay", 322, 540, 595)]
        lines += [("before the tide turns again", 322, 540, 580), ("and the quay is cleared", 322, 540, 565)]
        self.assertEqual(
            self.counts(lines, ["in to", "cat alog", "conductivity expansion", "stage thermal", "valve downloaded"]),
            {"in to": 1, "cat alog": 1, "conductivity expansion": 0, "stage thermal": 0, "valve downloaded": 0},
        )

    def test_a_line_cut_at_a_wide_gap_is_joined_to_nothing(self):
        """A centred table of three cells a row: each row is one line of the page that searchLines cut into its cells
        at the gaps between them, so none of the pieces is plain. 'Station' and 'North' are two cells of a row, not a
        phrase, and the row below is not the row above's wrapped line: both find nothing, while a cell's own words are
        still found. Being cut is the only thing that stands between them - each cell reaches the right edge of its own
        block (the cells under and over it) and the cell below stands one line pitch lower at that block's left edge,
        so with the cut forgotten 'gauge harbour' would read as a wrapped paragraph."""
        rows = [
            ("Station", 90, 174, 275),
            ("North", 200, 260, 275),
            ("Gauge", 290, 350, 275),
            ("Harbour", 84, 168, 260),
            ("Tide", 206, 254, 260),
            ("Bay", 302, 338, 260),
        ]
        cut = [(text, x0, x1, y, 12, False) for text, x0, x1, y in rows]
        self.assertEqual(
            self.counts(cut, ["station north", "gauge harbour", "bay"]),
            {"station north": 0, "gauge harbour": 0, "bay": 1},
        )

    def test_find_lists_every_occurrence_without_overlap_and_reads_a_query_literally(self):
        """Occurrences are listed in reading order and never overlap; an empty query finds nothing; characters that mean
        something in a pattern are plain characters in a query."""
        got = self.found(
            ["tide and tide. tide", "aaaa", "a.b a*b (c) [d] a+b $4 c:\\x ^y a|b"],
            ["tide", "aa", "", "a.b", "a*b", "(c)", "[d]", "a+b", "$4", "c:\\x", "^y", "a|b", ".", "x"],
        )
        self.assertEqual(got[0], [[[0, 0, 4]], [[0, 9, 13]], [[0, 15, 19]]])
        self.assertEqual(got[1], [[[1, 0, 2]], [[1, 2, 4]]])
        self.assertEqual(got[2], [])
        self.assertEqual([len(g) for g in got[3:12]], [1] * 9)
        self.assertEqual(len(got[12]), 2)  # the two full stops, not every character
        self.assertEqual(len(got[13]), 1)

    def test_step_wraps_both_ways(self):
        """Next after the last hit is the first and previous before the first is the last; with no current hit the
        first step forward is the first hit and backward the last; with no hits there is none."""
        js = fns("searchStep") + (
            "\nconsole.log(JSON.stringify([searchStep(0,3,1),searchStep(2,3,1),searchStep(0,3,-1),"
            "searchStep(-1,3,1),searchStep(-1,3,-1),searchStep(0,0,1)]));"
        )
        self.assertEqual(node_json(self, js), [1, 0, 2, 0, 2, -1])

    def test_width_is_full_then_the_room_down_to_the_minimum_then_none(self):
        """With room for it the field is its full width; with less it takes the room, in whole pixels, down to the
        minimum; under the minimum it is 0 - the magnifier alone."""
        js = fns("searchWidth") + (
            "\nconsole.log(JSON.stringify([400,240,239.6,200,199.9,0,-30].map(r=>searchWidth(r,240,200))));"
        )
        self.assertEqual(node_json(self, js), [240, 240, 239, 200, 0, 0, 0])

    def test_the_shortcut_is_the_key_that_types_f_or_the_f_key_of_a_layout_without_latin_letters(self):
        """Cmd+F on an Apple platform and Ctrl+F elsewhere, by the letter the key types: on Dvorak the key that types f
        (physical Y) is taken and the physical F key, which types u, is not; with a Korean layout's IME on the key
        types no Latin letter and the physical F key is taken. Shift, Alt or the other platform's modifier are not it."""
        keys = [
            {"key": "f", "code": "KeyF", "ctrlKey": True},
            {"key": "F", "code": "KeyF", "ctrlKey": True},
            {"key": "f", "code": "KeyY", "ctrlKey": True},
            {"key": "u", "code": "KeyF", "ctrlKey": True},
            {"key": "ㄹ", "code": "KeyF", "ctrlKey": True},
            {"key": "Process", "code": "KeyF", "ctrlKey": True},
            {"key": "ㄹ", "code": "KeyG", "ctrlKey": True},
            {"key": "f", "code": "KeyF", "ctrlKey": True, "shiftKey": True},
            {"key": "f", "code": "KeyF", "ctrlKey": True, "altKey": True},
            {"key": "f", "code": "KeyF", "metaKey": True},
            {"key": "f", "code": "KeyF"},
        ]
        js = fns("searchKey") + (
            "\nconst ks=%s; console.log(JSON.stringify([ks.map(k=>searchKey(k,false)),ks.map(k=>searchKey(k,true))]));"
            % json.dumps(keys)
        )
        other, apple = node_json(self, js)
        self.assertEqual(other, [True, True, True, False, True, True, False, False, False, False, False])
        self.assertEqual(apple, [False] * 9 + [True, False])

    def test_box_is_the_run_of_characters_on_the_page(self):
        """A 12pt item at (72, 700) on a 612x792 page, 100pt wide, measured at ten units a character: characters 2-5
        of ten lie 20-50pt along it, between the font's ascent above and its descent below the baseline; a quarter
        turn puts the same run along the page's height."""
        js = fns("searchBox") + (
            "\nconst m=s=>s.length*10,st={ascent:0.9,descent:-0.2,fontFamily:'serif'},vt=[1,0,0,-1,0,792];"
            "const up={str:'abcdefghij',width:100,transform:[12,0,0,12,72,700]};"
            "const turned={str:'abcdefghij',width:100,transform:[0,12,-12,0,72,700]};"
            "const r=b=>b.map(v=>Math.round(v*1e4)/1e4);"
            "console.log(JSON.stringify([r(searchBox(up,st,vt,612,792,2,5,m)),r(searchBox(turned,st,vt,612,792,2,5,m)),"
            "r(searchBox(up,{},vt,612,792,0,10,m)),r(searchBox(up,{ascent:NaN,descent:NaN},vt,612,792,0,10,m)),"
            "r(searchBox(up,{ascent:0,descent:0},vt,612,792,0,10,m)),"
            "r(searchBox({...up,transform:[12,0,4,12,72,700]},st,vt,612,792,2,5,m))]));"
        )
        got = node_json(self, js)
        self.assertEqual(
            got[0], [round(92 / 612, 4), round((92 - 10.8) / 792, 4), round(30 / 612, 4), round(13.2 / 792, 4)]
        )
        self.assertEqual(
            got[1], [round((72 - 10.8) / 612, 4), round((92 - 50) / 792, 4), round(13.2 / 612, 4), round(30 / 792, 4)]
        )
        self.assertEqual(got[2][0], round(72 / 612, 4))  # no font metrics: the whole item, with a default ascent
        self.assertEqual(got[2][2], round(100 / 612, 4))
        self.assertEqual(got[2], got[3])  # PDF.js may return non-finite metrics for embedded fonts.
        self.assertEqual(got[2], got[4])  # LibreOffice may write 0 for both: a font of no height gives no box to see.
        self.assertEqual(got[0], got[5])  # Slanted letters take the box they would have upright.


# ---------------------------------------------------------------- real two-column manuscripts, under node

# The vendored PDF.js, read in node the way the page reads it in a browser. node has no DOM, so the three classes
# the build touches while setting itself up are stood up as empty shells; text extraction never calls them.
CORPUS_JS = """
(async () => {
  const { readFileSync } = require("node:fs");
  const { pathToFileURL } = require("node:url");
  globalThis.DOMMatrix ??= class DOMMatrix { constructor(i) { const a = Array.isArray(i) ? i : [1,0,0,1,0,0];
    [this.a,this.b,this.c,this.d,this.e,this.f] = a; } };
  globalThis.Path2D ??= class Path2D {};
  globalThis.ImageData ??= class ImageData {};
  const pdfjs = await import(pathToFileURL(%(main)s).href);
  pdfjs.GlobalWorkerOptions.workerSrc = pathToFileURL(%(worker)s).href;
  const doc = await pdfjs.getDocument({ data: new Uint8Array(readFileSync(%(pdf)s)), isEvalSupported: false,
    useWasm: false, enableXfa: false, useSystemFonts: false, disableFontFace: true }).promise;
  const pages = [];
  for (let n = 1; n <= doc.numPages; n++) pages.push((await (await doc.getPage(n)).getTextContent()).items);
  await doc.cleanup();
%(fns)s
  // How many lines the widest hit for q lies on: 0 when the query is not found at all, 1 when it sits inside one
  // line, 2 or more when the search carried it over a line break.
  const look = q => {
    const re = searchPattern(searchFold(q).t);
    let most = 0;
    for (const items of pages) {
      for (const h of searchFind(searchFlow(searchLines(items)), re)) most = Math.max(most, h.length);
    }
    return most;
  };
  // Is each page set in two columns? Count, on that page alone, the lines whose box lies wholly in each half of
  // that page's own text area. One count over the pages pooled together would let one page's left column and
  // another page's right column stand in for a two-column page, and a page holding nothing but a float would
  // pull the middle across. What this cannot do is tell a wide table from two columns - it leaves the rule's own
  // gutter (searchGutter) alone, so that the check does not lean on what it checks - so it catches a page that
  // stopped being set in two columns, no more.
  const halves = pages.map(items => {
    const boxes = searchLines(items).map(L => L.box).filter(Boolean);
    if (!boxes.length) return [0, 0];
    const mid = (Math.min(...boxes.map(b => b.x0)) + Math.max(...boxes.map(b => b.x1))) / 2;
    return [boxes.filter(b => b.x1 <= mid).length, boxes.filter(b => b.x0 >= mid).length];
  });
  console.log(JSON.stringify({
    halves,
    spans: %(spans)s.map(look),
    absent: %(absent)s.map(look),
    present: %(present)s.map(look),
  }));
})().catch(e => { console.error(e); process.exit(1); });
"""


def corpus_answers(test, case):
    """Build one corpus case with latexmk and return what the search answers for its queries, read under node."""
    if not shutil.which("node"):
        test.skipTest("node not available")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "m.tex").write_text(case["tex"], encoding="utf-8")
        built = subprocess.run(
            ["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", "m.tex"],
            cwd=d,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        pdf = Path(d) / "m.pdf"
        if built.returncode or not pdf.is_file():
            test.fail("latexmk did not build %r:\n%s" % (case["name"], built.stdout[-2000:]))
        vendor = Path(__file__).resolve().parents[2] / "vendor" / "pdfjs"
        js = CORPUS_JS % {
            "main": json.dumps(str(vendor / "pdf.min.mjs")),
            "worker": json.dumps(str(vendor / "pdf.worker.min.mjs")),
            "pdf": json.dumps(str(pdf)),
            "fns": consts(
                "SEARCH_BREAK",
                "SEARCH_CJK",
                "SEARCH_LATIN",
                "SEARCH_EDGE_POINTS",
                "SEARCH_GUTTER",
                "SEARCH_PITCH",
                "SEARCH_ACCENTS",
                "SEARCH_RAGGED",
                *LINE_CONSTANTS,
            )
            + "\n"
            + fns(
                *LINE_FUNCTIONS,
                "searchBlocks",
                "searchGutter",
                "searchEdges",
                "searchWide",
                "searchRagged",
                "searchIsMended",
                "searchHeads",
                "searchJoin",
                "searchSpaced",
                "searchFlow",
                "searchCharacter",
                "searchPattern",
                "searchFind",
            ),
            "spans": json.dumps(list(case["spans"])),
            "absent": json.dumps(list(case["absent"])),
            "present": json.dumps(list(case["present"])),
        }
        return json.loads(run_node(js))


class SearchRealManuscripts(unittest.TestCase):
    """The search on real two-column pages: LaTeX this repository owns, built by latexmk, read by the vendored
    PDF.js and searched by the served functions, against answers taken from the source rather than from the rules.

    The other fixtures place every glyph by hand (search_pdf), which is what lets them state a count a person can
    check. The cost is that a hand-built page holds only the shapes someone thought to place: ADR-0017 measured an
    edge rule that such a page rated perfect and that 1,149 real papers rated 2.5 false joins to every one it
    recovered. These cases carry the geometry TeX actually produces, so a rule that trades a missed join for a
    false one fails here. The corpus and its expectations are search_corpus.CASES.

    One case is set by a publisher's own class instead of `article`, for the column width, the page-wide front
    matter and the line breaks a journal actually gets; it names the class file it needs, which the CI `tex` job
    installs and a bare TeX installation may not.
    """

    @needs_tex("latexmk", "kpsewhich")
    def test_the_corpus_finds_the_sentences_its_source_wrote_and_joins_nothing_it_did_not(self):
        """Every `spans` query is found across a line break, every `absent` query is found nowhere, every element
        those queries are about is still in the document, and its first page is set in two columns.

        The last two are what keeps the first two honest. A document whose float or list quietly stopped being
        set would satisfy every `absent` query by holding none of the text, and a page that stopped being set in
        two columns would test the search on a geometry nobody meant to test."""
        for case in search_corpus.CASES:
            with self.subTest(case["name"]):
                if case.get("cls"):
                    needs_tex_files(self, case["cls"])
                got = corpus_answers(self, case)
                left, right = got["halves"][0]
                self.assertGreaterEqual(
                    min(left, right),
                    case["rows"],
                    "page 1 is not set in two columns: %d lines left, %d right" % (left, right),
                )
                for q, lines in zip(case["present"], got["present"], strict=True):
                    self.assertGreaterEqual(
                        lines, 1, "the document no longer holds %r, so queries about it are vacuous" % q
                    )
                for q, lines in zip(case["spans"], got["spans"], strict=True):
                    self.assertGreaterEqual(lines, 2, "not found across a line break: %r (on %d line)" % (q, lines))
                for q, lines in zip(case["absent"], got["absent"], strict=True):
                    self.assertEqual(lines, 0, "joined text no sentence of the source holds: %r" % q)


# ---------------------------------------------------------------- the real viewer


def device(w, h, touch=True, dpr=2):
    """A w x h CSS px viewport at device scale factor dpr: a touch screen (coarse pointer) unless touch is False."""
    d = {"viewport": {"width": w, "height": h}, "device_scale_factor": dpr}
    if touch:
        d.update({"is_mobile": True, "has_touch": True})
    return d


DESKTOP = VIEWPORTS["desktop 1440x900"]
# The viewports with a nav bar, and the phones (no nav bar): the fixed list of helpers_browser.VIEWPORTS.
BARS = {k: v for k, v in VIEWPORTS.items() if not k.startswith(("phone", "fold outer"))}
PHONES = {k: v for k, v in VIEWPORTS.items() if k.startswith(("phone", "fold outer"))}
# The crowded bars: where five document links leave the field no room and it folds to its magnifier.
CROWDED = {
    "tablet 768x1024": VIEWPORTS["tablet 768x1024"],
    "fold inner 673x841": VIEWPORTS["fold inner 673x841"],
    "tablet 760x800": device(760, 800, touch=True),
    "tablet 760x800 at scale 1": device(760, 800, touch=True, dpr=1),
}

# Until the PDF is open and no page is being drawn: the search reads the open document's text.
PDF_READY = "typeof VECTOR_PDF!=='undefined'&&!!VECTOR_PDF.doc&&!VECTOR_PDF.pumping&&!VECTOR_PDF.cur"
# The count once every page has been read: 'n/m' and nothing after it.
COUNTED = "/^\\d+\\/\\d+$/.test(document.querySelector('#search-count').textContent)"
# The count while pages are still to be read: 'n/m…'.
COUNTING = "/^\\d+\\/\\d+…$/.test(document.querySelector('#search-count').textContent)"
# A fallback for the interface font in place of the bundled Pretendard: the given generic family alone.
FONT = (
    "document.addEventListener('DOMContentLoaded',()=>{const s=new CSSStyleSheet();"
    "s.replaceSync(':root:root{--font-sans:%s}');document.adoptedStyleSheets=[...document.adoptedStyleSheets,s];});"
)

# The nav bar as drawn: its box and the band its controls are centred in (from the stripe's bottom to the bar's bottom),
# the visible children in order, each named control's box, and how far the bar's content spills past it.
BAR = """() => {const q = s => document.querySelector(s), vis = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const R = e => {const r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height, m: (r.top + r.bottom) / 2};};
  const nav = q('#doc-nav'), cs = getComputedStyle(nav), out = {nav: R(nav), kids: [...nav.children].filter(vis).map(e => e.id)};
  out.band = {t: q('#brand-stripe').getBoundingClientRect().bottom, b: out.nav.b};
  out.padL = parseFloat(cs.paddingLeft); out.padR = parseFloat(cs.paddingRight); out.gap = parseFloat(cs.columnGap);
  out.spill = nav.scrollWidth - nav.clientWidth;
  for (const [k, s] of [['box', '#search-box'], ['search', '#doc-search'], ['open', '#search-open'], ['icon', '#search-field .ic'],
      ['q', '#search-q'], ['hint', '#search-hint'], ['count', '#search-count'], ['prev', '#search-prev'], ['next', '#search-next'],
      ['close', '#search-close'], ['toc', '#nav-toc-toggle'], ['tocIcon', '#nav-toc-toggle .ic'], ['links', '#doc-links'],
      ['view', '#view-switch'], ['viewLbl', '#view-manuscript .lbl'], ['otherLbl', '#view-revisions .lbl'],
      ['nav-page', '#nav-page'], ['bar1', '#bar1'], ['side', '#nav-side'], ['settings', '#btn-settings']])
    out[k] = vis(q(s)) ? R(q(s)) : null;
  const strip=q('#section-strip');
  if(strip.contains(q('#doc-search'))) out.strip=R(strip);
  out.mode = q('#doc-search').dataset.mode; out.linksCut = q('#doc-links').scrollWidth - q('#doc-links').clientWidth;
  return out;}"""


def hint_inner_inset(page):
    """Measure the hint's CSS-pixel gap to the used inner border without changing layout or paint.

    A zero-size final grid child reveals the content edge; measured right padding locates the inner border.
    Device-pixel border snapping makes a declared border width an inaccurate substitute. Remove the probe even
    on failure, and require every existing child rectangle and the box's screenshot bytes to remain identical.
    """
    assert page.locator("#search-inset-probe").count() == 0, "An earlier inset probe was not removed"
    assert fonts_ready(page) == "loaded"
    settle(page)
    clip = page.locator("#search-box").bounding_box()

    def capture():
        # Repaint the whole field for each sample. Reusing the initial frame for just the first one
        # can round the left border's antialiasing differently from the grid's incremental repaint.
        page.locator("#search-box").evaluate(
            """async box => {
              const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
              const visibility = box.style.visibility;
              try {
                box.style.visibility = 'hidden';
                await frame(); await frame();
              } finally {
                box.style.visibility = visibility;
              }
              await frame(); await frame();
            }"""
        )
        return page.screenshot(clip=clip, animations="disabled")

    before = capture()
    try:
        geometry = page.evaluate(
            """() => {
              const box = document.querySelector('#search-box'), hint = document.querySelector('#search-hint');
              const rect = e => e.getBoundingClientRect().toJSON(), children = [...box.children], before = children.map(rect);
              const marker = document.createElement('i'); marker.id = 'search-inset-probe';
              marker.style.cssText = 'all:initial;display:block;box-sizing:border-box;width:0;height:0;min-width:0;margin:0;padding:0;border:0;pointer-events:none';
              box.append(marker);
              return {before, during:children.map(rect),
                inset:marker.getBoundingClientRect().right + parseFloat(getComputedStyle(box).paddingRight)
                  - hint.getBoundingClientRect().right};
            }"""
        )
        assert geometry["before"] == geometry["during"], "The inset probe moved an existing child"
        assert before == capture(), "The inset probe changed the painted box"
    finally:
        page.evaluate("document.querySelector('#search-inset-probe')?.remove()")
    restored = page.evaluate(
        "[...document.querySelector('#search-box').children].map(e=>e.getBoundingClientRect().toJSON())"
    )
    assert geometry["before"] == restored, "Removing the inset probe changed an existing child"
    assert before == capture(), "Removing the inset probe changed the painted box"
    return geometry["inset"]


# The vertical centre of the ink in each box of a screenshot (base64 PNG at device scale factor dpr; boxes [l, t, r, b] in
# the shot's CSS px): the device rows holding a pixel that differs from the box's commonest luminance, the first and
# last counted by how strongly they differ. null for a box with no ink.
INK_MID = """async ([b64, dpr, boxes]) => {const img = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), ch => ch.charCodeAt(0))], {type: 'image/png'}));
  const c = document.createElement('canvas'); c.width = img.width; c.height = img.height; const x = c.getContext('2d'); x.drawImage(img, 0, 0);
  return boxes.map(([l, t, r, b]) => {const X0 = Math.floor(l * dpr), X1 = Math.ceil(r * dpr), Y0 = Math.floor(t * dpr), Y1 = Math.ceil(b * dpr), W = X1 - X0, H = Y1 - Y0;
    if (W < 1 || H < 1) return null; const D = x.getImageData(X0, Y0, W, H).data, lum = i => 0.2126 * D[i] + 0.7152 * D[i + 1] + 0.0722 * D[i + 2];
    const seen = new Map(); for (let i = 0; i < D.length; i += 4) {const v = Math.round(lum(i)); seen.set(v, (seen.get(v) || 0) + 1);}
    let bg = 0, best = -1; for (const [v, n] of seen) if (n > best) {best = n; bg = v;}
    const rows = []; let mx = 0; for (let y = 0; y < H; y++) {let m = 0; for (let xx = 0; xx < W; xx++) m = Math.max(m, Math.abs(lum((y * W + xx) * 4) - bg)); rows.push(m); mx = Math.max(mx, m);}
    if (mx < 12) return null; let f = -1, la = -1; rows.forEach((v, i) => {if (v / mx > 0.15) {if (f < 0) f = i; la = i;}});
    return ((Y0 + f + 1 - Math.min(1, rows[f] / mx)) + (Y0 + la + Math.min(1, rows[la] / mx))) / 2 / dpr;});}"""

# Makes PDF.js hand out each page's text only when the test lets it (window.__text.open(n) or .all()), and counts the
# requests: __text.asked lists the pages whose text was asked for, in order; __text.fail(n) makes page n's next request
# reject. Installed on the open document, so it lasts for that build; each page is gated once, however often it is got.
TEXT_GATE = """() => {const doc = VECTOR_PDF.doc, get = doc.getPage.bind(doc), T = window.__text = {asked: [], held: new Map(), free: false, bad: new Set()};
  T.open = n => {const go = T.held.get(n); if (go) {T.held.delete(n); go();}}; T.all = () => {T.free = true; [...T.held.keys()].forEach(T.open);};
  T.fail = n => T.bad.add(n);
  doc.getPage = async n => {const p = await get(n); if (p.__gated) return p; p.__gated = true; const text = p.getTextContent.bind(p);
    p.getTextContent = (...a) => {T.asked.push(n); if (T.bad.delete(n)) return Promise.reject(new Error('no text'));
      return T.free ? text(...a) : new Promise(go => T.held.set(n, go)).then(() => text(...a));};
    return p;};}"""


def gate_text(page):
    """Hold the text PDF.js is asked for from now on (TEXT_GATE). The reading of the pages for their references
    (§PDF 참조 미리보기) is let finish first, so that every request held or counted is the test's own."""
    page.wait_for_function("!!INDEXES.get(VECTOR_PDF.doc)?.links", timeout=20000)
    page.evaluate(TEXT_GATE)


def build_dir(doc):
    """The page directory of the build on screen for doc."""
    return Path(doc.dir) / (Path(doc.dir) / "pages.cur").read_text().strip()


def put_build(doc, name, pdf, pages):
    """Put build `name` of doc on screen: `pages` blank page images and pdf as its PDF copy."""
    d = Path(doc.dir) / name
    d.mkdir(parents=True, exist_ok=True)
    for i in range(1, pages + 1):
        (d / ("page-%d.png" % i)).write_bytes(blank_png(1275, 1650))
    (d / doc.pdf_name).write_bytes(pdf)
    (Path(doc.dir) / "pages.cur").write_text(name)
    (Path(doc.dir) / "built_at.txt").write_text("2026-09-25 10:00:00")
    (Path(doc.dir) / "head.txt").write_text("abc1234")
    return d


def bitmap_font_pdf(lines):
    """A page of lines - (x, y, text) in points from its bottom left - and two blank ones, in a font as pdfTeX makes one of a bitmap, for a
    TeX without the outlines of its T1 fonts: every letter is a drawing named after its place in the font (/a28), and
    nothing says which letter it is. text is given in those places, one byte each; every letter is 6 pt wide."""
    codes = sorted({code for _, _, text in lines for code in text})
    first, last = codes[0], codes[-1]
    drawings = {code: 7 + i for i, code in enumerate(codes)}

    def stream(data):
        """A stream object's body for `data`."""
        return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)

    show = b"\n".join(b"BT /F1 12 Tf %d %d Td <%s> Tj ET" % (x, y, text.hex().encode()) for x, y, text in lines)
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R %d 0 R %d 0 R] /Count 3 >>" % (7 + len(codes), 8 + len(codes)),
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents 4 0 R" % LETTER
        + b" /Resources << /Font << /F1 5 0 R >> >> >>",
        stream(show),
        b"<< /Type /Font /Subtype /Type3 /Name /F1 /FontMatrix [0.01 0 0 0.01 0 0] /FontBBox [0 0 50 70]"
        b" /Resources << >> /FirstChar %d /LastChar %d /Widths [%s] /Encoding 6 0 R /CharProcs << %s >> >>"
        % (
            first,
            last,
            b" ".join(b"50" if code in drawings else b"0" for code in range(first, last + 1)),
            b" ".join(b"/a%d %d 0 R" % (code, at) for code, at in drawings.items()),
        ),
        b"<< /Type /Encoding /Differences [%s] >>" % b" ".join(b"%d /a%d" % (code, code) for code in codes),
        *(stream(b"50 0 d0 5 0 40 60 re f") for _ in codes),
        *[b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << >> >>" % LETTER] * 2,
    ]
    out, places = b"%PDF-1.5\n", []
    for number, body in enumerate(objs, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objs) + 1,
        table,
        len(objs) + 1,
        len(out),
    )


class SearchBase(BrowserBase):
    """BrowserBase with the three-page fixture PDF as the build on screen, and the helpers that drive the search as a
    person does and read what a person sees or a screen reader reads."""

    def setUp(self):
        """The manuscript's build gets a third page image and search_pdf() as its PDF copy."""
        super().setUp()
        self.doc = ps.APP.docs[0]
        self.pages_dir = put_build(self.doc, build_dir(self.doc).name, search_pdf(), 3)

    def view(self, dev=DESKTOP, lang="ko", dark=False, init=None, hash_=""):
        """The viewer on dev, booted, its PDF open and its pages drawn, settled; first-visit hints are pre-seen. hash_ is
        the address's fragment (#doc=fig opens that document)."""
        prefs = {"coach": {"touch": 1, "mouse": 1, "sel": 1, "side": 1}, "theme": "dark" if dark else "light"}
        context = self.browser.new_context(**dev)
        self.addCleanup(context.close)
        context.add_init_script(
            "try{if(!sessionStorage.getItem('__t')){sessionStorage.setItem('__t','1');"
            "localStorage.setItem('pinPrefs',%s);}}catch(e){}" % json.dumps(json.dumps(prefs))
        )
        if init:
            context.add_init_script(init)
        watch_idle(context)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", self.route)
        page.goto("http://viewer.test/?lang=%s%s" % (lang, hash_))
        page.wait_for_function(booted(0), timeout=20000)
        page.wait_for_function(PDF_READY, timeout=20000)
        settle(page)
        page.wait_for_function(
            PDF_READY, timeout=20000
        )  # a redraw the settling queued (fonts, a re-fit) has finished too
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page

    @staticmethod
    def touch(page):
        """Whether the page's screen is a touch screen."""
        return page.evaluate("matchMedia('(pointer:coarse)').matches")

    def press(self, page, selector):
        """Tap (touch) or click (mouse) the element."""
        (page.tap if self.touch(page) else page.click)(selector)

    def disclose(self, page):
        """Bring the field up as a person does and leave the focus in it: on a phone through the navigation sheet's
        row, in a bar by the magnifier when the field is folded, else by pressing the field."""
        if page.evaluate("document.body.classList.contains('band-phone')"):
            page.tap("#btn-pos")
            page.wait_for_selector("#nav-sheet[open]")
            settle(page)
            page.tap("#ns-search")
            page.wait_for_function("!document.querySelector('#nav-sheet').open")
        elif page.is_visible("#search-open"):
            self.press(page, "#search-open")
        else:
            self.press(page, "#search-field")
        page.wait_for_function("document.activeElement===document.querySelector('#search-q')")
        settle(page)

    def search(self, page, text, final=COUNTED):
        """Type text into the field (bringing it up first when it is not showing) and wait until every page has been read
        and the count is final."""
        if not page.is_visible("#search-q"):
            self.disclose(page)
        page.fill("#search-q", text)
        page.wait_for_function(final, timeout=8000)
        settle(page)

    @staticmethod
    def count(page):
        """The count as shown."""
        return page.text_content("#search-count")

    @staticmethod
    def said(page):
        """What the search's live region holds - what a screen reader reads out."""
        return page.text_content("#search-sr")

    @staticmethod
    def hits(page):
        """The hit boxes drawn on the pages near the view: [{page, cur, box: [x, y, w, h] as page fractions}]."""
        return page.evaluate(
            """() => [...document.querySelectorAll('.pg .search-hit')].map(h => {const g = h.parentElement, p = g.getBoundingClientRect(), r = h.getBoundingClientRect();
              return {page: +g.dataset.page, cur: h.classList.contains('cur'),
                box: [(r.left - p.left - g.clientLeft) / g.clientWidth, (r.top - p.top - g.clientTop) / g.clientHeight, r.width / g.clientWidth, r.height / g.clientHeight]};})"""
        )

    @staticmethod
    def current(page):
        """The current hit as drawn: its page and, for each of its boxes, where it is in the viewport and whether its
        centre and two corners show (nothing else is drawn over them); None with no current hit drawn."""
        return page.evaluate(
            """() => {const hs = [...document.querySelectorAll('.search-hit.cur')]; if (!hs.length) return null; const L = document.querySelector('#left');
              const shows = (x, y) => {if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return false; const e = document.elementFromPoint(x, y); return !!e && (e === L || L.contains(e));};
              return {page: +hs[0].parentElement.dataset.page, boxes: hs.map(h => {const r = h.getBoundingClientRect();
                return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
                  shows: shows((r.left + r.right) / 2, (r.top + r.bottom) / 2) && shows(r.left + 1, r.top + 1) && shows(r.right - 1, r.bottom - 1)};})};}"""
        )

    def walk(self, page):
        """Step through every hit with Enter, from the current one round to it again: the page each is announced on, in
        order, starting with the current hit's."""
        total = int(self.count(page).split("/")[1])
        pages = []
        for _ in range(total):
            pages.append(int(self.said(page).rsplit(" · ", 1)[1].rstrip("쪽")))
            page.keyboard.press("Enter")
        return pages


class SidePdfSearch(SearchBase):
    """The read-only pane searches its PDF independently of the manuscript pane."""

    def setUp(self):
        """Serve two real PDFs with distinct page counts and a Markdown document to switch to."""
        super().setUp()
        src = self.main.parent
        (src / "review.pdf").write_bytes(search_pdf(PAGES[:2]))
        (src / "note.md").write_text("# Review note\n\nFollow-up discussion.\n", encoding="utf-8")
        docs = helpers_figure.startup_documents.make_docs(
            ["ms=Manuscript:main.tex", "rv=Review:review.pdf", "nt=Note:note.md"], src, ps.APP.C.paths
        )
        assert isinstance(docs, list), docs
        self.pdf_requests = {}
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        put_build(docs[0], self.pages_dir.name, search_pdf(), len(PAGES))
        helpers_figure.viewer_build(docs[1], helpers_figure.BUILD1)

    def route(self, route):
        """Record which documents' PDF files are requested, and serve the real response."""
        url = urlsplit(route.request.url)
        if url.path == "/pdf":
            query = parse_qs(url.query)
            for doc in query.get("doc", []):
                self.pdf_requests.setdefault(doc, []).extend(query.get("build", []))
        return super().route(route)

    def view_side(self, side="rv", dev=DESKTOP):
        """Open the viewer with side visible and ready to read."""
        page = self.view(dev=dev, hash_=f"#doc=ms&side={side}")
        page.wait_for_selector("#split-body .sp-pg img", timeout=5000)
        settle(page)
        return page

    def disclose_side(self, page):
        """Activate the side search button and return the visible field."""
        self.assertTrue(page.is_visible("#split-search-open"))
        self.press(page, "#split-search-open")
        field = page.locator("#split-search-q")
        field.wait_for(state="visible", timeout=3000)
        return field

    def side_count(self, page, expected):
        """Wait for the visible side count to give the selected hit and total."""
        until(page, lambda: page.text_content("#split-search-count") == expected)

    def side_last_hit(self, page):
        """Search the three-page manuscript PDF in the side pane and wrap to its last hit."""
        field = self.disclose_side(page)
        field.fill("tide")
        self.side_count(page, "1/7")
        field.press("Shift+Enter")
        self.side_count(page, "7/7")
        settle(page)
        return field

    def assert_side_hit_uncovered(self, page):
        """The current highlight lies inside its scroller and receives no cover at its center."""
        hit = page.locator("#split-body .search-hit.cur")
        self.assertEqual(hit.count(), 1)
        self.assertTrue(
            hit.evaluate("""e => {
              const mark = e.getBoundingClientRect(), body = e.closest('#split-body').getBoundingClientRect();
              const x = (mark.left + mark.right) / 2, y = (mark.top + mark.bottom) / 2;
              return mark.top >= body.top && mark.bottom <= body.bottom
                && !!document.elementFromPoint(x, y)?.closest('#split-body');
            }"""),
            "the current side hit is clipped or covered",
        )

    def tap_button_center(self, page, selector):
        """Send a real touch to the button's center and report the button at that point."""
        button = page.locator(selector).bounding_box()
        center = [button["x"] + button["width"] / 2, button["y"] + button["height"] / 2]
        target = page.evaluate("([x, y]) => document.elementFromPoint(x, y)?.closest('button')?.id", center)
        page.touchscreen.tap(*center)
        settle(page)
        return target

    @staticmethod
    def side_field_uncovered(field):
        """Whether the visible side query field receives a touch at its center."""
        return field.is_visible() and field.evaluate("""e => {
          const r = e.getBoundingClientRect();
          return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === e;
        }""")

    def test_only_a_nonempty_query_loads_the_side_pdf(self):
        """The side shows its page images before downloading a PDF, even with the search field open."""
        page = self.view_side()
        self.assertIn("ms", self.pdf_requests)
        self.assertNotIn("rv", self.pdf_requests)
        field = self.disclose_side(page)
        self.assertEqual(field.input_value(), "")
        settle(page)
        self.assertNotIn("rv", self.pdf_requests)
        field.fill("    ")
        settle(page)
        self.assertNotIn("rv", self.pdf_requests)
        field.fill("tide")
        self.side_count(page, "1/4")
        self.assertEqual(self.pdf_requests.get("rv"), [helpers_figure.BUILD1])

    def test_two_views_of_the_same_pdf_keep_their_searches_and_positions_separate(self):
        """Navigation, a different query, and Escape on the side leave the main search and reading spot intact."""
        page = self.view_side(side="ms")
        self.search(page, "tide")
        page.locator("#search-q").press("Shift+Enter")
        settle(page)
        self.assertEqual(self.count(page), "7/7")
        self.assertEqual(page.locator("#p3 .search-hit.cur").count(), 1)
        side = page.locator("#split-body")
        side.focus()
        search_shortcut(page)
        field = page.locator("#split-search-q")
        self.assertTrue(field.is_visible())
        self.assertTrue(field.evaluate("e => e === document.activeElement"))
        main_top = page.locator("#left").evaluate("e => e.scrollTop")
        field.fill("tide")
        self.side_count(page, "1/7")
        current = side.locator(".search-hit.cur")
        self.assertEqual(current.evaluate("e => e.closest('.sp-pg').dataset.page"), "1")
        field.press("Shift+Enter")
        self.side_count(page, "7/7")
        settle(page)
        self.assertEqual(current.evaluate("e => e.closest('.sp-pg').dataset.page"), "3")
        self.assertGreater(side.evaluate("e => e.scrollTop"), 0)
        page.click("#split-search-next")
        self.side_count(page, "1/7")
        page.click("#split-search-prev")
        self.side_count(page, "7/7")
        field.press("Enter")
        self.side_count(page, "1/7")
        settle(page)
        field.fill("조류")
        self.side_count(page, "1/3")
        field.press("Escape")
        settle(page)
        self.assertTrue(field.is_hidden())
        self.assertEqual(side.locator(".search-hit").count(), 0)
        self.assertTrue(page.locator("#split-search-open").evaluate("e => e === document.activeElement"))
        self.assertEqual(page.input_value("#search-q"), "tide")
        self.assertEqual(self.count(page), "7/7")
        self.assertEqual(page.locator("#p3 .search-hit.cur").count(), 1)
        self.assertEqual(page.locator("#left").evaluate("e => e.scrollTop"), main_top)

    def test_switching_to_markdown_discards_a_pending_pdf_search(self):
        """A late PDF response leaves the replacement note on screen without PDF search controls or highlights."""
        page = self.view_side()
        held = []

        def review_pdf(url):
            """Match only requests for the side PDF file."""
            parts = urlsplit(url)
            return parts.path == "/pdf" and parse_qs(parts.query).get("doc") == ["rv"]

        page.route(review_pdf, lambda route: held.append(route))
        field = self.disclose_side(page)
        with page.expect_request(lambda request: review_pdf(request.url), timeout=5000):
            field.fill("tide")
        until(page, lambda: field.is_visible() and bool(held))
        try:
            page.select_option("#split-doc", "nt")
            page.wait_for_selector("#split-body h1", timeout=5000)
        finally:
            held[0].fallback()
        settle(page)
        self.assertEqual(page.inner_text("#split-body h1"), "Review note")
        self.assertFalse(page.is_visible("#split-search-open"))
        self.assertTrue(field.is_hidden())
        self.assertEqual(page.locator("#split-body .search-hit").count(), 0)

    def test_a_long_unicode_query_fits_on_a_phone_and_closing_drops_its_search(self):
        """The narrow search row fits a long query, finds decomposed Hangul, and reopens empty after a pane close."""
        page = self.view_side(dev=VIEWPORTS["fold outer 344x882"])
        field = self.disclose_side(page)
        query = unicodedata.normalize("NFD", "관측소의 조류 기록")
        field.fill(query)
        self.side_count(page, "1/1")
        field.fill((query + " ") * 5)
        self.side_count(page, "0/0")
        for selector in ("#split-search-prev", "#split-search-next"):
            self.assertTrue(page.is_visible(selector))
            self.assertTrue(page.is_disabled(selector))
        self.assertTrue(page.is_visible("#split-search-close"))
        self.assertTrue(page.locator("#split-search").evaluate("e => e.scrollWidth <= e.clientWidth"))
        self.press(page, "#split-close")
        self.assertFalse(page.is_visible("#split"))
        self.press(page, "#btn-split")
        page.wait_for_selector("#split-body .sp-pg img", timeout=5000)
        self.assertEqual(self.disclose_side(page).input_value(), "")
        self.assertEqual(page.text_content("#split-search-count"), "")

    def test_both_phone_searches_leave_the_short_side_pane_usable(self):
        """With a quarter-height side pane, the main search does not cover its hits, input, or navigation."""
        for device_name, viewport in PHONES.items():
            with self.subTest(device=device_name):
                page = self.view_side(side="ms", dev=viewport)
                grip = page.locator("#split-grip")
                grip.press("Home")
                self.assertEqual(grip.get_attribute("aria-valuenow"), "25")
                self.search(page, "tide")
                field = self.side_last_hit(page)
                self.assert_side_hit_uncovered(page)
                page.locator("#split-search-next").tap(timeout=3000)
                self.side_count(page, "1/7")
                field.tap(timeout=3000)
                self.assertTrue(field.evaluate("e => e === document.activeElement"))
                self.assertTrue(page.is_visible("#search-q"))
                self.assertEqual(page.input_value("#search-q"), "tide")
                page.context.close()

    def test_tablet_side_hit_scrolls_clear_of_the_folded_sheet(self):
        """Both searches can show their results above the folded sheet at a 60/40 tablet split."""
        page = self.view_side(side="ms", dev=VIEWPORTS["tablet 768x1024"])
        grip = page.locator("#split-grip")
        self.assertEqual(grip.get_attribute("aria-orientation"), "vertical")
        grip.press("ArrowRight")
        grip.press("ArrowRight")
        self.assertEqual(grip.get_attribute("aria-valuenow"), "40")
        self.search(page, "tide")
        self.side_last_hit(page)
        self.assert_side_hit_uncovered(page)

    def test_short_landscape_search_preserves_room_to_show_a_side_hit(self):
        """A quarter-height landscape split shows the current hit with the pin panel folded or open."""
        for width, height, pins_open in ((667, 375, "false"), (912, 412, "true")):
            with self.subTest(viewport=(width, height)):
                page = self.view_side(side="ms", dev=device(width, height))
                self.assertEqual(page.get_attribute("#btn-side", "aria-expanded"), pins_open)
                grip = page.locator("#split-grip")
                self.assertEqual(grip.get_attribute("aria-orientation"), "horizontal")
                grip.press("Home")
                self.assertEqual(grip.get_attribute("aria-valuenow"), "25")
                self.side_last_hit(page)
                self.assertGreater(page.locator("#split-body").evaluate("e => e.clientHeight"), 0)
                self.assert_side_hit_uncovered(page)
                page.context.close()

    def test_landscape_default_split_shows_side_hits_with_pins_open(self):
        """Opening pins on a short landscape screen leaves the first and last side results readable."""
        for width, height in ((640, 360), (648, 375)):
            with self.subTest(viewport=(width, height)):
                page = self.view_side(side="ms", dev=device(width, height))
                self.assertEqual(page.get_attribute("#split-grip", "aria-valuenow"), "50")
                self.assertEqual(self.tap_button_center(page, "#pin-reopen"), "pin-reopen")
                self.assertEqual(page.get_attribute("#btn-side", "aria-expanded"), "true")
                field = self.disclose_side(page)
                field.fill("tide")
                self.side_count(page, "1/7")
                settle(page)
                with self.subTest(hit="first"):
                    self.assert_side_hit_uncovered(page)
                field.press("Shift+Enter")
                self.side_count(page, "7/7")
                settle(page)
                with self.subTest(hit="last"):
                    self.assert_side_hit_uncovered(page)
                page.context.close()

    def test_main_search_leaves_side_magnifier_tappable_on_small_phones(self):
        """The side magnifier focuses its own query and its results stay clear of the active main search."""
        for width, height, share in ((320, 480, "25"), (568, 320, "50")):
            with self.subTest(viewport=(width, height), share=share):
                page = self.view_side(side="ms", dev=device(width, height))
                grip = page.locator("#split-grip")
                if share == "25":
                    grip.press("Home")
                self.assertEqual(grip.get_attribute("aria-valuenow"), share)
                self.search(page, "tide")
                self.assertEqual(self.count(page), "1/7")
                target = self.tap_button_center(page, "#split-search-open")
                self.assertEqual((target, self.count(page)), ("split-search-open", "1/7"))
                field = page.locator("#split-search-q")
                self.assertTrue(field.evaluate("e => e === document.activeElement"))
                field.fill("tide")
                self.side_count(page, "1/7")
                settle(page)
                self.assert_side_hit_uncovered(page)
                field.press("Shift+Enter")
                self.side_count(page, "7/7")
                settle(page)
                self.assert_side_hit_uncovered(page)
                self.assertTrue(page.is_visible("#search-q"))
                self.assertEqual((page.input_value("#search-q"), self.count(page)), ("tide", "1/7"))
                page.context.close()

    def test_empty_main_search_leaves_side_magnifier_tappable(self):
        """The side magnifier focuses its empty field without switching documents or loading the side PDF."""
        for width, height, share, pin_opener in (
            (600, 360, "50", "#pin-reopen"),
            (568, 320, "50", None),
            (320, 480, "25", None),
            (390, 844, "50", "#btn-side"),
            (320, 480, "25", "#btn-side"),
        ):
            with self.subTest(viewport=(width, height), share=share, pin_opener=pin_opener):
                self.pdf_requests.clear()
                page = self.view_side(side="rv", dev=device(width, height))
                grip = page.locator("#split-grip")
                if share == "25":
                    grip.press("Home")
                self.assertEqual(grip.get_attribute("aria-valuenow"), share)
                if pin_opener:
                    self.assertEqual(self.tap_button_center(page, pin_opener), pin_opener[1:])
                    self.assertEqual(page.get_attribute("#btn-side", "aria-expanded"), "true")
                if pin_opener == "#btn-side":
                    self.assertEqual(self.tap_button_center(page, "#search-open"), "search-open")
                    self.assertEqual(page.evaluate("document.activeElement.id"), "search-q")
                    self.assertEqual(page.get_attribute("#btn-side", "aria-expanded"), "false")
                else:
                    self.disclose(page)
                self.assertEqual(page.input_value("#search-q"), "")
                target = self.tap_button_center(page, "#split-search-open")
                focused = page.evaluate("document.activeElement.id")
                field = page.locator("#split-search-q")
                side_field_uncovered = self.side_field_uncovered(field)
                documents = (urlsplit(page.url).fragment, page.input_value("#split-doc"))
                page.context.close()
                self.assertEqual(
                    (target, focused, side_field_uncovered, documents, set(self.pdf_requests)),
                    ("split-search-open", "split-search-q", True, ("doc=ms&side=rv", "rv"), {"ms"}),
                )

    def test_side_search_clears_the_open_pin_sheet(self):
        """The side query and both ends of its results stay reachable after opening search over the pin sheet."""
        for width, height in ((390, 844), (673, 841)):
            with self.subTest(viewport=(width, height)):
                self.pdf_requests.clear()
                page = self.view_side(dev=device(width, height))
                grip = page.locator("#split-grip")
                grip.press("End")
                self.assertEqual(grip.get_attribute("aria-valuenow"), "75")
                pin_opener = "#btn-side" if page.is_visible("#btn-side") else "#pin-reopen"
                self.assertEqual(self.tap_button_center(page, pin_opener), pin_opener[1:])
                self.assertEqual(page.get_attribute("#btn-side", "aria-expanded"), "true")
                self.assertEqual(self.tap_button_center(page, "#split-search-open"), "split-search-open")
                field = page.locator("#split-search-q")
                self.assertEqual(page.evaluate("document.activeElement.id"), "split-search-q")
                self.assertNotIn("rv", self.pdf_requests)
                with self.subTest(target="field"):
                    self.assertTrue(self.side_field_uncovered(field), "the side query field is clipped or covered")
                field.fill("tide")
                self.side_count(page, "1/4")
                settle(page)
                with self.subTest(target="first hit"):
                    self.assert_side_hit_uncovered(page)
                field.press("Shift+Enter")
                self.side_count(page, "4/4")
                settle(page)
                with self.subTest(target="last hit"):
                    self.assert_side_hit_uncovered(page)
                page.context.close()

    def test_short_landscape_next_hit_is_tappable_beside_the_pin_reopen_button(self):
        """Tapping the next result at a narrow seam wraps the search and leaves the pin panel folded."""
        for width, height in ((780, 360), (720, 320)):
            with self.subTest(viewport=(width, height)):
                page = self.view_side(side="ms", dev=device(width, height))
                grip = page.locator("#split-grip")
                grip.press("Home")
                self.assertEqual(grip.get_attribute("aria-valuenow"), "25")
                self.side_last_hit(page)
                self.assertTrue(page.is_visible("#pin-reopen"))
                target = self.tap_button_center(page, "#split-search-next")
                self.assertEqual(
                    (target, page.text_content("#split-search-count"), page.is_visible("#pin-reopen")),
                    ("split-search-next", "1/7", True),
                )
                page.context.close()

    def test_tablet_close_split_is_tappable_beside_the_pin_reopen_button(self):
        """The open side search leaves the split's close button reachable on stacked tablets."""
        for width, height, keys, share in ((673, 841, ("ArrowUp", "ArrowUp"), "60"), (640, 480, ("End",), "75")):
            with self.subTest(viewport=(width, height)):
                page = self.view_side(side="ms", dev=device(width, height))
                grip = page.locator("#split-grip")
                self.assertEqual(grip.get_attribute("aria-orientation"), "horizontal")
                for key in keys:
                    grip.press(key)
                self.assertEqual(grip.get_attribute("aria-valuenow"), share)
                self.side_last_hit(page)
                target = self.tap_button_center(page, "#split-close")
                self.assertEqual((target, page.is_visible("#split")), ("split-close", False))
                page.context.close()


class PinReading(SearchBase):
    """Changed and completed selections use current PDF text without editing the saved pin."""

    def test_rewritten_sentence_is_a_read_only_hint_before_click(self):
        page = self.view()
        requests = []
        page.on("request", lambda request: requests.append(request.url))
        page.evaluate("""() => {
          setReviewAll([{id:900,doc:DOC,file:'a.tex',kind:'paragraph',via:'synctex',scope:'para',lo:4,hi:4,
            state:'review',note:'Read',close_reply:'Updated',page:3,est:true,
            frac:[0.1,0.5,0.4,0.3],quote:'quiet dawn',anchor:{head:'A quiet dawn; the first reading arrives later.'}}]);
          setSide(false);setShowAll(false);selectSection('review');drawPins();marks();
        }""")
        badge = page.locator('#p1 .mark.rv.sentence button[data-id="900"]')
        badge.wait_for(timeout=5000)
        page.evaluate("marks()")
        self.assertEqual(badge.count(), 1)
        self.assertEqual(page.locator('.review-unplaced button[data-id="900"]').count(), 0)
        self.assertFalse(any("revision-diff" in url or "/api/snippet" in url or "/api/pick" in url for url in requests))
        badge.click(timeout=4000)
        page.wait_for_selector('.mark-review[data-id="900"] .mark-reply', timeout=4000)
        self.assertEqual(page.evaluate("[REVIEW_ALL[0].page, REVIEW_ALL[0].lo, SIDE_OPEN]"), [3, 4, False])

    def test_pending_reviews_are_reachable_before_any_click(self):
        page = self.view()
        requests = []
        page.on("request", lambda request: requests.append(request.url))
        page.evaluate(r"""() => {
          const pin = {doc:DOC,file:'a.tex',kind:'paragraph',via:'synctex',scope:'para',lo:4,hi:4,
            state:'review',note:'Read',close_reply:'Updated',close_ref:'a'.repeat(40),page:3,est:true,
            frac:[0.1,0.5,0.4,0.3],quote:'Station old',anchor:{head:'\\item \\textbf{Shore station notes}'}};
          setReviewAll([{...pin,id:801},{...pin,id:802,anchor:{head:'\\item \\textbf{Station removed}'}},
            {...pin,id:803,quote:'The tide turns twice a day. New ending',stale:true},
            {...pin,id:804,quote:'tide'}, {...pin,id:805,quote:'',page:8}]);
          setSide(false);setShowAll(false);selectSection('review');drawPins();marks();
        }""")
        page.wait_for_selector('.review-unplaced button[data-id="802"]', timeout=5000)
        self.assertEqual(page.locator("#p1 .mark.rv.quoted button").all_text_contents(), ["801", "803"])
        self.assertEqual(page.locator("#p3 .mark.rv").count(), 0)
        self.assertEqual(page.locator("#p3 ~ .review-unplaced button").all_text_contents(), ["#802", "#804"])
        self.assertIn("8", page.locator("#p1 ~ .review-unplaced").inner_text())
        self.assertFalse(any("revision-diff" in url or "/api/snippet" in url or "/api/pick" in url for url in requests))
        self.assertEqual(page.evaluate("REVIEW_ALL[0].page"), 3)
        page.evaluate("marks()")
        self.assertEqual(page.locator('#doc [data-act="mark-jump"]').count(), 5)
        page.locator('.review-unplaced button[data-id="804"]').click(timeout=4000)
        page.wait_for_selector('.mark-review[data-id="804"] .mark-confirm', timeout=4000)
        self.assertTrue(page.is_visible(".mark-review .mark-reply"))
        self.assertTrue(page.is_visible(".mark-review .mark-change"))
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        page.evaluate("()=>{setReviewAll([]);drawPins();marks()}")
        self.assertEqual(page.locator(".review-unplaced").count(), 0)

    def test_document_review_order_survives_redraw_and_missing_locations(self):
        page = self.view()
        page.evaluate("""() => {
          const pin = {doc:DOC,file:'a.tex',kind:'paragraph',via:'synctex',scope:'para',lo:4,hi:4,
            state:'review',note:'Read',close_reply:'Updated',page:3,est:true,
            frac:[0.1,0.5,0.4,0.3],quote:'quiet dawn',anchor:{head:'A quiet dawn; the first reading arrives later.'}};
          setReviewAll([{...pin,id:888,quote:'',anchor:{head:'Deleted'}},
            {...pin,id:887,doc:'other'}, {...pin,id:889,page:9,quote:'',anchor:{}},
            {...pin,id:890,page:1,quote:'vanished station',anchor:{}},{...pin,id:891}]);
          setSide(false);setShowAll(false);selectSection('review');drawPins();marks();
        }""")
        page.wait_for_selector('#p1 .mark.rv.sentence button[data-id="891"]', timeout=5000)
        self.assertEqual(
            page.locator(".review-stops button").all_text_contents(), ["#891", "#890 ?", "#888 ?", "#889 ?"]
        )
        for pin, reason in [(891, ""), (890, "저장된 구절"), (888, "인용문이 없고"), (889, "9쪽")]:
            page.locator(".review-next").click(timeout=3000)
            panel = page.locator(f'.mark-review[data-id="{pin}"]')
            self.assertTrue(panel.locator(".mark-reply").is_visible())
            self.assertTrue(panel.locator(".mark-confirm").is_visible())
            if reason:
                self.assertIn(reason, panel.locator(".review-reason").inner_text())
                self.assertTrue(panel.locator(".review-locate").is_visible())
            self.assertFalse(page.evaluate("SIDE_OPEN"))
            page.evaluate("marks()")
            self.assertEqual(page.locator(".review-stops [aria-current]").get_attribute("data-id"), str(pin))
        self.assertTrue(page.is_disabled(".review-next"))
        page.locator(".review-prev").click(timeout=3000)
        page.evaluate("()=>{setReviewAll(REVIEW_ALL.filter(pin=>pin.id!==888));drawPins();marks()}")
        self.assertEqual(page.locator(".review-next").get_attribute("data-id"), "889")
        page.evaluate("()=>{setReviewAll([]);drawPins();marks()}")
        self.assertEqual(page.locator(".review-route").count(), 0)

    NUMBER = """() => {
      markBadgeSides();markBadgeSides();   // a second pass keeps the place
      const sheet=document.querySelector('.mark.rv.quoted').parentElement, pane=document.querySelector('#left');
      const page=sheet.getBoundingClientRect();
      const mark=document.querySelector('.mark.rv.quoted').getBoundingClientRect();
      const badge=document.querySelector('.mark.rv.quoted button').getBoundingClientRect();
      const ink=pageInk(Number(sheet.id.slice(1)));
      return {
        read:ink.length>0, shown:badge.left>=0 && badge.right<=innerWidth,
        wide:mark.left+pane.scrollLeft>pane.getBoundingClientRect().left+pane.clientWidth,   // past the pane unscrolled
        dx:mark.left-badge.right, dy:mark.top-badge.bottom, h:badge.height,
        covers:ink.some(([x,y,w,h])=>page.left+x*page.width<badge.right && page.left+(x+w)*page.width>badge.left
          && page.top+y*page.height<badge.bottom && page.top+(y+h)*page.height>badge.top),
      };
    }"""

    def review_number(self, quote, number=1):
        """The document with one pin awaiting review on `quote`, its passage found on page `number` of the PDF."""
        page = self.view()
        page.evaluate(
            """([quote, page]) => {
          const pin = {id:505,doc:DOC,file:'a.tex',kind:'paragraph',via:'synctex',scope:'para',lo:4,hi:4,
            state:'review',note:'Read',page,est:true,frac:[0.1,0.5,0.4,0.3],quote};
          setReviewAll([pin]);setSide(false);drawPins();marks();
        }""",
            [quote, number],
        )
        page.wait_for_selector(f"#p{number} .mark.rv.quoted button", timeout=5000)
        return page

    def test_a_mid_line_number_stays_on_its_marks_corner(self):
        """The only room free of text is the page's margin, far from a mark in the middle of a line: a number there no
        longer says which mark it names. It stays on the corner at every window width, wholly shown."""
        page = self.review_number("the Tide table hangs by the door")
        for width in (1440, 320, 390, 1440):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 800})
                settle(page)
                got = page.evaluate(self.NUMBER)
                self.assertTrue(got["read"] and got["shown"], got)
                self.assertTrue(-12 < got["dx"] < 0 and -8 < got["dy"] < 0, got)

    def test_a_number_at_the_start_of_a_line_stands_beside_the_text(self):
        """The margin is right there, so the number steps into it: it covers no letter and still touches its mark's
        side, at every window width."""
        page = self.review_number("The tide turns twice a day")
        for width in (1440, 390, 1440):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 800})
                settle(page)
                got = page.evaluate(self.NUMBER)
                self.assertTrue(got["read"] and got["shown"], got)
                self.assertFalse(got["covers"], got)
                self.assertLess(got["dx"], got["h"], got)

    def test_a_number_far_to_the_right_of_a_zoomed_page_steps_aside_too(self):
        """A zoomed page is wider than its pane. Text in its right part has the same room beside it as text at the left,
        and the number uses it wherever the pane is scrolled."""
        page = self.review_number("the far lighthouse", 2)
        page.evaluate("zoomTo(PAGE_SCALE * 3)")
        settle(page)
        for part in (0, 1):
            with self.subTest(part=part):
                page.evaluate("(part) => {const pane=$('#left');pane.scrollLeft=part*pane.scrollWidth;}", part)
                settle(page)
                got = page.evaluate(self.NUMBER)
                self.assertTrue(got["read"] and got["wide"], got)
                self.assertFalse(got["covers"], got)
                self.assertLess(got["dx"], got["h"], got)

    def test_review_recovery_rejects_competing_passages(self):
        page = self.view()
        result = page.evaluate(r"""()=>{
          const head='\\item \\textbf{Shore station notes}';
          const start='harbourstationmarks', end='weatherreportend';
          const pages=[start,'other'+end];
          return [reviewPassage(pages,start+'edited'+end,''),
            reviewPassage([start,start],start+'replaced',''),
            reviewPassage(['shorestationnotes','shorestationnotes'],'Station old',head),
            reviewPassage(['shorestationnotes'],'unrelated text',head),
            reviewPassage(['shorestationnotes'],'Station old',head)?.page,
            reviewPassage([start,start.slice(3)],start+'replaced','')?.page];
        }""")
        self.assertEqual(result, [None, None, None, None, 1, 1])

    def test_scoped_badges_and_unlocated_review_keep_the_manuscript(self):
        page = self.view()
        page.evaluate("""() => {
          setDocs([...DOCS,{...DOCS[0],key:'other'}]);
          const pin={id:601,doc:DOC,file:'a.tex',kind:'paragraph',via:'synctex',scope:'para',lo:4,hi:4,
            quote:'The tide turns twice a day and the Tide table hangs by the door.',state:'review',note:'Read',
            close_ref:'a'.repeat(40),page:3,est:true,frac:[0.1,0.5,0.4,0.3]};
          setReviewAll([pin,{...pin,id:602,doc:'other'}]);
          setOpenAll([{...pin,state:'open',id:603,doc:'other'}]);
          setShowAll(false);selectSection('review');setSide(true);drawPins();marks();
        }""")
        page.wait_for_selector('#p1 .mark.quoted.est[data-pin="601"]', timeout=5000)
        for all_docs, counts in [(False, [0, 1]), (True, [1, 2]), (False, [0, 1])]:
            page.evaluate("all=>{setShowAll(all);drawPins()}", all_docs)
            for selector in ("#btn-side", "#nav-side"):
                self.assertEqual(
                    page.locator(selector).evaluate(
                        "el=>['.side-n','.rv-n'].map(sel=>Number(el.querySelector(sel).textContent))"
                    ),
                    counts,
                )
            self.assertEqual(page.locator("#sheet-tabs [data-sec=review] b").text_content(), str(counts[1]))
            self.assertIn(f"검토 {counts[1]}", page.title())
        page.locator("#review-pins .n.go:visible, #review-pins .go-all:visible").first.click()
        self.assertEqual(page.locator('#p1 .mark.flash[data-pin="601"]').count(), 1)
        self.assertEqual(page.evaluate("REVIEW_ALL[0].page"), 3)
        page.evaluate("""()=>{REVIEW_ALL[0].quote='';REVIEW_ALL[0].close_ref='unknown';drawPins();marks()}""")
        page.locator("#review-pins .n.go:visible, #review-pins .go-all:visible").first.click()
        self.assertEqual(page.locator(".mark[data-pin='601']").count(), 0)
        self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        self.assertTrue(page.locator("#review-pins .b-change").is_visible())
        page.evaluate("()=>{setReviewAll(REVIEW_ALL.slice(1));drawPins()}")
        self.assertEqual(page.locator("#sheet-tabs [data-sec=review] b").text_content(), "0")
        self.assertTrue(page.locator("#nav-side .rv-n").is_hidden())

    def test_selected_words_survive_an_edit_without_highlighting_the_paragraph(self):
        page = self.view()
        page.evaluate("""()=>{for (const [id,quote] of [[701,'Earlier text and the Tide table hangs by the door.'],[702,'tide']]) {
          PINS.push({id,doc:DOC,kind:'paragraph',scope:'para',via:'synctex',lo:4,hi:5,page:1,quote,
            est:true,boxes:[{page:1,frac:[0.08,0.05,0.88,0.5]}]});
        } marks()}""")
        page.wait_for_selector('#p1 .mark.quoted[data-pin="701"]', timeout=5000)
        self.assertLess(page.locator('.mark[data-pin="701"]').evaluate("e=>parseFloat(e.style.height)"), 4)
        self.assertEqual(page.locator('.mark.range-only[data-pin="702"] button').count(), 1)
        self.assertEqual(
            page.locator('.mark[data-pin="702"]').evaluate("e=>getComputedStyle(e).backgroundColor"), "rgba(0, 0, 0, 0)"
        )

    def test_text_picked_table_row_rejects_a_remote_synctex_heading(self):
        pages = [
            PAGES[0],
            [(380, 668, [("F1", "comparison setting")]), (380, 654, [("F1", "baseline setting")])],
            [(380, 668, [("F1", "baseline setting")]), (380, 654, [("F1", "baseline setting")])],
        ]
        put_build(self.doc, self.pages_dir.name, search_pdf(pages), 3)
        page = self.view()
        page.evaluate("""()=>{
          const pin={id:810,doc:DOC,file:'a.tex',kind:'env:minipage',via:'text',scope:'env',lo:10,hi:29,
            quote:'compared, baseline setting',state:'review',note:'Separate rows',page:2,est:true,
            frac:[.62,.15,.2,.001],boxes:[{page:1,frac:[.11,.10,.42,.023]}]};
          setReviewAll([pin,{...pin,id:811,page:3},{...pin,id:812,frac:[.1,.7,.2,.01]},
            {...pin,id:813,quote:'Shore station notes'}]);
          setShowAll(false);selectSection('review');setSide(true);drawPins();marks();
          jumpPin(810);
        }""")
        page.wait_for_selector('#p2 .mark.rv.quoted[data-pin="810"]', timeout=4000)
        page.wait_for_selector('#p1 .mark.rv.quoted[data-pin="813"]', timeout=4000)
        page.wait_for_function("!!dragPage(3).page")
        page.evaluate("marks()")
        self.assertEqual(page.locator('#p1 [data-pin="810"],.mark[data-pin="811"],.mark[data-pin="812"]').count(), 0)
        self.assertAlmostEqual(
            page.locator('#p2 .mark.rv[data-pin="810"]').evaluate("e=>parseFloat(e.style.top)"), 16, delta=1
        )
        page.evaluate("jumpPin(810)")
        page.wait_for_selector('#p2 .reading-passage.quoted[data-pin="810"]', timeout=4000)
        self.assertEqual(page.evaluate("REVIEW_ALL[0].boxes[0].page"), 1)
        page.evaluate("readPassage(REVIEW_ALL[1],placeReadingMark)")
        self.assertEqual(page.locator('.reading-passage[data-pin="811"]').count(), 0)

    def test_short_quote_requires_a_unique_surviving_phrase_inside_the_source_range(self):
        page = self.view()
        result = page.evaluate("""async()=>{
            const sheet = await dragPage(1).ready;
            const boxes=[{page:1,frac:[0,0,1,1]}];
            const probe=(before,after)=>{
                const row=sheet.flow.rows[0];
                const fake={...sheet,flow:{t:after,rows:[{...row,at:0,cut:0,n:after.length}],order:[0]}};
                return !!localQuote(fake,before,boxes,true);
            };
            return [probe('이후 22개월','22개월 연속 운영'),probe('전이 유지와 부정 전이','사전학습 유지와 부정 전이'),
                probe('이후 22개월','22개월 및 22개월'),probe('이후 20260101','20260101'),probe('이후 22개월','영역 밖')];
        }""")
        self.assertEqual(result, [True, True, False, False, False])

    def test_history_follows_two_successive_rewrites_only_on_an_unbroken_path(self):
        page = self.view()
        head, middle, base = [char * 40 for char in "abc"]
        rows = [{"id": head, "parents": [middle]}, {"id": middle, "parents": [base]}, {"id": base}]
        page.route("**/api/revisions?*", lambda route: route.fulfill(json={"revisions": rows}))
        start = "People counted the boats by the shore during the afternoon before the storm."
        change = "We recorded each vessel by the shore during the afternoon before the storm."
        end = "We recorded each vessel by the shore during the summer high tide at dusk."
        calls = []

        def revision(route):
            query = parse_qs(urlsplit(route.request.url).query)
            commit = query["commit"][0]
            calls.append(commit)
            prior = start if "base" in query or commit == middle else change
            current = change if commit == middle else end
            diff = "diff --git a/paper.tex b/paper.tex\n--- a/paper.tex\n+++ b/paper.tex\n"
            diff += f"@@ -5 +5 @@\n-{prior}\n+{current}\n"
            route.fulfill(json={"id": commit, "base": query.get("base", [None])[0], "diff": diff, "truncated": False})

        page.route("**/api/revision-diff?*", revision)
        locate = """text=>historyLines({id:913,doc:DOC,lo:5,hi:5,kind:'paragraph',file:'paper.tex',
          rel_path:'paper.tex',anchor:{head:text},close_ref:'c'.repeat(40),changes:[{lo:5,hi:5,file:'paper.tex'}]})"""
        self.assertEqual(page.evaluate(locate, start), {"lo": 5, "hi": 5, "evidence": end})
        self.assertEqual(calls, [head, middle, head])
        rows[0]["parents"].append("d" * 40)
        self.assertIsNone(page.evaluate(locate, start))
        self.assertEqual(calls, [head, middle, head, head])

    def test_done_number_reads_only_its_scoped_git_replacement(self):
        page = self.view()
        requests = []

        def patch(route):
            requests.append(route.request.url)
            route.fulfill(
                json={
                    "id": "a" * 40,
                    "scope": {"mode": "commit", "pin": 801, "source": "changes", "hunks": 1, "other": 0},
                    "truncated": False,
                    "diff": "@@ -1 +1 @@\n-The previous observation was recorded.\n+master of the quay. Midday: the tide is high.\n",
                }
            )

        page.route("**/api/revision-diff?*", patch)
        page.evaluate("""()=>{
          const pin={id:801,state:'done',doc:DOC,page:1,file:'paper.tex',est:true,kind:'paragraph',lo:3,hi:3,via:'synctex',
            close_ref:'a'.repeat(40),quote:'The previous observation was recorded.',note:'Review',scope:'para'};
          setDoneAll([pin]);setDone([pin]);setSide(true);selectSection('done');drawPins();marks()
        }""")
        self.assertEqual(requests, [])
        page.locator('.arc-row[data-id="801"] .n').click()
        page.wait_for_selector('#p2 .reading-passage.quoted[data-pin="801"]', timeout=4000)
        self.assertEqual(len(requests), 1)
        self.assertIn("pin=801", requests[0])
        self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        self.assertEqual(page.evaluate("DONE_ALL.map(p=>[p.state,p.page,p.lo])"), [["done", 1, 3]])

    def figure_review(self, page, old_frame=False, stale=False):
        """A figure pin was closed together with another file. A later edit added twelve lines above it."""
        current = page.evaluate("META.pages_build")
        original = r"\begin{figure*}[t]"
        end = r"\end{figure*}"
        source = [""] * 160
        source[61:67] = [
            original,
            r"\centering",
            r"\includegraphics{overview}",
            r"\caption{Tide study}",
            r"\label{fig:tide}",
            end,
        ]
        source[48:54] = [
            original,
            r"\centering",
            r"\includegraphics{other}",
            r"\caption{Other study}",
            r"\label{fig:other}",
            end,
        ]
        calls = []

        def snippet(route):
            query = parse_qs(urlsplit(route.request.url).query)
            first, last = [int(query[key][0]) for key in ("lo", "hi")]
            calls.append((first, last))
            data = {
                "lo": first,
                "hi": last,
                "file": "paper.tex",
                "text": "\n".join(source[first - 1 : last]),
                "n_lines": len(source),
            }
            if "boxes" in query:
                data.update(
                    boxes_build="earlier" if stale else current,
                    levels=[{"lo": first, "hi": last, "boxes": [{"page": 2, "frac": [0.1, 0.2, 0.8, 0.4]}]}],
                )
            route.fulfill(json=data)

        head, base = "a" * 40, "b" * 40
        page.route("**/api/snippet?*", snippet)
        page.route("**/api/revisions?*", lambda route: route.fulfill(json={"revisions": [{"id": head}, {"id": base}]}))
        diff = (
            "diff --git a/paper.tex b/paper.tex\n--- a/paper.tex\n+++ b/paper.tex\n@@ -4,0 +5,12 @@\n" + "+extra\n" * 12
        )

        def revision(route):
            if parse_qs(urlsplit(route.request.url).query)["commit"] == [base]:
                edited = [" " + line for line in source[61:67]]
                edited[3:4] = [r"-\caption{Earlier study}", r"+\caption{Tide study}"]
                close = "diff --git a/paper.tex b/paper.tex\n--- a/paper.tex\n+++ b/paper.tex\n@@ -50,6 +50,6 @@\n"
                route.fulfill(json={"id": base, "diff": close + "\n".join(edited) + "\n", "truncated": False})
                return
            route.fulfill(json={"id": head, "base": base, "diff": diff, "truncated": False})

        page.route("**/api/revision-diff?*", revision)
        frame = {
            "file": "paper.tex",
            "page": 1,
            "pdf_build": "pages-20260101000000",
            "levels": [{"lo": 50, "hi": 55, "boxes": [{"page": 1, "frac": [0, 0, 0.8, 0.8]}]}],
        }
        page.route(
            "**/api/pick",
            lambda route: route.fulfill(json=frame if old_frame else {"error": "expired", "pdf_build_gone": True}),
        )
        page.evaluate(
            """([head,tail])=>{
          const pin={doc:DOC,page:1,state:'review',id:842,kind:'env:figure*',scope:'env',via:'synctex',est:true,
            file:'paper.tex',rel_path:'paper.tex',lo:50,hi:55,anchor:{head,tail,head_off:0,tail_off:0},note:'Check chart',
            quote:'',frac:[0.3,0.4,0.12,0.1],pdf_build:'pages-20260101000000',close_ref:'bbbbbbb #7 and ccccccc #8',
            changes:[{file:'paper.tex',lo:50,hi:55},{file:'data.py',lo:6,hi:7}]};
          setReviewAll([pin,{...pin,id:843,frac:[0.6,0.25,0.15,0.15]}]);setSide(true);selectSection('review');drawPins();marks();
        }""",
            [original, end],
        )
        return calls

    def test_recover_subfigures_after_source_insertions_and_expired_build(self):
        page = self.view()
        calls = self.figure_review(page)
        self.assertEqual(calls, [])
        for pin_id, left in [(842, 30), (843, 60)]:
            page.locator(
                f'#review-pins [data-id="{pin_id}"] .go:visible, #review-pins [data-id="{pin_id}"] .go-all:visible'
            ).first.click()
            match = page.locator(f'#p2 .reading-passage[data-pin="{pin_id}"]')
            match.wait_for(timeout=3500)
            self.assertAlmostEqual(match.evaluate("e=>parseFloat(e.style.left)"), left)
            self.assertEqual(calls[-1], (62, 67))
            self.assertFalse(page.evaluate("document.body.classList.contains('revision-open')"))
        self.assertEqual(page.evaluate("REVIEW_ALL.map(p=>[p.page,p.lo])"), [[1, 50], [1, 50]])

    def test_scan_region_follows_image_and_rejects_a_second_copy(self):
        page = self.view()
        images = page.evaluate("""()=>{
          const canvas=document.createElement('canvas');canvas.width=canvas.height=128;
          const ctx=canvas.getContext('2d');
          function draw(x,y){
            ctx.fillStyle='white';ctx.fillRect(0,0,128,128);ctx.fillStyle='black';
            if(x) for(let i=0;i<64;i++)if((i*i+7*i+31)%17<8)ctx.fillRect(x+2*(i%8),y+2*Math.floor(i/8),2,2);
            return canvas.toDataURL().split(',')[1];
          }
          const pin={id:846,doc:DOC,page:1,state:'review',kind:'region',est:true,quote:'',
            frac:[.125,.125,.125,.125],pdf_build:'pages-20260101000000'};
          setReviewAll([pin]);drawPins();marks();
          return [draw(0,0),draw(16,16),draw(72,40)]
        }""")
        targets = {"page-2.png"}

        def respond(route):
            path = urlsplit(route.request.url).path
            number = 1 if "pages-20260101000000" in path else 2 if Path(path).name in targets else 0
            route.fulfill(body=base64.b64decode(images[number]), content_type="image/png")

        page.route("**/pages/**", respond)
        # The viewer has already loaded this build's immutable blank page images.
        # Assign each simulated rebuild a fresh key even in engines with a decoded-image cache.
        page.evaluate("()=>{META.pages_build='pages-20261001000000';jumpPin(846)}")
        hit = page.locator('#p2 .reading-passage[data-pin="846"]')
        hit.wait_for(timeout=3500)
        self.assertEqual(hit.evaluate("e=>[e.style.left,e.style.top]"), ["56.25%", "31.25%"])
        targets.add("page-3.png")
        page.evaluate("()=>{META.pages_build='pages-20261002000000'}")
        self.assertIsNone(page.evaluate("async()=>await readVisualRegion(REVIEW_ALL[0],()=>true)"))

    def test_old_object_frame_scales_the_selection_and_wrong_build_is_rejected(self):
        page = self.view()
        self.figure_review(page, old_frame=True)
        page.evaluate("jumpPin(842)")
        match = page.locator('#p2 .reading-passage[data-pin="842"]')
        match.wait_for(timeout=3500)
        self.assertEqual(match.evaluate("e=>[e.style.left,e.style.top,e.style.height]"), ["40%", "40%", "5%"])
        other = self.view()
        self.figure_review(other, stale=True)
        self.assertIsNone(other.evaluate("async()=>await readSourcePlace(REVIEW_ALL[0],()=>true)"))


class SearchFinds(SearchBase):
    """What a query finds in the three-page fixture and how its hits are shown and stepped through."""

    def passage_page(self, *, table=False, dev=DESKTOP):
        """Two consecutive lines and their on-screen drag endpoints, optionally with another cell to the right."""
        paragraph = [(72, 652, [("F1", "A quiet dawn; the first")]), (72, 637, [("F1", "reading comes later.")])]
        if table:
            self.main.write_text(
                "\\documentclass{article}\n\\begin{document}\n\\begin{table}\n\\begin{tabular}{ll}\n"
                "A quiet dawn; the first reading comes later. & Other column\\\\\n"
                "\\end{tabular}\n\\end{table}\n\\end{document}\n",
                encoding="utf-8",
            )
            paragraph.insert(1, (312, 652, [("F1", "Other column")]))
        (self.pages_dir / self.doc.pdf_name).write_bytes(search_pdf([paragraph, *PAGES[1:]]))
        page = self.view(dev)
        page.set_default_timeout(5000)
        if dev.get("has_touch"):
            page.tap("#btn-select")
            until(page, "SELMODE")
            settle(page)
        box = page.locator("#p1").bounding_box()
        self.PICK = {"frac": [108 / 612, 134 / 792, 44 / 612, 19 / 792]}
        start, end = [
            (box["x"] + box["width"] * x / 612, box["y"] + box["height"] * y / 792) for x, y in ((152, 134), (108, 153))
        ]
        return page, start, end

    def test_passage_cursor_distinguishes_text_from_blank_paper(self):
        """Hovering a selectable word shows an I-beam. Moving into the margin restores the area cursor."""
        page, start, _ = self.passage_page()
        cursor = "([x,y]) => getComputedStyle(document.elementFromPoint(x,y)).cursor"
        page.mouse.move(*start)
        until(page, lambda: page.evaluate(cursor, start) == "text")
        margin = (page.locator("#p1").bounding_box()["x"] + 24, start[1])
        page.mouse.move(*margin)
        until(page, lambda: page.evaluate(cursor, margin) == "crosshair")

    def test_multiline_ink_and_mode_survive_a_delayed_pick(self):
        """The release retains both underlines. A mode chosen before source lookup finishes wins over the reply."""
        page, start, end = self.passage_page()
        held = []
        page.route("**/api/pick*", lambda route: held.append(route))
        page.mouse.move(*start)
        page.mouse.down()
        page.mouse.move(*end, steps=12)
        ink = page.locator("#p1 .sel.quoted:visible")
        self.assertEqual(ink.count(), 2)
        page.mouse.up()
        until(page, lambda: page.evaluate("COMPOSE.picking") and held)
        tools = page.locator("#pick-tools")
        try:
            self.assertEqual(ink.count(), 2)
            self.assertEqual(page.locator("#p1 .sel.pending:not(.quoted):visible").count(), 0)
            tools.locator('[data-pick-mode="area"]').click()
            self.assertEqual(ink.count(), 0)
            self.assertEqual(page.locator("#p1 .sel.pending:visible").count(), 1)
        finally:
            held[0].fallback()
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        self.assertEqual(tools.locator("[aria-pressed=true]").get_attribute("data-pick-mode"), "area")
        self.assertEqual(ink.count(), 0)
        self.assertTrue(page.locator("#c-quote").is_hidden())

    def test_passage_stays_locked_across_table_gaps_and_release_in_margin(self):
        """The raw end stays available for area mode. The saved passage ends at the last valid letter."""
        page, start, end = self.passage_page(table=True)
        box = page.locator("#p1").bounding_box()
        margin = (box["x"] + box["width"] * 24 / 612, end[1])
        other = (box["x"] + box["width"] * 335 / 612, start[1])
        page.mouse.move(*start)
        until(page, "document.querySelector('#p1').classList.contains('text-hit')")
        page.mouse.down()
        ink = page.locator("#p1 .sel.quoted:visible")
        page.mouse.move(*other)
        self.assertEqual(ink.count(), 1)
        for point in (end, margin, other, end, margin):
            page.mouse.move(*point)
            self.assertEqual(ink.count(), 2)
            self.assertTrue(page.locator("#p1.text-hit").count())
        with page.expect_request("**/api/pick*") as request:
            page.mouse.up()
        self.assertAlmostEqual(request.value.post_data_json["x0"], 108, delta=2)
        self.assertEqual(ink.count(), 2)
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        self.assertEqual(ink.count(), 2)
        tools = page.locator("#pick-tools")
        self.assertEqual(tools.locator("[aria-pressed=true]").get_attribute("data-pick-mode"), "text")
        tools.locator('[data-pick-mode="area"]').click()
        self.assertAlmostEqual(page.evaluate("COMPOSE.current.frac[2]"), 128 / 612, delta=0.004)
        tools.locator('[data-pick-mode="text"]').click()
        self.assertAlmostEqual(page.evaluate("COMPOSE.current.frac[2]"), 44 / 612, delta=0.004)
        page.locator("#sel-pop textarea").fill("Keep these two lines")
        page.locator('[data-act="pop-save"]').click()
        page.locator(".mark.quoted").first.wait_for()
        page.reload()
        page.wait_for_function("document.querySelectorAll('#p1 .mark.quoted').length === 2", timeout=5000)

    def test_multiline_table_text_keeps_its_quote_and_table_source(self):
        """A table is the editable source range, but a drag in one cell still highlights just its text."""
        page, start, end = self.passage_page(table=True)
        page.mouse.move(*start)
        page.mouse.down()
        page.mouse.move(*end, steps=12)
        page.mouse.up()
        group = page.locator("#sel-pop .pick-modes")
        group.wait_for()
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        self.assertIn("L3-L7", page.locator("#c-loc").inner_text())
        self.assertEqual(group.locator("[aria-pressed=true]").get_attribute("data-pick-mode"), "text")
        quote = page.locator("#c-quote .q-t").text_content()
        self.assertIn("first read", quote)
        self.assertNotIn("Other column", quote)
        self.assertEqual(page.locator("#p1 .sel.pending.quoted").count(), 2)

    def test_touch_tools_and_quick_note_leave_both_lines_visible(self):
        """A phone pick leaves the sheet closed until Details, even while switching modes."""
        page, start, end = self.passage_page(table=True, dev=PHONES["phone 320x720"])
        touch_drag(page.context.new_cdp_session(page), touch_line(*start, *end, 12))
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        settle(page)
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertTrue(page.is_visible("#sel-pop"))
        self.assertFalse(page.evaluate("document.activeElement.matches('textarea')"))
        tools = page.locator("#pick-tools")
        tools.wait_for()
        self.assertEqual(page.evaluate(MISSES_44, "#pick-tools button"), [])
        lines = page.locator("#p1 .sel.pending.quoted")
        self.assertEqual(lines.count(), 2)
        self.assertTrue(
            lines.evaluate_all("""lines => {
                const tools = document.getElementById('pick-tools').getBoundingClientRect();
                const sheet = document.getElementById('sel-pop').getBoundingClientRect();
                return tools.top >= sheet.top && tools.bottom <= sheet.bottom && lines.every(line => {
                    const r = line.getBoundingClientRect();
                    return r.bottom <= sheet.top || r.top >= sheet.bottom;
                });
            }"""),
            "the quick note, with the modes in it, must leave both underlines visible",
        )
        tools.locator('[data-pick-mode="area"]').tap()
        page.locator('#pick-tools [data-pick-mode="area"][aria-pressed=true]').wait_for()
        self.assertTrue(page.locator("#c-quote").is_hidden())
        tools.locator('[data-pick-mode="text"]').tap()
        self.assertIn("first read", page.locator("#c-quote .q-t").inner_text())

        page.locator("#sel-pop textarea").fill("Keep the quote")
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        page.locator('[data-act="pop-more"]').tap()
        self.assertTrue(page.is_hidden("#sel-pop"))
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        self.assertEqual(page.input_value("#note"), "Keep the quote")

    def test_touch_quick_save_does_not_raise_the_sheet(self):
        page, start, end = self.passage_page(table=True, dev=PHONES["phone 390x844"])
        touch_drag(page.context.new_cdp_session(page), touch_line(*start, *end, 12))
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        self.assertTrue(page.is_visible("#sel-pop"))
        page.locator("#sel-pop textarea").fill("Keep the quick note")
        page.locator('[data-act="pop-save"]').tap()
        page.locator(".mark.quoted").first.wait_for()
        self.assertTrue(page.is_hidden("#sel-pop"))
        self.assertFalse(page.evaluate("SIDE_OPEN"))
        self.assertEqual(page.evaluate("PINS.at(-1).note"), "Keep the quick note")

    def test_quick_note_reserves_solid_colour_for_save(self):
        page, start, end = self.passage_page(table=True, dev=PHONES["phone 390x844"])
        touch_drag(page.context.new_cdp_session(page), touch_line(*start, *end, 12))
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                page.evaluate("theme=>setTheme(theme)", theme)
                settle(page)
                fills = page.evaluate("""() => {
                    const mode = getComputedStyle(document.querySelector('#pick-tools [aria-pressed=true]'));
                    const save = getComputedStyle(document.querySelector('#sel-pop [data-act=pop-save]'));
                    const other = document.querySelectorAll('#pick-tools [aria-pressed=false], #sel-pop button:not([data-act=pop-save],[data-act=pick-mode])');
                    return {ink: mode.color, selected: mode.backgroundColor, save: save.backgroundColor,
                        others: [...other].map(b => getComputedStyle(b).backgroundColor)};
                }""")
                self.assertEqual(fills["ink"], fills["save"])
                self.assertNotEqual(fills["selected"], fills["save"])
                self.assertNotIn(fills["selected"], fills["others"])
                self.assertEqual(set(fills["others"]), {"rgba(0, 0, 0, 0)"})

    def test_passage_switch_and_saved_lines(self):
        """Dragging back across a line break follows reading order. A mode change preserves the source and note."""
        page, start, end = self.passage_page()
        for first, last in [(start, end), (end, start)]:
            page.mouse.move(*first, steps=6)
            page.mouse.down()
            page.mouse.move(*last, steps=6)
            page.mouse.up()
            group = page.locator("#pick-tools")
            group.wait_for()
            until(page, "!!COMPOSE.current && !COMPOSE.picking")
            self.assertEqual(group.locator("[aria-pressed=true]").get_attribute("aria-label"), "글자")
            self.assertCountEqual(
                group.locator("button:visible:has(svg)").evaluate_all("buttons => buttons.map(b => b.ariaLabel)"),
                ["글자", "영역", "영역 안 글자"],
            )
            note, mark = page.locator("#sel-pop").bounding_box(), page.locator("#p1 .sel.pending").last.bounding_box()
            self.assertEqual(page.locator("#sel-pop #pick-tools").count(), 1)
            gap = max(note["y"] - mark["y"] - mark["height"], mark["y"] - note["y"] - note["height"])
            self.assertLessEqual(gap, 44, "the modes stay by the selection, in its note")
            original = page.locator("#c-quote .q-t").text_content()
            self.assertIn("first read", original)
            self.assertEqual(page.locator("#p1 .sel.pending.quoted").count(), 2)
            if first == start:
                page.keyboard.press("Escape")
                group.wait_for(state="hidden")
        page.locator("#sel-pop textarea").fill("Check these words")
        location = page.locator("#c-loc").inner_text()
        group.locator('[data-pick-mode="area"]').click()
        self.assertTrue(page.locator("#c-quote").is_hidden())
        self.assertEqual(page.locator("#p1 .sel.pending").count(), 1)
        group.locator('[data-pick-mode="inside"]').click()
        self.assertNotEqual(page.locator("#c-quote .q-t").text_content(), original)
        group.locator('[data-pick-mode="text"]').click()
        self.assertEqual(page.locator("#c-quote .q-t").text_content(), original)
        self.assertEqual(page.locator("#c-loc").inner_text(), location)
        self.assertEqual(page.locator("#note").input_value(), "Check these words")
        page.locator('[data-act="pop-save"]').click()
        page.locator(".mark.quoted").first.wait_for()
        self.assertTrue(group.is_hidden())
        page.reload()
        page.wait_for_function("document.querySelectorAll('#p1 .mark.quoted').length === 2", timeout=5000)
        self.assertEqual(page.locator(".mark.quoted button.mark-jump").count(), 1)
        self.assertEqual(page.locator(".pin .q-t").first.text_content(), original)

    def test_rectangle_draft_and_saved_area(self):
        """A drag starting in whitespace stays rectangular. Its clipped text can be revisited after a reload."""
        page = self.view()
        page.set_default_timeout(5000)
        box = page.locator("#p1").bounding_box()
        self.PICK = {"frac": [60 / 612, 75 / 792, 75 / 612, 48 / 792]}
        page.mouse.move(box["x"] + box["width"] * 60 / 612, box["y"] + box["height"] * 75 / 792)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 135 / 612, box["y"] + box["height"] * 123 / 792, steps=6)
        page.mouse.up()
        tools = page.locator("#sel-pop #pick-tools")
        tools.wait_for()
        self.assertEqual(tools.locator("[aria-pressed=true]").get_attribute("aria-label"), "영역")
        self.assertCountEqual(
            tools.locator("button:visible").evaluate_all("buttons => buttons.map(b => b.dataset.pickMode)"),
            ["area", "inside"],
        )
        page.locator("#sel-pop textarea").fill("Check this column")
        tools.locator('[data-pick-mode="inside"]').click()
        quote = page.locator("#c-quote .q-t").text_content()
        self.assertIn("Shore", quote)
        self.assertIn("The tide", quote)
        self.assertNotIn("notes", quote)
        page.reload()
        group = page.locator("#composer .pick-modes")  # a draft that comes back with the page is the panel's
        group.locator('[data-pick-mode="inside"][aria-pressed=true]').wait_for()
        self.assertTrue(group.locator('[data-pick-mode="text"]').is_hidden())
        self.assertEqual(page.locator("#c-quote .q-t").text_content(), quote)
        self.assertEqual(page.locator("#note").input_value(), "Check this column")
        self.assertEqual(page.locator(".sel.pending.quoted").count(), 2)
        group.locator('[data-pick-mode="area"]').click()
        page.locator("#btn-save").click()
        page.locator("#p1 .mark").first.wait_for()
        page.reload()
        page.locator("#p1 .mark").first.wait_for()
        self.assertEqual(page.locator("#p1 .mark").count(), 1)
        self.assertEqual(page.locator("#p1 .mark.quoted").count(), 0)
        self.assertEqual(page.locator(".pin .q-t").count(), 0)

    def reference_page(self, dev=DESKTOP, *, pages=PAGES, lang="ko"):
        """One named and one explicit destination, and an external URL that must stay inert."""
        (self.pages_dir / self.doc.pdf_name).write_bytes(search_pdf(pages, references=True))
        page = self.view(dev, lang=lang)
        page.set_default_timeout(5000)
        page.locator("#p1 .pdf-ref").first.wait_for()
        return page

    def test_a_citation_shows_its_entry_alone_by_the_link_and_its_page_on_request(self):
        """The card shows both lines of the cited entry with white paper all round and nothing of its neighbours,
        whichever scale the manuscript is read at. It stands clear of the link and inside the window, on a phone too, and
        says the same name to a screen reader. The reader can pull it larger, with its lines. [쪽 보기] turns it into the
        page with the entry marked."""
        entries = [
            (72, 409, [("F1", "[1] Previous entry.")]),
            (72, 392, [("F1", "[2] Brown. A long article about tides,")]),
            (94, 377, [("F1", "waves and currents.")]),
            (72, 362, [("F1", "[3] Next entry.")]),
        ]
        read = """(card, link) => {
          const crop = card.querySelector('.ref-crop'), canvas = card.querySelector('canvas'),
            box = card.getBoundingClientRect(), source = link.getBoundingClientRect(),
            {width, height} = canvas, {data} = canvas.getContext('2d').getImageData(0, 0, width, height);
          const lines = [];  // the inked bands: [top, bottom, left, right] in canvas pixels
          for (let y = 0, last = -9; y < height; y++) {
            const inked = [];
            for (let x = 0; x < width; x++) if (data[4 * (y * width + x)] < 200) inked.push(x);
            if (!inked.length) continue;
            if (y - last > 2) lines.push([y, y, width, 0]);
            const line = lines.at(-1);
            line[1] = last = y;
            line[2] = Math.min(line[2], inked[0]);
            line[3] = Math.max(line[3], inked.at(-1));
          }
          return {lines, width, height, shown: canvas.getBoundingClientRect().width,
            whole: crop.scrollWidth <= crop.clientWidth && crop.scrollHeight <= crop.clientHeight,
            inside: box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight,
            clear: box.top >= source.bottom || box.bottom <= source.top,
            name: card.getAttribute('aria-label'), said: card.querySelector('.ref-head span').textContent};
        }"""
        for name, device in {"desktop": DESKTOP, **PHONES}.items():
            with self.subTest(size=name):
                page = self.reference_page(device, pages=[PAGES[0], entries, PAGES[2]])
                for scale in (1, 1.5):
                    page.evaluate("k => zoomTo(PAGE_SCALE * k)", scale)
                    settle(page)
                    link = page.locator("#p1 .pdf-ref").first
                    link.scroll_into_view_if_needed()
                    link.focus()
                    settle(page)  # a scroll that is still to be told closes a preview
                    page.keyboard.press("Enter")
                    card = page.locator(".ref-preview.ref-card")
                    card.wait_for()
                    got = card.evaluate(read, link.element_handle())
                    self.assertEqual(len(got["lines"]), 2, got)
                    first, second = got["lines"]
                    # The entry's second line is set in by 22 of the first one's 174 points.
                    self.assertAlmostEqual((second[2] - first[2]) / (first[3] - first[2]), 22 / 174, delta=0.02)
                    self.assertGreater(min(first[0], first[2]), 0, got)
                    self.assertLess(first[3], got["width"] - 1, got)
                    self.assertLess(second[1], got["height"] - 1, got)
                    self.assertTrue(got["whole"] and got["inside"] and got["clear"], got)
                    self.assertEqual([got["name"], got["said"]], ["참고문헌 [2] · 2쪽"] * 2)
                    card.locator(".ref-head").focus()
                    for _ in range(3):
                        page.keyboard.press("Shift+ArrowDown")
                    settle(page)
                    larger = card.evaluate(read, link.element_handle())
                    self.assertGreater(larger["shown"], 1.3 * got["shown"])
                    self.assertTrue(larger["inside"], larger)
                    card.get_by_role("button", name="쪽 보기").click()
                    page.locator(".ref-preview:not(.ref-card) .ref-highlight").first.wait_for()
                    self.assertEqual(page.locator(".ref-preview").count(), 1)
                    page.keyboard.press("Escape")
                    page.locator(".ref-preview").wait_for(state="detached")
                    page.evaluate("k => zoomTo(PAGE_SCALE / k)", scale)

    def test_reference_marks_only_the_cited_entry_at_every_scale(self):
        """TeX and Typst links can land near the previous baseline. Follow the hanging indent in one column."""
        named = [
            (72, 409, [("F1", "[1] Previous entry.")]),
            (72, 392, [("F1", "[2] Brown. A long article about tides,")]),
            (94, 377, [("F1", "waves and currents.")]),
            (72, 362, [("F1", "[3] Next entry.")]),
            (320, 392, [("F1", "[4] Other column.")]),
            (342, 377, [("F1", "Other continuation.")]),
        ]
        direct = [
            (72, 705, [("F1", "Bibliography")]),
            (72, 672, [("F1", "[8]")]),
            (94, 672, [("F1", "Chen. A second article.")]),
            (72, 654, [("F1", "[9] Following entry.")]),
        ]
        page = self.reference_page(pages=[PAGES[0], named, direct])
        preview = page.locator(".ref-preview")
        links = page.locator("#p1 .pdf-ref")

        def check(rows):
            """Compare the painted regions with the ink in PDF points, independent of zoom and scroll."""
            preview.locator("canvas").wait_for()
            regions = preview.evaluate("""panel => {
              const paper = panel.querySelector("canvas").getBoundingClientRect();
              return [...panel.querySelectorAll(".ref-highlight")].map(mark => {
                const rect = mark.getBoundingClientRect();
                return [612*(rect.left-paper.left)/paper.width, 792*(paper.bottom-rect.bottom)/paper.height,
                        612*(rect.right-paper.left)/paper.width, 792*(paper.bottom-rect.top)/paper.height,
                        getComputedStyle(mark).backgroundColor];
              });
            }""")
            self.assertEqual(len(regions), len(rows))
            for (left, bottom, right, top, color), (start, baseline, end) in zip(regions, rows, strict=True):
                self.assertAlmostEqual(left, start, delta=2)
                self.assertLessEqual(bottom, baseline)
                self.assertGreaterEqual(top, baseline + 7)
                self.assertLess(top - bottom, 15)
                self.assertGreater(right, end)
                self.assertLess(right, 300)
                self.assertNotIn(color, ("transparent", "rgba(0, 0, 0, 0)"))

        links.first.click()
        preview.get_by_role("button", name="쪽 보기").click()
        expected = [(72, 392, 233), (94, 377, 185)]
        check(expected)
        title = "참고문헌 [2] · 2쪽"
        self.assertEqual(preview.locator(".ref-head span").inner_text(), title)
        self.assertEqual(preview.get_attribute("aria-label"), title)
        self.assertEqual(preview.locator(".ref-body").get_attribute("aria-label"), title)
        preview.locator("button").first.click()
        check(expected)
        preview.locator(".ref-expand").click()
        check(expected)
        page.keyboard.press("Escape")
        links.last.focus()
        page.keyboard.press("Enter")
        preview.get_by_role("button", name="쪽 보기").click()
        check([(72, 672, 200)])
        self.assertEqual(preview.locator(".ref-head span").inner_text(), "참고문헌 [8] · 3쪽")

    def test_reference_title_uses_only_the_printed_bracket_number(self):
        """English touch previews name the entry and page, with no inferred number for an author-year citation."""
        author = [(72, 392, [("F1", "Brown, A. (2020). A first article.")])]
        numbered = [
            (72, 672, [("F1", "[5] Brown, A. (2025). A recent article.")]),
            (72, 654, [("F1", "[6] Next entry.")]),
        ]
        page = self.reference_page(PHONES["phone 320x720"], pages=[PAGES[0], author, numbered], lang="en")
        links = page.locator("#p1 .pdf-ref")
        preview = page.locator(".ref-preview")
        links.last.tap()
        preview.locator("canvas").wait_for()
        title = "Reference [5] · p. 3"
        self.assertEqual(preview.locator(".ref-head span").inner_text(), title)
        self.assertEqual(page.get_by_role("complementary", name=title, exact=True).count(), 1)
        preview.get_by_role("button", name="Show page").tap()
        preview.get_by_role("region", name=title, exact=True).wait_for()
        self.assertEqual(page.get_by_role("complementary", name=title, exact=True).count(), 1)
        preview.locator("button").last.tap()
        # The neighbouring link is within the manuscript's double-tap zoom radius on this phone.
        links.first.focus()
        page.keyboard.press("Enter")
        page.locator(".ref-card .ref-crop canvas").wait_for()  # the entry was found: a card, not the plain page
        self.assertEqual(preview.locator(".ref-head span").inner_text(), "Reference preview · p. 2")

    def test_a_citation_opened_with_the_keyboard_takes_the_focus_and_gives_it_back(self):
        """Enter on a citation moves the focus into its card, [쪽 보기] into the whole page, and Esc back to the link. A mouse
        press leaves the focus where the reader has it."""
        entries = [(72, 392, [("F1", "[2] Brown. A long article.")]), (72, 377, [("F1", "[3] Next entry.")])]
        page = self.reference_page(pages=[PAGES[0], entries, *PAGES[2:]])
        link = page.locator("#p1 .pdf-ref").first
        link.focus()
        page.keyboard.press("Enter")
        page.locator(".ref-card .ref-crop canvas").wait_for()
        inside = "sel => !!document.activeElement.closest(sel)"
        self.assertTrue(page.evaluate(inside, ".ref-card"))
        self.assertEqual(page.evaluate("document.activeElement.getAttribute('aria-label')"), "참고문헌 [2] · 2쪽")
        for _ in range(2):  # back over [닫기]
            page.keyboard.press("Shift+Tab")
        self.assertEqual(page.evaluate("document.activeElement.textContent"), "쪽 보기")
        page.keyboard.press("Enter")
        page.locator(".ref-preview:not(.ref-card) .ref-highlight").first.wait_for()
        self.assertTrue(page.evaluate(inside, ".ref-preview .ref-body"))
        page.keyboard.press("Escape")
        page.locator(".ref-preview").wait_for(state="detached")
        self.assertTrue(link.evaluate("e => e === document.activeElement"))
        page.mouse.click(5, 5)
        link.click()
        page.locator(".ref-card .ref-crop canvas").wait_for()
        self.assertFalse(page.evaluate(inside, ".ref-card"))

    def test_a_zoom_that_scrolls_nothing_closes_the_card_whose_link_it_moved(self):
        """A page that fits in the area scrolls nowhere as it is zoomed, and its link moves all the same: the card closes as
        it does at a scroll, and a focus it held is the link's again. The scale set once more to what it is - a redraw -
        moves no link and leaves the card."""
        entries = [(72, 392, [("F1", "[2] Brown. A long article.")]), (72, 377, [("F1", "[3] Next entry.")])]
        page = self.reference_page(pages=[PAGES[0], entries, *PAGES[2:]])
        page.evaluate("()=>{setScale(1.3,false);document.querySelector('#left').scrollTop=0;}")
        settle(page)
        link = page.locator("#p1 .pdf-ref").first
        link.focus()
        page.keyboard.press("Enter")
        card = page.locator(".ref-card .ref-crop canvas")
        card.wait_for()
        page.evaluate("()=>setScale(PAGE_SCALE,false)")
        settle(page)
        self.assertEqual(card.count(), 1)
        self.assertTrue(page.evaluate("()=>!!document.activeElement.closest('.ref-card')"))
        page.keyboard.press("Control+-")
        settle(page)
        self.assertEqual(page.evaluate("document.querySelector('#left').scrollTop"), 0)
        self.assertEqual(page.locator(".ref-preview").count(), 0)
        self.assertTrue(link.evaluate("e => e === document.activeElement"))
        page.mouse.click(5, 5)
        page.evaluate("()=>{setScale(1.3,false);document.querySelector('#left').scrollTop=0;}")
        settle(page)
        link.click()  # a press leaves the focus where it was, and so does the zoom that closes its card
        card.wait_for()
        held = page.evaluate("document.activeElement.tagName + '.' + document.activeElement.className")
        page.keyboard.press("Control+-")
        settle(page)
        self.assertEqual(page.locator(".ref-preview").count(), 0)
        self.assertEqual(page.evaluate("document.activeElement.tagName + '.' + document.activeElement.className"), held)

    def test_enter_on_a_citation_whose_card_a_hover_opened_moves_the_focus_into_it(self):
        """The card already shown for the pointer is kept by Enter, and the focus goes into it as for one Enter opened. A
        press that keeps it leaves the focus where it was."""
        entries = [(72, 392, [("F1", "[2] Brown. A long article.")]), (72, 377, [("F1", "[3] Next entry.")])]
        page = self.reference_page(pages=[PAGES[0], entries, *PAGES[2:]])
        link = page.locator("#p1 .pdf-ref").first
        inside = "() => !!document.activeElement.closest('.ref-card')"
        for keyboard in (False, True):
            with self.subTest(keyboard=keyboard):
                link.hover()
                page.locator(".ref-card .ref-crop canvas").wait_for()
                if keyboard:
                    link.focus()
                    page.keyboard.press("Enter")
                else:
                    link.click()
                self.assertEqual(page.evaluate(inside), keyboard)
                page.keyboard.press("Escape")
                page.locator(".ref-preview").wait_for(state="detached")
                self.assertTrue(link.evaluate("e => e === document.activeElement"))
                page.mouse.move(5, 5)

    def test_reference_direct_links_distinguish_compact_type_from_numbered_notes(self):
        """A 7pt bibliography can put the link above the preceding label. A four-digit quantity is not a year."""
        small = (7 / 12, 0, 0, 7 / 12)
        compact = [
            (72, 684, [("F1", "[1] A. Smith, Journal, 2025.")], small),
            (72, 675, [("F1", "[2] B. Chen, Journal, 2023.")], small),
            (72, 666, [("F1", "[3] G. Brown, Journal, 2024.")], small),
        ]
        notes = [
            (72, 672, [("F1", "[2] Hourly demand must stay under 1500 kW.")]),
            (72, 380, [("F1", "[1] Elsewhere.")]),
        ]
        for rows, title, count in [(compact, "참고문헌 [2] · 3쪽", 1), (notes, "참조 미리보기 · 3쪽", 0)]:
            with self.subTest(title=title):
                page = self.reference_page(pages=[*PAGES[:2], rows])
                page.locator("#p1 .pdf-ref").last.click()
                preview = page.locator(".ref-preview")
                preview.locator("canvas").wait_for()
                self.assertEqual(preview.locator(".ref-head span").inner_text(), title)
                self.assertEqual(page.locator(".ref-preview.ref-card").count(), count)
                if count:
                    preview.get_by_role("button", name="쪽 보기").click()
                    page.locator(".ref-preview:not(.ref-card) .ref-highlight").first.wait_for()
                self.assertEqual(preview.locator(".ref-highlight").count(), count)

    def test_reference_preview_stays_on_the_reading_page(self):
        """An unresolved text position or a non-citation keeps the unmarked preview and reading location."""
        page = self.reference_page()
        links = page.locator("#p1 .pdf-ref")
        self.assertEqual(links.count(), 2)
        top = page.locator("#left").evaluate("e=>e.scrollTop")
        links.first.hover()
        preview = page.locator(".ref-preview")
        preview.locator("canvas").wait_for()
        self.assertEqual(preview.locator(".ref-head span").inner_text(), "참조 미리보기 · 2쪽")
        self.assertEqual(preview.locator(".ref-highlight").count(), 0)
        self.assertGreater(preview.locator(".ref-body").evaluate("e=>e.scrollTop"), 80)
        links.last.click()
        page.wait_for_function(
            "document.querySelector('.ref-preview canvas') && document.querySelector('.ref-preview').innerText.includes('3쪽')"
        )
        self.assertEqual(preview.locator(".ref-highlight").count(), 0)
        page.keyboard.press("Escape")
        preview.wait_for(state="hidden")
        self.assertEqual(page.locator("#left").evaluate("e=>e.scrollTop"), top)
        links.first.focus()
        page.keyboard.press("Enter")
        preview.locator("canvas").wait_for()
        page.locator(".ref-preview button").last.click()
        preview.wait_for(state="hidden")
        self.assertEqual(page.locator(".sel.pending").count(), 0)

    def test_reference_hover_leaves_and_click_holds_until_scroll(self):
        """A held preview stays open at twice the preview body's width until the manuscript scrolls."""
        page = self.reference_page()
        link = page.locator("#p1 .pdf-ref").first
        preview = page.locator(".ref-preview")
        link.hover()
        preview.wait_for()
        page.mouse.move(1, 1)
        preview.wait_for(state="hidden")
        link.click()
        preview.wait_for()
        preview.locator("button").first.click()
        self.assertGreater(
            preview.locator("canvas").evaluate("e=>e.offsetWidth/e.closest('.ref-body').clientWidth"), 1.9
        )
        page.locator("#left").evaluate("e=>e.scrollTop+=60")
        preview.wait_for(state="hidden")

    def test_reference_drag_is_still_a_selection(self):
        page = self.reference_page()
        link = page.locator("#p1 .pdf-ref").first
        link.hover()
        page.locator(".ref-preview canvas").wait_for()
        box = link.bounding_box()
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 2, box["y"] + box["height"] / 2, steps=6)
        page.mouse.up()
        page.locator("#sel-pop").wait_for()
        self.assertFalse(page.locator(".ref-preview").is_visible())

    def test_reference_window_uses_the_manuscript_and_keeps_its_place_when_adjusted(self):
        """A wide manuscript leaves room for a readable preview, without covering the link or the sidebars."""
        page = self.reference_page(device(1920, 900, touch=False, dpr=1))
        link = page.locator("#p1 .pdf-ref").first
        link.hover()
        preview = page.locator(".ref-preview")
        preview.locator("canvas").wait_for()
        body = preview.locator(".ref-body")
        pane = page.locator("#left")
        paper = pane.bounding_box()
        original = preview.bounding_box()
        self.assertGreater(original["width"], paper["width"] * 0.75)
        self.assertGreater(original["height"], 410)
        self.assertGreater(original["y"], link.bounding_box()["y"] + link.bounding_box()["height"])
        position = pane.evaluate("e=>e.scrollTop")

        def drag(selector, x, y):
            box = preview.locator(selector).bounding_box()
            left, top = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(left, top)
            page.mouse.down()
            page.mouse.move(left + x, top + y, steps=5)
            page.mouse.up()
            return preview.bounding_box()

        body.evaluate("e=>e.scrollTop=140")
        anchor = "e=>e.scrollTop/e.querySelector('canvas').offsetHeight"
        row = body.evaluate(anchor)
        smaller = drag(".ref-resize", -140, -90)
        for key, delta in (("width", 140), ("height", 90)):
            self.assertAlmostEqual(smaller[key], original[key] - delta, delta=2)
        self.assertAlmostEqual(row, body.evaluate(anchor), delta=0.005)
        moved = drag(".ref-head", 80, -35)
        self.assertAlmostEqual(moved["x"], smaller["x"] + 80, delta=2)
        self.assertAlmostEqual(moved["y"], smaller["y"] - 35, delta=2)
        expand = preview.locator(".ref-expand")
        expand.click()
        large = preview.bounding_box()
        self.assertGreater(large["width"], original["width"])
        self.assertGreater(large["height"], original["height"])
        self.assertGreaterEqual(large["x"], paper["x"])
        self.assertLessEqual(large["x"] + large["width"], paper["x"] + paper["width"])
        expand.click()
        self.assertEqual(preview.bounding_box(), moved)
        head = preview.locator(".ref-head")
        head.focus()
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("Shift+ArrowUp")
        adjusted = preview.bounding_box()
        self.assertAlmostEqual(adjusted["x"], moved["x"] - 16, delta=1)
        self.assertAlmostEqual(adjusted["height"], moved["height"] - 16, delta=1)
        stretched = drag(".ref-resize", 700, 400)
        for key in ("x", "y"):
            self.assertAlmostEqual(stretched[key], adjusted[key], delta=1)
        self.assertLessEqual(stretched["x"] + stretched["width"], paper["x"] + paper["width"])
        self.assertLessEqual(stretched["y"] + stretched["height"], paper["y"] + paper["height"])
        clamped = drag(".ref-head", -900, -500)
        self.assertGreaterEqual(clamped["x"], paper["x"])
        self.assertGreaterEqual(clamped["y"], paper["y"])
        self.assertEqual(position, pane.evaluate("e=>e.scrollTop"))
        self.assertFalse(page.is_visible("#sel-pop"))
        page.keyboard.press("Escape")
        preview.wait_for(state="hidden")

    def test_midpage_reference_uses_the_space_beside_the_link(self):
        page = self.reference_page(device(1920, 900, touch=False, dpr=1))
        link = page.locator("#p1 .pdf-ref").first
        link.evaluate("""el=>{
          const pane=document.getElementById('left').getBoundingClientRect();
          Object.assign(el.style,{position:'fixed',left:(pane.left+pane.width*0.13)+'px',top:'52%'});
        }""")
        link.hover()
        page.wait_for_selector(".ref-preview canvas")
        frame = page.locator(".ref-preview").bounding_box()
        self.assertGreater(frame["x"], link.bounding_box()["x"] + link.bounding_box()["width"])
        self.assertGreater(frame["height"], page.locator("#left").bounding_box()["height"] * 0.83)
        self.assertTrue(
            page.locator(".ref-body").evaluate("e=>e.clientHeight/e.querySelector('canvas').offsetHeight>0.45")
        )

    def test_touch_resize_reference_frame(self):
        page = self.reference_page(PHONES["phone 390x844"])
        page.locator("#p1 .pdf-ref").last.tap()
        panel = page.locator(".ref-preview")
        panel.locator("canvas").wait_for()
        cdp = page.context.new_cdp_session(page)

        def drag(selector, dx, dy):
            box = panel.locator(selector).bounding_box()
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            touch_drag(cdp, touch_line(x, y, x + dx, y + dy, 8))
            return panel.bounding_box()

        opened = panel.bounding_box()
        smaller = drag(".ref-resize", -64, -50)
        self.assertAlmostEqual(smaller["width"], opened["width"] - 64, delta=2)
        self.assertAlmostEqual(smaller["height"], opened["height"] - 50, delta=2)
        moved = drag(".ref-head span", 30, -20)
        self.assertAlmostEqual(moved["x"], smaller["x"] + 30, delta=2)
        self.assertAlmostEqual(moved["y"], smaller["y"] - 20, delta=2)
        self.assertFalse(page.evaluate("!!COMPOSE.current || SIDE_OPEN"))

    def test_reference_touch_opens_and_dismisses_without_a_pick(self):
        page = self.reference_page(PHONES["phone 320x720"])
        page.locator("#p1 .pdf-ref").last.tap()
        page.locator(".ref-preview canvas").wait_for()
        box = page.locator(".ref-preview").bounding_box()
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], 320)
        page.locator(".ref-preview button").last.tap()
        self.assertFalse(page.locator(".ref-preview").is_visible())
        self.assertFalse(page.evaluate("!!COMPOSE.current || SIDE_OPEN"))

    def test_rebuilt_pin_keeps_a_wrapped_quote_after_a_rounded_indent(self):
        """The author's four lines moved to the second column. The 12.0024pt indent rounds to 12pt.
        A pin may recover that wrap, never a jump between columns or a run outside its source box."""
        scale = (1.0002, 0, 0, 1.0002)
        lines = [
            (72, 682, [("F2", "왼쪽단")], scale),
            (332, 652, [("F2", "첫관측값")], scale),
            (320, 637, [("F2", "두번째관측")], scale),
            (320, 622, [("F2", "세번째관측")], scale),
            (320, 607, [("F2", "마지막")], scale),
            (72, 592, [("F2", "다음단")], scale),
        ]
        (self.pages_dir / self.doc.pdf_name).write_bytes(search_pdf([lines, *PAGES[1:]]))
        page = self.view()
        page.evaluate("""async () => {
          const quote = '첫관측값 두번째관측 세번째관측 마지막';
          await dragPage(1).ready;
          for (const [i, text] of [quote, quote, '마지막 다음단', '첫관측값 수정한관측'].entries()) {
            PINS.push({id:201+i,via:'synctex',kind:'paragraph',scope:'para',page:1,lo:5,hi:5,quote:text,
              est:true,pdf_build:'older',frac:[0.1,0.75,0.1,0.05],
              boxes:[{page:1,frac: i===1 ? [0.5,0.15,0.45,0.04] : [0.05,0.1,0.9,0.3]}]});
          }
          marks();
        }""")
        ink = page.locator('#p1 .mark.quoted[data-pin="201"]')
        self.assertEqual(ink.count(), 4)
        self.assertTrue(ink.evaluate_all("els=>els.every(e=>parseFloat(e.style.left)>50)"))
        self.assertEqual(page.locator("#p1 .mark.quoted").count(), 4)
        self.search(page, "첫관측값 두번째관측")
        self.assertEqual(self.count(page), "1/1")

    def test_rebuilt_pin_counts_repetitions_only_in_the_current_source_range(self):
        """A second occurrence elsewhere on the page must not hide the only one in this paragraph."""
        page = self.view()
        page.evaluate("""async () => {
          await dragPage(1).ready;
          for (const [i,top,height] of [[0,.21,.04],[1,.12,.13],[2,.075,.04]]) {
            PINS.push({id:401+i,via:'synctex',kind:'paragraph',scope:'para',page:1,lo:5,hi:5,quote:'tide',
              est:true,pdf_build:'older',frac:[.1,.12,.08,.02],boxes:[{page:1,frac:[.08,top,.8,height]}]});
          }
          marks();
        }""")
        ink = page.locator('.mark.quoted[data-pin="401"]')
        self.assertEqual(ink.count(), 1)
        self.assertGreater(ink.evaluate("e=>parseFloat(e.style.top)"), 21)
        self.assertEqual(page.locator(".mark.quoted").count(), 1)

    def test_rebuilt_pin_keeps_only_an_attached_last_line_at_the_lower_edge(self):
        """The first line is inside. The end of a unique wrap may overhang by a glyph, never a separate hit."""
        page = self.view()
        page.locator("#p3").scroll_into_view_if_needed()
        page.locator("#p3.drawn").wait_for()
        page.evaluate("""async () => {
          const pg=await dragPage(3).ready;
          const quote='breakwater shelters';
          const [first,last]=searchFind(pg.flow,searchPattern(quote))[0].map(run=>searchPieceBox(pg,run));
          const edge=last[1]-last[3]*.15;
          const right=first[0]+first[2]+.01;
          for(const [i,text,left,bottom] of [[0,quote,.1,edge],[1,'shelters',.1,edge],
              [2,quote,.1,last[1]-last[3]],[3,quote,first[0]-.01,edge]]) {
            PINS.push({id:501+i,via:'synctex',kind:'paragraph',scope:'para',page:3,lo:7,hi:7,quote:text,
              est:true,pdf_build:'older',frac:[.1,.7,.08,.02],boxes:[{page:3,frac:[left,.11,right-left,bottom-.11]}]});
          }
          marks();
        }""")
        self.assertEqual(page.locator('.mark.quoted[data-pin="501"]').count(), 2)
        self.assertEqual(page.locator("#p3 .mark.quoted").count(), 2)

    def test_rebuilt_pin_needs_one_match_inside_its_current_boxes(self):
        """The new page contains one matching heading, a repeated word and a unique phrase outside these lines.
        No old rectangle is reused, and a quote read must not change the search results."""
        page = self.view()
        page.evaluate("""() => {
          for (const [i,quote] of ['station notes','tide','a quiet dawn'].entries()) {
            PINS.push({id:101+i,via:'synctex',kind:'paragraph',scope:'para',page:1,lo:5,hi:5,quote,
              est:true,pdf_build:'older',frac:[0.5,0.75,0.1,0.05],boxes:[{page:1,frac:[0.1,0.08,0.75,0.08]}]});
          }
          marks();
        }""")
        match = page.locator('.mark.quoted[data-pin="101"]')
        match.wait_for(state="attached", timeout=5000)
        self.assertLess(match.evaluate("e=>parseFloat(e.style.width)"), 20)
        self.assertEqual(page.locator(".mark.quoted").count(), 1)
        self.assertEqual(page.locator(".mark.est").count(), 3)
        self.search(page, "tide")
        self.assertEqual(self.count(page), "1/7")

    def test_latin_hits_are_counted_across_pages_whatever_their_case(self):
        """'tide' is on page 1 three times, page 2 once and page 3 three times - 'Tide' and 'TIDE' included: 1/7, the
        first one current and announced with its page, the pages near the view carry one box a hit, and stepping
        through them all names pages 1, 1, 1, 2, 3, 3, 3."""
        page = self.view()
        self.search(page, "tide")
        self.assertEqual(self.count(page), "1/7")
        self.assertEqual(self.said(page), "7개 중 1번째 · 1쪽")
        drawn = self.hits(page)
        self.assertEqual([h["page"] for h in drawn if h["page"] == 1], [1, 1, 1])
        self.assertEqual([h["cur"] for h in drawn if h["page"] == 1], [True, False, False])
        self.assertEqual(self.walk(page), [1, 1, 1, 2, 3, 3, 3])

    def test_a_hit_box_lies_on_its_words(self):
        """The first 'tide' of page 1's second line: it starts 24pt after the line's left edge at x=72pt ('The ' in
        12pt Helvetica) and is 19pt wide, and its box holds the baseline at y=676pt with the letters above it."""
        page = self.view()
        self.search(page, "tide")
        x, y, w, h = self.hits(page)[0]["box"]
        self.assertAlmostEqual(x, 96 / 612, delta=0.012)
        self.assertAlmostEqual(w, 19.3 / 612, delta=0.012)
        base = (792 - 676) / 792
        self.assertLess(y, base - 0.6 * 12 / 792)  # reaches above the x-height
        self.assertGreater(y, base - 1.3 * 12 / 792)  # and not into the line above
        self.assertGreaterEqual(y + h, base - 0.001)
        self.assertLess(y + h, base + 0.5 * 12 / 792)

    def test_hangul_is_found_composed_or_as_jamo_and_latin_with_a_combining_accent(self):
        """'조류' is on page 1 twice and page 2 once; '한낮' and 'résumé' are stored decomposed in the PDF and found by
        the composed text a person types."""
        page = self.view()
        self.search(page, "조류")
        self.assertEqual(self.count(page), "1/3")
        self.assertEqual(self.walk(page), [1, 1, 2])
        self.search(page, "한낮")
        self.assertEqual(self.count(page), "1/1")
        self.search(page, "résumé")
        self.assertEqual(self.count(page), "1/1")
        box = self.hits(page)[0]["box"]
        self.assertGreater(box[2], 5 * 12 / 612)  # all six letters and their accents, one em each

    def test_a_query_spans_the_text_items_of_a_line_and_runs_of_spaces(self):
        """'tide 조류 height' crosses three text items of one line and is one hit with one box over all three; runs of
        spaces in the PDF match one space in the query."""
        page = self.view()
        self.search(page, "Tide 조류 height")
        self.assertEqual(self.count(page), "1/1")
        (hit,) = self.hits(page)
        self.assertAlmostEqual(hit["box"][0], 72 / 612, delta=0.004)
        self.assertGreater(hit["box"][2], 80 / 612)
        self.search(page, "wind speed 4.1")
        self.assertEqual(self.count(page), "1/1")

    def test_ragged_lines_far_apart_are_not_joined(self):
        """The three-page fixture's lines are ragged and 24pt apart - twice their font size, not one line pitch: no query
        crosses them ('first reading', 'observation' over 'ob-' / 'servation', '바뀌고'), while each word is found."""
        page = self.view()
        for query, words in (("first reading", "reading"), ("observation", "servation"), ("바뀌고", "바뀌")):
            with self.subTest(query=query):
                self.search(page, query)
                self.assertEqual(self.count(page), "0/0")
                self.search(page, words)
                self.assertNotEqual(self.count(page), "0/0")

    def test_a_page_break_is_not_crossed(self):
        """'harbour master' ends page 1 and begins page 2: not found - 0/0, no box, the arrows off, and the screen
        reader is told there is no result."""
        page = self.view()
        self.search(page, "harbour master")
        self.assertEqual(self.count(page), "0/0")
        self.assertEqual(self.hits(page), [])
        self.assertTrue(page.is_disabled("#search-next") and page.is_disabled("#search-prev"))
        self.assertEqual(self.said(page), "결과 없음")

    def test_enter_goes_on_shift_enter_goes_back_and_both_wrap(self):
        """From 1/7: Enter twice is 3/7, Shift+Enter three times wraps to 7/7 on page 3, Enter wraps to 1/7 on page 1;
        each time the current hit shows in the PDF area. The arrows do the same, and one hit is current."""
        page = self.view()
        self.search(page, "tide")
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
        self.assertEqual(self.count(page), "3/7")
        for _ in range(3):
            page.keyboard.press("Shift+Enter")
        settle(page)
        self.assertEqual(self.count(page), "7/7")
        cur = self.current(page)
        self.assertEqual((cur["page"], [b["shows"] for b in cur["boxes"]]), (3, [True]))
        page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(self.count(page), "1/7")
        cur = self.current(page)
        self.assertEqual((cur["page"], [b["shows"] for b in cur["boxes"]]), (1, [True]))
        page.click("#search-prev")
        self.assertEqual(self.count(page), "7/7")
        page.click("#search-next")
        self.assertEqual(self.count(page), "1/7")
        self.assertEqual(len(self.current(page)["boxes"]), 1)

    def test_a_hit_over_two_lines_is_shown_whole(self):
        """'breakwater shelters' lies on two lines near the top of page 3. Scrolled so that its first line sits just above
        the foot of the PDF area and its second line below it (checked), searching for it scrolls until both lines show
        - not only the first."""
        page = self.view()
        line = "y => {const g = document.getElementById('p3'), r = g.getBoundingClientRect(); return r.top + g.clientTop + (792 - y) / 792 * g.clientHeight;}"
        page.evaluate(
            "line => {const L = document.querySelector('#left'), a = popoverFreeArea(), at = eval(line); L.scrollTop += at(676 - 3) - (popoverFreeArea().bottom - 14);}",
            line,
        )
        settle(page)
        where = page.evaluate(
            "line => {const at = eval(line); return [at(676 - 3), at(661 - 3), popoverFreeArea().bottom];}", line
        )
        self.assertLess(where[0], where[2] - 8)  # the first line shows ...
        self.assertGreater(where[1], where[2])  # ... and the second does not
        self.search(page, "breakwater shelters")
        cur = self.current(page)
        self.assertEqual((cur["page"], [b["shows"] for b in cur["boxes"]]), (3, [True, True]))

    def test_the_first_hit_is_the_first_one_from_the_page_on_screen(self):
        """Scrolled to page 3, 'tide' starts at its first hit there: 5/7."""
        page = self.view()
        page.evaluate("document.getElementById('p3').scrollIntoView()")
        settle(page)
        self.search(page, "tide")
        self.assertEqual(self.count(page), "5/7")
        self.assertEqual(self.current(page)["page"], 3)

    def test_a_hit_off_to_the_side_of_a_zoomed_page_is_brought_into_view(self):
        """Zoomed in six steps and scrolled to its left edge, the page has 'lighthouse' - at the right edge of page 2 -
        off the PDF area's right side: searching for it scrolls it into view sideways, its box showing whole."""
        page = self.view()
        for _ in range(6):
            page.click("#btn-zoom-in")
        settle(page)
        page.evaluate("document.querySelector('#left').scrollLeft=0")
        settle(page)
        off = page.evaluate(
            "(()=>{const L=document.querySelector('#left'),l=L.getBoundingClientRect(),g=document.getElementById('p2').getBoundingClientRect();"
            "return [g.left+g.width*444/612,l.left+L.clientLeft+L.clientWidth];})()"
        )
        self.assertGreater(off[0], off[1])  # the word's first letters start past the area's right edge
        self.search(page, "lighthouse")
        self.assertEqual(self.count(page), "1/1")
        cur = self.current(page)
        self.assertEqual((cur["page"], [b["shows"] for b in cur["boxes"]]), (2, [True]))
        self.assertGreater(page.evaluate("document.querySelector('#left').scrollLeft"), 0)

    def test_no_text_is_read_while_a_page_is_being_drawn(self):
        """While a page is being drawn no page's text is asked for and the count says it is not final ('…'); once the
        drawing is done the pages are read and the count ends at 1/7.

        No outcome on screen tells a reader that waits from one that has not started, so this reads the page's own
        state: VECTOR_PDF.pumping (set here as the drawing loop sets it) and the requests PDF.js gets for text (TEXT_GATE).
        The 400ms is a bounded wait for something that must not happen: reading the three pages takes a few ms."""
        page = self.view()
        gate_text(page)
        page.evaluate("window.__text.all(); VECTOR_PDF.pumping=true")
        page.click("#search-q")
        page.keyboard.type("tide")
        page.wait_for_function(COUNTING)
        page.wait_for_timeout(400)
        self.assertEqual(page.evaluate("window.__text.asked"), [])
        self.assertEqual(self.count(page), "0/0…")
        page.evaluate("VECTOR_PDF.pumping=false")
        page.wait_for_function(COUNTED, timeout=8000)
        self.assertEqual(self.count(page), "1/7")
        self.assertEqual(sorted(page.evaluate("window.__text.asked")), [1, 2, 3])

    def test_the_text_is_read_once_a_build(self):
        """A second query asks PDF.js for no page's text again: the text of the build on screen is kept. (The cache
        has no outcome on screen; this counts the requests PDF.js gets, TEXT_GATE.)"""
        page = self.view()
        gate_text(page)
        page.evaluate("window.__text.all()")
        self.search(page, "tide")
        self.assertEqual(sorted(page.evaluate("window.__text.asked")), [1, 2, 3])
        self.search(page, "조류")
        self.assertEqual(self.count(page), "1/3")
        self.assertEqual(len(page.evaluate("window.__text.asked")), 3)

    def test_the_count_grows_page_by_page_and_is_announced_only_when_final(self):
        """With page 1 read and pages 2 and 3 still to come the count shows its hits and an ellipsis and the screen
        reader has been told nothing; with every page read the count is final and is announced once."""
        page = self.view()
        gate_text(page)
        page.click("#search-q")
        page.keyboard.type("tide")
        page.wait_for_function("window.__text.held.has(1)")
        page.evaluate("window.__text.open(1)")
        page.wait_for_function("document.querySelector('#search-count').textContent==='1/3…'")
        self.assertEqual(self.said(page), "")
        self.assertEqual(len([h for h in self.hits(page) if h["page"] == 1]), 3)
        page.evaluate("window.__text.all()")
        page.wait_for_function(COUNTED, timeout=8000)
        self.assertEqual((self.count(page), self.said(page)), ("1/7", "7개 중 1번째 · 1쪽"))

    def test_a_page_whose_text_cannot_be_read_is_said_and_read_again_on_the_next_query(self):
        """Page 2's text fails once: the other pages are still read, the count ends with its hits and says in words
        that a page was left out - on screen and to the screen reader - and the next query reads page 2 again and
        counts it."""
        page = self.view()
        gate_text(page)
        page.evaluate("window.__text.all(); window.__text.fail(2)")
        self.search(page, "tide", final="document.querySelector('#search-count').textContent.includes('못 읽은 쪽')")
        self.assertEqual(self.count(page), "1/6 · 못 읽은 쪽 1")
        self.assertEqual(self.said(page), "6개 중 1번째 · 1쪽 · 못 읽은 쪽 1")
        self.assertEqual(sorted(page.evaluate("window.__text.asked")), [1, 2, 3])
        self.search(page, "tides")
        self.assertEqual(self.count(page), "0/0")
        self.search(page, "tide")
        self.assertEqual(self.count(page), "1/7")
        self.assertEqual(page.evaluate("window.__text.asked.filter(n=>n===2).length"), 2)


def words_at(y, *words):
    """One line of a search_pdf page: each word drawn by itself at its own x, as a justified line places them."""
    return [(x, y, [("F1", word)]) for x, word in words]


# Two paragraphs: the first ends in a short line, the second starts with an indent. The spaces after the first line's
# sentences are twice its others, so an even share of the line puts "We will fill it." left of where it is.
FIRST_LINE = (
    *((72, "It"), (82, "is"), (94, "so."), (117, "It"), (127, "is."), (146, "So"), (164, "it"), (173, "is.")),
    *((192, "We"), (213, "will"), (233, "fill"), (247, "it.")),
    *((263, "Moss"), (295, "grows"), (330, "on"), (346, "the"), (366, "north"), (396, "wall")),
)
PARAGRAPH_LINES = (
    *words_at(652, *FIRST_LINE),
    *words_at(637, (72, "and"), (95, "stays.")),
    *words_at(622, (90, "Then"), (121, "the"), (142, "wind"), (171, "turns")),
    *words_at(607, (72, "and"), (95, "the"), (115, "tide"), (138, "falls.")),
)


class DraggedLetters(SearchBase):
    """Drags with the mouse over a real PDF, and the quote and the lines each one asks the server for."""

    def route(self, route):
        """The lookup answers with the rectangle it was asked for, as the server does."""
        if "/api/pick" in route.request.url and route.request.method == "POST":
            asked = route.request.post_data_json
            (left, right), (top, bottom) = (sorted((asked[a + "0"], asked[a + "1"])) for a in "xy")
            self.PICK = {"frac": [left / 612, top / 792, (right - left) / 612, (bottom - top) / 792]}
        return super().route(route)

    def paper(self, lines=PARAGRAPH_LINES):
        """The viewer with these lines as its first page."""
        (self.pages_dir / self.doc.pdf_name).write_bytes(search_pdf([list(lines), *PAGES[1:]]))
        page = self.view()
        page.set_default_timeout(5000)
        return page

    def drag(self, page, start, end):
        """Drags from one PDF point to another (from the page's top left): the lookup it asked the server for."""
        box = page.locator("#p1").bounding_box()
        points = [(box["x"] + box["width"] * x / 612, box["y"] + box["height"] * y / 792) for x, y in (start, end)]
        page.evaluate("() => dragPage(1).settled.then(() => {})")
        page.mouse.move(*points[0])
        page.mouse.down()
        page.mouse.move(*points[1], steps=12)
        with page.expect_request("**/api/pick*") as request:
            page.mouse.up()
        until(page, "!!COMPOSE.current && !COMPOSE.picking")
        return request.value.post_data_json

    def test_one_sentence_is_quoted_without_a_neighbours_letter(self):
        """From the W of "We" to the period of "it.", in both directions."""
        first, last = (201, 136), (255, 136.2)
        for start, end in ((first, last), (last, first)):
            with self.subTest(start=start):
                page = self.paper()
                self.drag(page, start, end)
                self.assertEqual(page.evaluate("COMPOSE.current.quote"), "We will fill it.")

    def test_letters_in_one_piece_are_read_in_a_font_made_of_bitmaps(self):
        """A TeX without the outlines of its T1 fonts prints "fi", "ffi" and the like by their places in the font, which
        a PDF then holds as control characters: "first" was found nowhere, and a quote had holes."""
        line = b"The \x1crst o\x1ece has an e\x1ecient \x1dow."
        (self.pages_dir / self.doc.pdf_name).write_bytes(bitmap_font_pdf([(72, 700, line)]))
        page = self.view()
        page.set_default_timeout(5000)
        for text in ("first", "efficient flow", "office"):
            with self.subTest(text=text):
                self.search(page, text)
                self.assertEqual(self.count(page), "1/1")
        page.keyboard.press("Escape")
        left = 72 + 6 * line.index(b"\x1e") - 6  # the o of "office", then its last letter
        self.drag(page, (left + 2, 792 - 703), (left + 6 * 4 - 2, 792 - 702.8))
        self.assertEqual(page.evaluate("COMPOSE.current.quote"), "office")

    def test_one_drag_over_two_paragraphs_asks_for_both(self):
        """The drag ends in the second paragraph's last line: the lines looked up and the quote reach it."""
        page = self.paper()
        asked = self.drag(page, (73, 136), (161, 181))
        self.assertGreater(max(asked["y0"], asked["y1"]), 172)
        self.assertEqual(
            page.evaluate("COMPOSE.current.quote"),
            "It is so. It is. So it is. We will fill it. Moss grows on the north wall and stays. "
            "Then the wind turns and the tide falls.",
        )

    def test_the_text_beside_a_figure_of_hundreds_of_labels_is_quoted(self):
        """The page holds a plot of 600 labels under its paragraphs. A drag over the text above follows it as on any other
        page."""
        labels = [(72 + 22 * (k % 20), 510 - 15 * (k // 20), [("F1", str(k % 10))]) for k in range(600)]
        page = self.paper([*PARAGRAPH_LINES, *labels])
        self.drag(page, (201, 136), (255, 136.2))
        self.assertGreater(page.evaluate("dragPage(1).page.lines.length"), 600)
        self.assertEqual(page.evaluate("COMPOSE.current.quote"), "We will fill it.")

    def test_late_glyphs_replace_the_estimate_and_keep_older_quotes(self):
        """A page whose drawing is slow to read answers with estimated letters, then with the drawn ones. A pin saved
        with an estimated quote still has its letters marked, not its rectangle."""
        page = self.paper()
        early, estimate, late, current, quote = page.evaluate("""async () => {
          const doc = VECTOR_PDF.doc, get = doc.getPage.bind(doc);
          let release;
          const gate = new Promise(resolve => { release = resolve; });
          doc.getPage = async number => {
            const page = await get(number);
            return new Proxy(page, {get(target, name) {
              if (name === 'getOperatorList') return async () => { await gate; return target.getOperatorList(); };
              const value = target[name];
              return typeof value === 'function' ? value.bind(target) : value;
            }});
          };
          const early = await dragPage(1).ready;
          const frac = [201/612, 136/792, 54/612, .2/792];
          const estimate = passageChoices(early, frac, true).text.quote;
          release();
          const late = await dragPage(1).settled;
          PINS.push({id: 301, via: 'synctex', kind: 'paragraph', scope: 'para', page: 1, lo: 5, hi: 5, quote: estimate,
                     pdf_build: META.pages_build, frac, boxes: []});
          marks();
          return [!!early.edges, estimate, !!late.edges, dragPage(1).page === late,
                  passageChoices(late, frac, true).text.quote];
        }""")
        self.assertEqual((early, late, current, quote), (False, True, True, "We will fill it."))
        self.assertNotEqual(estimate, quote)
        self.assertEqual(page.locator('.mark.quoted[data-pin="301"]').count(), 1)


class SearchKeys(SearchBase):
    """The shortcut, Esc, the focus and what typing in the field leaves alone."""

    @staticmethod
    def watch_keys(page):
        """Record, for each keydown that reaches the window, whether the viewer prevented its default."""
        page.evaluate("window.__kd=[]; addEventListener('keydown',e=>window.__kd.push([e.key,e.defaultPrevented]))")

    @staticmethod
    def focus_id(page):
        """The id of the element that has the focus ('' for the body)."""
        return page.evaluate("document.activeElement===document.body?'':document.activeElement.id")

    def test_native_platform_shortcut_focuses_search_and_escape_restores_focus(self):
        """The real host platform advertises its native find key and accepts it without a platform override."""
        page = self.view()
        platform = page.evaluate("navigator.platform")
        self.assertEqual("Mac" in platform, sys.platform == "darwin", platform)
        self.watch_keys(page)
        page.focus("#btn-fit")
        search_shortcut(page)
        self.assertEqual(self.focus_id(page), "search-q")
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", True]])
        self.assertEqual(page.text_content("#search-hint"), "⌘F" if sys.platform == "darwin" else "Ctrl F")
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED)
        self.assertEqual(self.count(page), "1/7")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual((self.focus_id(page), page.input_value("#search-q")), ("btn-fit", ""))

    def test_ctrl_f_focuses_the_field_and_a_second_one_is_the_browsers(self):
        """Outside Apple platforms Ctrl+F from another control focuses the field and is not the browser's; pressed
        again in the field it is left to the browser's own find. The hint names the key."""
        page = self.view(init="Object.defineProperty(navigator,'platform',{get:()=>'Linux x86_64'});")
        self.watch_keys(page)
        page.focus("#btn-fit")
        page.keyboard.press("Control+f")
        self.assertEqual(self.focus_id(page), "search-q")
        page.keyboard.press("Control+f")
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", True], ["f", False]])
        self.assertEqual(page.text_content("#search-hint"), "Ctrl F")

    def test_on_an_apple_platform_the_shortcut_is_command_f(self):
        """With navigator.platform MacIntel, ⌘F focuses the field, Ctrl+F does not, and the hint reads ⌘F."""
        page = self.view(init="Object.defineProperty(navigator,'platform',{get:()=>'MacIntel'});")
        self.watch_keys(page)
        page.keyboard.press("Control+f")
        self.assertNotEqual(self.focus_id(page), "search-q")
        page.keyboard.press("Meta+f")
        self.assertEqual(self.focus_id(page), "search-q")
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", False], ["f", True]])
        self.assertEqual(page.text_content("#search-hint"), "⌘F")

    def test_the_shortcut_follows_the_letter_the_key_types(self):
        """Keydowns as other layouts send them: Dvorak's Ctrl+U (the physical F key) is left to the browser and its
        Ctrl+F (the physical Y key) focuses the field; with a Korean layout's IME on (the key types ㄹ) the physical F
        key focuses it."""
        page = self.view(init="Object.defineProperty(navigator,'platform',{get:()=>'Linux x86_64'});")
        send = "([key,code])=>{const e=new KeyboardEvent('keydown',{key,code,ctrlKey:true,bubbles:true,cancelable:true}); document.activeElement.dispatchEvent(e); return e.defaultPrevented;}"
        for key, code, taken in (("u", "KeyF", False), ("f", "KeyY", True), ("ㄹ", "KeyF", True)):
            with self.subTest(key=key, code=code):
                page.focus("#nav-toc-toggle")
                self.assertEqual(page.evaluate(send, [key, code]), taken)
                self.assertEqual(self.focus_id(page), "search-q" if taken else "nav-toc-toggle")

    def test_under_an_open_dialog_the_shortcut_is_the_browsers(self):
        """With the help open, the native find shortcut is not taken and the focus stays in the dialog."""
        page = self.view()
        page.keyboard.press("?")
        page.wait_for_selector("#help[open]")
        self.watch_keys(page)
        search_shortcut(page)
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", False]])
        self.assertTrue(page.evaluate("document.querySelector('#help').contains(document.activeElement)"))

    def test_esc_clears_the_search_and_gives_the_focus_back(self):
        """Esc in the field empties it, removes every hit box and the count, and returns the focus to the control
        that had it."""
        page = self.view()
        page.focus("#btn-fit")
        search_shortcut(page)
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED)
        self.assertGreater(len(self.hits(page)), 0)
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.hits(page), [])
        self.assertEqual((self.count(page), self.said(page)), ("", ""))
        self.assertEqual(self.focus_id(page), "btn-fit")
        self.assertFalse(page.is_visible("#search-close"))

    def test_esc_returns_to_what_had_the_focus_before_this_visit_to_the_field(self):
        """Find from the page field, type a query, then focus the outline's search and invoke the native shortcut
        again: Esc returns to the outline's field rather than the first visit's page field."""
        page = self.view()
        page.focus("#btn-fit")
        search_shortcut(page)
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED)
        page.click("#outline-search")
        self.assertEqual(page.input_value("#search-q"), "tide")
        search_shortcut(page)
        self.assertEqual(self.focus_id(page), "search-q")
        page.keyboard.press("Escape")
        self.assertEqual(self.focus_id(page), "outline-search")

    def test_esc_goes_to_the_pdf_when_nothing_can_take_the_focus_back(self):
        """The field entered with the mouse (nothing had the focus) and Esc pressed on [이전 결과]: the search closes and
        the focus is on the PDF's scroller - not left in the closed search - so the next Esc is the viewer's again. The
        scroller draws no ring (it is not a stop a person tabs to; a ring round the whole PDF read as the select mode's
        frame), and the next Tab shows the ring where the focus goes."""
        page = self.view()
        page.click("#search-q")
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED)
        page.focus("#search-prev")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.focus_id(page), "left")
        ring = "(e=>{const c=getComputedStyle(e); return [c.outlineStyle,c.outlineWidth,c.boxShadow];})(document.activeElement)"
        self.assertEqual(page.evaluate(ring)[0], "none")
        self.assertEqual(page.evaluate(ring)[2], "none")
        self.watch_keys(page)
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate("window.__kd"), [["Escape", False]])
        page.keyboard.press("Tab")
        self.assertNotEqual(self.focus_id(page), "left")
        self.assertEqual(page.evaluate(ring)[:2], ["solid", "2px"])

    def test_the_close_button_does_what_esc_does(self):
        """[검색 닫기] empties the field, removes the hits and returns the focus."""
        page = self.view()
        page.focus("#btn-fit")
        search_shortcut(page)
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED)
        page.click("#search-close")
        settle(page)
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.hits(page), [])
        self.assertEqual(self.focus_id(page), "btn-fit")

    def test_typing_in_the_field_runs_no_viewer_shortcut(self):
        """'?' typed in the field is a character, not help; Ctrl+= and Ctrl+\\ there neither zoom the page nor fold
        the panel."""
        page = self.view()
        shown = "[document.querySelector('.pg').getBoundingClientRect().width,document.querySelector('#right').getBoundingClientRect().width]"
        before = page.evaluate(shown)
        page.click("#search-q")
        page.keyboard.type("a?")
        page.keyboard.press("Control+=")
        page.keyboard.press("Control+\\")
        settle(page)
        self.assertEqual(page.input_value("#search-q"), "a?")
        self.assertFalse(page.is_visible("#help"))
        self.assertEqual(page.evaluate(shown), before)

    def drag_a_region(self, page):
        """Drag a region on page 1 with the mouse and type a note in the popover by the box."""
        box = page.evaluate(
            "(()=>{const r=document.getElementById('p1').getBoundingClientRect(); return [r.left+r.width*0.2,r.top+r.height*0.4,r.left+r.width*0.5,r.top+r.height*0.45];})()"
        )
        page.mouse.move(box[0], box[1])
        page.mouse.down()
        page.mouse.move(box[2], box[3], steps=4)
        page.mouse.up()
        page.wait_for_selector("#sel-pop:not([hidden])", timeout=8000)
        page.wait_for_function("document.querySelector('#c-loc').textContent.trim()!==''", timeout=8000)
        page.keyboard.type("초안 메모")
        settle(page)

    def test_a_draft_its_selection_and_the_note_popover_survive_a_search(self):
        """With a region picked and a note half written by the box, the native find shortcut, a query, Enter and Esc
        leave the selection on the same lines, its box drawn and the note intact, with focus restored to the popover's
        note."""
        page = self.view()
        self.drag_a_region(page)
        where = page.text_content("#c-loc")
        search_shortcut(page)
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED)
        page.keyboard.press("Enter")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.text_content("#c-loc"), where)
        self.assertEqual(page.locator(".pg .sel").count(), 1)
        self.assertEqual(page.input_value("#note"), "초안 메모")
        self.assertEqual(page.input_value("#sel-pop textarea"), "초안 메모")
        self.assertTrue(page.is_visible("#sel-pop"))
        self.assertTrue(page.evaluate("document.activeElement===document.querySelector('#sel-pop textarea')"))

    def test_esc_with_the_selection_scrolled_away_brings_it_back_with_the_focus_in_its_note(self):
        """The popover's note had the focus, then a hit two pages away scrolled the selection out of view. The note, the
        only one there is, stays at the edge. Esc closes the search, brings the selection back into view and puts the
        focus in the popover's note with the draft as typed - so the next Esc, from where the person was writing, is
        the one that cancels the selection."""
        page = self.view()
        self.drag_a_region(page)
        search_shortcut(page)
        page.keyboard.type("ebb")
        page.wait_for_function(COUNTED)
        settle(page)
        shown = "(e=>e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden')(document.querySelector('#sel-pop'))"
        self.assertTrue(page.evaluate(shown))
        away = "(()=>{const b=document.querySelector('.pg .sel').getBoundingClientRect(),a=popoverFreeArea(); return b.bottom<a.top||b.top>a.bottom;})()"
        self.assertTrue(page.evaluate(away))
        page.keyboard.press("Escape")
        settle(page)
        self.assertTrue(page.evaluate(shown))
        self.assertTrue(page.evaluate("document.activeElement===document.querySelector('#sel-pop textarea')"))
        self.assertEqual(page.input_value("#sel-pop textarea"), "초안 메모")
        self.assertEqual(page.input_value("#note"), "초안 메모")
        box = page.evaluate(
            "(()=>{const b=document.querySelector('.pg .sel').getBoundingClientRect(),a=popoverFreeArea(); return [b.top>=a.top,b.bottom<=a.bottom];})()"
        )
        self.assertEqual(box, [True, True])  # the selection box is on screen with it

    def test_select_mode_stays_on_through_a_search(self):
        """On a tablet with [선택] on, a search opened, typed and closed leaves the mode on and its bar showing."""
        page = self.view(BARS["tablet 1024x768"])
        page.tap("#btn-select")
        page.wait_for_selector("#sel-bar", state="visible")
        self.search(page, "tide")
        page.tap("#search-close")
        settle(page)
        self.assertEqual(page.get_attribute("#btn-select", "aria-pressed"), "true")
        self.assertTrue(page.is_visible("#sel-bar"))


class SearchComposition(SearchBase):
    """Typing Hangul through an input method: the states between keystrokes are not results."""

    def setUp(self):
        """A CDP session per page drives the input method (Input.imeSetComposition, Input.insertText)."""
        super().setUp()
        self.cdp = None

    def ime(self, page, text):
        """The input method shows `text` as the composition in the focused field (not committed)."""
        self.cdp = self.cdp or page.context.new_cdp_session(page)
        self.cdp.send("Input.imeSetComposition", {"text": text, "selectionStart": len(text), "selectionEnd": len(text)})

    def commit(self, page, text):
        """The input method commits `text` in place of the composition."""
        self.cdp.send("Input.insertText", {"text": text})

    def test_a_lone_jamo_being_composed_is_not_searched_and_nothing_is_announced_meanwhile(self):
        """After '조류' (the second of three hits current, announced), composing ㄱ leaves the count, the current hit
        and the announcement as they were; composing on to 기 searches '조류기' (no hit) without a word to the screen
        reader; committing announces the result."""
        page = self.view()
        self.search(page, "조류")
        page.keyboard.press("Enter")
        self.assertEqual((self.count(page), self.said(page)), ("2/3", "3개 중 2번째 · 1쪽"))
        self.ime(page, "ㄱ")
        settle(page)
        self.assertEqual(page.input_value("#search-q"), "조류ㄱ")
        self.assertEqual((self.count(page), self.said(page)), ("2/3", "3개 중 2번째 · 1쪽"))
        self.ime(page, "기")
        page.wait_for_function("document.querySelector('#search-count').textContent==='0/0'")
        self.assertEqual(self.said(page), "3개 중 2번째 · 1쪽")
        self.commit(page, "기")
        page.wait_for_function("document.querySelector('#search-sr').textContent==='결과 없음'")

    def test_a_composition_that_ends_where_it_began_keeps_the_current_hit(self):
        """On the second of the three '조류' hits, a syllable is composed after the query (no hit) and deleted again:
        the current hit is the second again, not the first."""
        page = self.view()
        self.search(page, "조류")
        page.keyboard.press("Enter")
        self.assertEqual(self.count(page), "2/3")
        self.ime(page, "가")
        page.wait_for_function("document.querySelector('#search-count').textContent==='0/0'")
        self.ime(page, "")
        page.wait_for_function(COUNTED + "&&document.querySelector('#search-count').textContent!=='0/0'")
        self.assertEqual(self.count(page), "2/3")

    def test_enter_while_composing_does_not_step(self):
        """The Enter that an input method uses to commit (a keydown marked as composing, or with key code 229) leaves
        the current hit where it is; a plain Enter afterwards steps."""
        page = self.view()
        self.search(page, "tide")
        send = "(o)=>document.querySelector('#search-q').dispatchEvent(new KeyboardEvent('keydown',Object.assign({key:'Enter',bubbles:true,cancelable:true},o)))"
        page.evaluate(send, {"isComposing": True})
        page.evaluate(send, {"keyCode": 229})
        self.assertEqual(self.count(page), "1/7")
        page.keyboard.press("Enter")
        self.assertEqual(self.count(page), "2/7")

    def test_the_enter_that_ends_a_composition_does_not_step(self):
        """'조' typed and '류' composed, then Enter the way ibus-hangul on Linux sends it - the syllable committed first
        (compositionend), then the Enter unmarked (isComposing false), then its keyup (docs/handbook/viewer.md §조합을
        끝내는 키): it only ends the composition, and the current hit stays. The next Enter steps."""
        page = self.view()
        self.search(page, "조")
        self.ime(page, "ㄹ")
        self.ime(page, "류")
        ime_end_with(self.cdp, "Enter", "류")
        page.wait_for_function(COUNTED + "&&document.querySelector('#search-count').textContent!=='0/0'")
        settle(page)
        self.assertEqual((page.input_value("#search-q"), self.count(page)), ("조류", "1/3"))
        page.keyboard.press("Enter")
        self.assertEqual(self.count(page), "2/3")

    def test_the_esc_that_ends_a_composition_leaves_the_search_open_with_its_query(self):
        """The same with Esc: the search stays open with '조류' and its hits - neither the viewer's close nor the
        browser's own clearing of a search field (an Esc's default there) - and the next Esc closes it."""
        page = self.view()
        self.search(page, "조")
        self.ime(page, "ㄹ")
        self.ime(page, "류")
        ime_end_with(self.cdp, "Escape", "류")
        page.wait_for_function(COUNTED + "&&document.querySelector('#search-count').textContent!=='0/0'")
        settle(page)
        self.assertEqual((page.input_value("#search-q"), self.count(page)), ("조류", "1/3"))
        self.assertTrue(page.evaluate("SEARCH.open"))
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual((page.input_value("#search-q"), page.evaluate("SEARCH.open")), ("", False))


class SearchShortcutFocus(SearchBase):
    """The shortcut is taken only when the field takes the focus (docs/handbook/viewer.md §본문 검색 키와 초점): where the
    field's row is hidden for typing it comes back for it; where the field cannot take the focus the key is the browser's;
    the search is never left open without the focus in its field."""

    def long_press(self, page, x, y):
        """A long press on the PDF at (x, y): a region is picked and the composer opens with its location."""
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        page.wait_for_selector("#composer", state="visible", timeout=8000)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_function("document.querySelector('#c-loc').textContent.trim()!==''", timeout=8000)
        settle(page)

    def test_from_the_composers_note_on_a_landscape_phone_the_row_comes_back_for_the_field(self):
        """On a landscape phone (844x390, 908x411, a keyboard attached) a note is being written in the composer, so the
        top row is hidden for typing. The native find shortcut restores the row and focuses search, so typing changes
        the query; Esc closes search and returns focus to the note with the draft intact."""
        for name, dev in (("short 844x390", device(844, 390)), ("short 908x411", device(908, 411))):
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.long_press(page, 200, 200)
                page.focus("#note")
                page.keyboard.type("draft")
                settle(page)
                self.assertFalse(page.is_visible("#doc-nav"))  # hidden while the note is typed in
                search_shortcut(page)
                self.assertEqual(page.evaluate("document.activeElement.id"), "search-q")
                self.assertTrue(page.is_visible("#search-q"))
                page.keyboard.type("tide")
                page.wait_for_function(COUNTED, timeout=8000)
                self.assertEqual((page.input_value("#search-q"), page.input_value("#note")), ("tide", "draft"))
                page.keyboard.press("Escape")
                settle(page)
                self.assertEqual(page.evaluate("document.activeElement.id"), "note")
                self.assertEqual(page.input_value("#note"), "draft")
                self.assertTrue(page.is_visible("#composer"))

    def test_from_the_note_popover_in_a_landscape_mouse_window_the_field_takes_the_typing(self):
        """In an 844x390 mouse window a region is dragged and a note typed in its popover; the native find shortcut
        focuses search for typing, and Esc returns focus to the popover's note with the draft intact."""
        page = self.view(device(844, 390, touch=False))
        box = page.evaluate(
            "(()=>{const r=document.getElementById('p1').getBoundingClientRect(); return [r.left+r.width*0.2,r.top+r.height*0.12,r.left+r.width*0.5,r.top+r.height*0.17];})()"
        )  # inside the 390px-high window
        page.mouse.move(box[0], box[1])
        page.mouse.down()
        page.mouse.move(box[2], box[3], steps=4)
        page.mouse.up()
        page.wait_for_selector("#sel-pop:not([hidden])", timeout=8000)
        page.wait_for_function("document.querySelector('#c-loc').textContent.trim()!==''", timeout=8000)
        page.keyboard.type("draft")
        search_shortcut(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "search-q")
        page.keyboard.type("tide")
        page.wait_for_function(COUNTED, timeout=8000)
        self.assertEqual((page.input_value("#search-q"), page.input_value("#sel-pop textarea")), ("tide", "draft"))
        page.keyboard.press("Escape")
        settle(page)
        self.assertTrue(page.evaluate("document.activeElement===document.querySelector('#sel-pop textarea')"))
        self.assertEqual(page.input_value("#note"), "draft")

    def test_where_the_field_cannot_take_the_focus_the_shortcut_is_the_browsers(self):
        """With the field's row out of the layout (a state where no rule brings it back - here the bar is taken out by a
        style), the native find shortcut is not intercepted - the browser's find - and the search does not open."""
        page = self.view()
        add_test_style(page, "#doc-search{display:none!important}")
        page.focus("#section-page")
        page.evaluate("window.__kd=[]; addEventListener('keydown',e=>window.__kd.push([e.key,e.defaultPrevented]))")
        search_shortcut(page)
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", False]])
        self.assertEqual(
            page.evaluate("[document.body.classList.contains('search-open'),document.activeElement.id]"),
            [False, "section-page"],
        )


class SearchScope(SearchBase):
    """Where the search ends: a new build, the changes view, a PDF that cannot be read."""

    def new_build(self, page, pdf, pages):
        """A new build of the document arrives: `pages` page images and `pdf`, shown as the build poll shows it
        (refreshDoc(): what the poll calls when it finds a new build - the arrival itself has no control to press)."""
        newer = put_build(self.doc, "pages-20260925110000", pdf, pages)
        page.evaluate("refreshDoc()")
        page.wait_for_function("META.pages_build==='%s'&&%s" % (newer.name, PDF_READY), timeout=8000)
        settle(page)

    def test_a_rebuild_clears_the_search(self):
        """A new build of the document on screen removes the query, its hits, the count and the announcement."""
        page = self.view()
        self.search(page, "tide")
        self.new_build(page, search_pdf(), 3)
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.hits(page), [])
        self.assertEqual((self.count(page), self.said(page)), ("", ""))

    def test_the_changes_view_has_no_search_and_ctrl_f_is_the_browsers_there(self):
        """Entering the changes view clears and hides search and leaves the native find shortcut to the browser;
        back in the manuscript the field is visible and empty, with no hit box."""
        page = self.view()
        self.search(page, "tide")
        page.click("#view-revisions")
        page.wait_for_selector("#revision-view", state="visible")
        settle(page)
        self.assertFalse(page.is_visible("#doc-search"))
        page.evaluate("window.__kd=[]; addEventListener('keydown',e=>window.__kd.push([e.key,e.defaultPrevented]))")
        search_shortcut(page)
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", False]])
        page.click("#view-manuscript")
        settle(page)
        self.assertTrue(page.is_visible("#search-q"))
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.hits(page), [])

    def test_a_pdf_that_cannot_be_opened_has_no_search(self):
        """With the build's PDF unreadable the pages show as images ('PNG 보기') and there is no text to search: the
        field is not shown and the native find shortcut is the browser's."""
        (self.pages_dir / self.doc.pdf_name).write_bytes(b"%PDF-1.4\nnot a pdf\n")
        context = self.browser.new_context(**DESKTOP)
        self.addCleanup(context.close)
        watch_idle(context)
        page = context.new_page()
        page.route("**/*", self.route)
        page.goto("http://viewer.test/?lang=ko")
        page.wait_for_function(booted(0), timeout=20000)
        page.wait_for_selector("#vec-chip", state="visible", timeout=20000)
        settle(page)
        self.assertFalse(page.is_visible("#doc-search"))
        page.evaluate("window.__kd=[]; addEventListener('keydown',e=>window.__kd.push([e.key,e.defaultPrevented]))")
        search_shortcut(page)
        self.assertEqual(page.evaluate("window.__kd.filter(k=>k[0]==='f')"), [["f", False]])


def full(x, y, text, width=288):
    """A full line of a paragraph: `text` in F2 (12pt, one em a character) at (x, y), squeezed sideways to `width`pt so
    that it reaches the column's right edge as a justified line does (squeezed, never stretched: its spaces stay within
    one em, so the line is one piece)."""
    assert 12 * len(text) >= width, text
    return (x, y, [("F2", text)], (round(width / (12 * len(text)), 6), 0, 0, 1))


# The break-rule page: the column is x 72-360 (full lines are 288pt wide; nothing on it reaches further), lines 15pt apart
# (1.25 of the 12pt font: one line pitch). What is joined and what is not is stated per query in EDGE_EXPECTED.
EDGE = [
    [
        full(72, 740, "the boats wait and we stand in"),
        full(72, 725, "to the cold water and do not"),
        full(72, 710, "ice the hull while the cat"),
        full(72, 695, "alog lists each little boat for"),
        (72, 680, [("F2", "mat review.")]),
        full(72, 650, "the guide called it a well-"),
        full(72, 635, "known spot on the map from 2009" + EN_DASH),
        full(72, 620, "2010 and then he wrote an e" + chr(0x2010)),
        full(72, 605, "mail to the pier and the sta" + SHY),
        (72, 590, [("F2", "tion five.")]),
        full(72, 560, "관측소의 조류 기록은 여섯 분마다 적는다. 그날 바닷"),
        full(72, 545, "물의 높이를 적은 그 기록의 이름은 tide"),
        (72, 530, [("F2", "조류 표.")]),
        (72, 500, [("F2", "the short line ends")]),  # a paragraph's last line: it stops short of the edge
        full(72, 485, "here and goes on below it"),
        (72, 460, [("F2", "Tables")], (4, 0, 0, 1.5)),  # a heading: 18pt, as wide as the column
        full(72, 442, "tables of the keeper begin here"),
        full(72, 410, "1. the first item of the list"),
        (102, 395, [("F2", "wraps onto a second.")]),  # a list item's hanging indent: 2.5 font sizes in
        full(87, 365, "an indented paragraph starts", 273),  # a paragraph's first line, indented 1.25 font sizes
        (72, 350, [("F2", "here and runs on.")]),
        (240, 320, [("F2", "North cell")]),  # a right-aligned table: one cell a row, each ending on the column's edge
        (276, 305, [("F2", "Harbour")]),
        (90, 275, [("F2", "Station")]),  # a centred table: three cells a row, apart by more than an em
        (200, 275, [("F2", "North")]),
        (290, 275, [("F2", "Gauge")]),
        (84, 260, [("F2", "Harbour")]),
        (206, 260, [("F2", "Tide")]),
        (302, 260, [("F2", "Bay")]),
        (72, 230, [("F2", "Port Office")]),  # a letter head: the date set to the right edge by \\hfill
        (228, 230, [("F2", "12 May 2010")]),
        (72, 215, [("F2", "Pier Road")]),
        full(72, 180, "the gauge reads low at the"),  # two full lines 30pt apart: a looser pitch than one line
        full(72, 150, "ebb and rises with the flood"),
        (520, 100, [("F2", "turned text ends with harbour")], (0, 288 / 348, -1, 0)),  # a block set sideways, its lines
        (535, 100, [("F2", "lights in its column")], (0, 1, -1, 0)),  # running up: a full line and the one after
    ]
]
# What the rule gives on EDGE, query by query, with the reason - counted by hand from the text above, not computed.
EDGE_EXPECTED = [
    ("into", 0, "'in' / 'to' are Latin words at a break: a word space must be typed"),
    ("in to", 1, "the same break with its space typed"),
    ("notice", 0, "'not' / 'ice': a word space between Latin letters"),
    ("not ice", 1, "with the space"),
    ("catalog", 0, "'cat' / 'alog': a word space between Latin letters"),
    ("cat alog", 1, "with the space"),
    ("format", 0, "'for' / 'mat': a word space between Latin letters"),
    ("for mat", 1, "with the space; the second line need not be full"),
    ("well-known", 1, "'well-' / 'known': a line-final hyphen may be typed"),
    ("wellknown", 1, "... or left out"),
    ("2009-2010", 1, "'2009' + en dash / '2010': a dash runs on with no space"),
    ("20092010", 0, "a dash is not a hyphen: it must be typed"),
    ("2009 2010", 0, "nor is it a space"),
    ("e-mail", 1, "'e' + U+2010 / 'mail': a typeset hyphen, typed"),
    ("email", 1, "... or left out"),
    ("station", 1, "'sta' + soft hyphen / 'tion': hyphenated"),
    ("바닷물의", 1, "'바닷' / '물의': Hangul breaks inside a word"),
    ("바닷 물의", 1, "... and a space there is allowed"),
    ("tide조류", 1, "'tide' / '조류': with Hangul on one side the break may be nothing"),
    ("tide 조류", 1, "... or a space"),
    ("ends here", 0, "'the short line ends' does not reach the column's edge: a paragraph's last line"),
    ("tables tables", 0, "the 18pt heading 'Tables' and the 12pt line under it differ in size"),
    (
        "list wraps",
        1,
        "the list item's second line stands at the margin a list's lines stand at (2.5 font sizes in,"
        " \\leftmargini), and a reader reads the item on from its first line",
    ),
    ("starts here", 1, "a paragraph's indented first line (1.25 font sizes) is full; the next starts at the edge"),
    ("cell harbour", 0, "a right-aligned table's rows start mid-column"),
    ("north harbour", 0, "... nor across its rows"),
    ("station north", 0, "a centred table's cells are pieces of one line, apart by more than an em"),
    ("gauge harbour", 0, "... and its rows are never joined"),
    ("bay", 1, "each cell is still found"),
    ("2010 pier road", 0, "the letter head's date is a piece of an \\hfill line ('Port Office ... 12 May 2010')"),
    ("pier road", 1, "the next line itself is found"),
    ("the ebb", 0, "two full lines 30pt apart: more than one line pitch"),
    ("harbour lights", 1, "the sideways block's full line and the one after it, read in their own direction"),
]


class SearchBreakRule(SearchBase):
    """A query crosses a line's end only between consecutive lines of one wrapped paragraph (docs/handbook/viewer.md
    §본문 검색 찾는 규칙), on a page of the cases that are and are not, against counts stated by hand (EDGE_EXPECTED)."""

    def setUp(self):
        """The manuscript's build is the one-page EDGE fixture (the three-page build's other page images go)."""
        super().setUp()
        for extra in ("page-2.png", "page-3.png"):
            (self.pages_dir / extra).unlink()
        put_build(self.doc, build_dir(self.doc).name, search_pdf(EDGE), 1)

    def test_the_count_of_every_case_is_the_stated_one(self):
        """Each case of EDGE_EXPECTED shows its stated count: Latin words glued across a break find nothing, the same
        words with their space find one; hyphens (-, U+2010, soft) may be left out, a dash may not; Hangul breaks are
        optional; a short line, a heading, a hanging indent, tables, an \\hfill line and a loose pitch are never
        crossed; a block set sideways reads in its own direction."""
        page = self.view()
        for query, stated, why in EDGE_EXPECTED:
            with self.subTest(query=query):
                self.search(page, query)
                self.assertEqual(int(self.count(page).split("/")[1]), stated, why)

    def test_a_hit_over_a_break_draws_a_box_on_each_of_its_lines(self):
        """'in to' crosses from the first line's end to the second's start: one hit, counted once, drawn as two boxes -
        the first at the end of the full line, the second at the next line's start one pitch (15pt) lower - both the
        current hit; Enter stays on it."""
        page = self.view()
        self.search(page, "in to")
        self.assertEqual((self.count(page), self.said(page)), ("1/1", "1개 중 1번째 · 1쪽"))
        upper, lower = sorted(self.hits(page), key=lambda h: h["box"][1])
        self.assertTrue(upper["cur"] and lower["cur"])
        self.assertAlmostEqual(lower["box"][1] - upper["box"][1], 15 / 792, delta=0.002)
        self.assertAlmostEqual(lower["box"][0], 72 / 612, delta=0.004)
        self.assertGreater(upper["box"][0], 300 / 612)
        page.keyboard.press("Enter")
        self.assertEqual([h["cur"] for h in self.hits(page)], [True, True])


def banner(x, y, text, width, size=12):
    """A line set across both columns at `size`pt - a paper's title, the caption of a figure spanning the page - its
    glyphs scaled sideways so that the line is `width`pt wide and stays one piece."""
    return (x, y, [("F2", text)], (round(width / (12 * len(text)), 6), 0, 0, round(size / 12, 6)))


# The two-column page: a [twocolumn] paper's first page. The columns are x 72-290 and x 322-540 with a 32pt gutter
# between them, their lines full and 15pt apart (1.25 of the 12pt font: one line pitch), and across them stand an 18pt
# title, a centred author line, the caption of a figure spanning the page, and the page number centred in the gutter.
# None of those is a line of either column: the counts stated in COLUMNS_EXPECTED hold with them on the page.
COLUMNS = [
    [
        banner(72, 744, "Tidal observations of the harbour", 468, 18),
        (156, 716, [("F2", "by the keeper of the port")]),  # centred over both columns
        full(72, 686, "the boats wait and we stand in", 218),
        full(72, 671, "to the cold water and do not", 218),
        full(72, 656, "ice the hull while the keeper", 218),
        full(72, 641, "logs each boat of the harbour", 218),
        full(72, 626, "and writes the day down in a", 218),
        full(72, 611, "book by the door near harbour", 218),
        full(322, 686, "master of the quay who keeps", 218),
        full(322, 671, "the gauge and reads the tide", 218),
        full(322, 656, "twice a day from the station", 218),
        full(322, 641, "and sends the record on by the", 218),
        full(322, 626, "evening post without any cat", 218),
        full(322, 611, "alog of the boats at anchor", 218),
        banner(72, 560, "Figure 1 the gauge and its housing by the door", 468),
        (294, 60, [("F2", "12")]),  # the page number, centred in the gutter
    ]
]
# What the rule gives on COLUMNS, query by query, with the reason - counted by hand from the text above, not computed.
COLUMNS_EXPECTED = [
    ("in to", 1, "the left column's first line ends in 'in' and its second starts 'to': one wrapped paragraph"),
    ("into", 0, "a break between Latin letters is a word space, which the query must type"),
    ("not ice", 1, "the left column's second and third lines, the same way"),
    ("keeper logs", 1, "its third and fourth"),
    ("harbour and", 1, "its fourth and fifth"),
    ("cat alog", 1, "the right column's fifth and sixth lines: the other column wraps as well"),
    ("catalog", 0, "a word space again"),
    (
        "harbour master",
        0,
        "the left column's last line ends 'harbour' and the right column's first starts 'master':"
        " another column is never joined",
    ),
    ("harbour by", 0, "the title ends 'harbour' and the author line under it starts 'by': a title is no paragraph"),
    ("anchor figure", 0, "the right column's last line and the figure's caption below both columns"),
    ("door 12", 0, "the caption ends 'door' and the page number stands under it"),
    ("its housing", 1, "the caption's own words are still found"),
]


class SearchTwoColumns(SearchBase):
    """A two-column page, where a line standing across the columns - the title, the author line, a figure's caption,
    the page number - must not tell on the columns' own joins (docs/handbook/viewer.md §본문 검색 찾는 규칙), against
    counts stated by hand (COLUMNS_EXPECTED)."""

    def setUp(self):
        """The manuscript's build is the one-page COLUMNS fixture (the three-page build's other page images go)."""
        super().setUp()
        for extra in ("page-2.png", "page-3.png"):
            (self.pages_dir / extra).unlink()
        put_build(self.doc, build_dir(self.doc).name, search_pdf(COLUMNS), 1)

    def test_the_count_of_every_case_is_the_stated_one(self):
        """Each case of COLUMNS_EXPECTED shows its stated count: a query crosses the line breaks inside either column,
        it does not cross from one column into the other, and the title, the author line, the caption and the page
        number are joined to nothing."""
        page = self.view()
        for query, stated, why in COLUMNS_EXPECTED:
            with self.subTest(query=query):
                self.search(page, query)
                self.assertEqual(int(self.count(page).split("/")[1]), stated, why)

    def test_a_hit_over_a_break_in_a_column_is_drawn_on_that_column(self):
        """'cat alog' crosses the right column's fifth line into its sixth: one hit, two boxes one pitch (15pt) apart,
        both in the right column (x 322-540 of the 612pt page) - the first at that column's right end, the second at
        its left edge. A hit inside a column is drawn on the column, not across the gutter."""
        page = self.view()
        self.search(page, "cat alog")
        self.assertEqual(self.count(page), "1/1")
        upper, lower = sorted(self.hits(page), key=lambda h: h["box"][1])
        self.assertAlmostEqual(lower["box"][1] - upper["box"][1], 15 / 792, delta=0.002)
        self.assertAlmostEqual(lower["box"][0], 322 / 612, delta=0.004)
        self.assertGreater(upper["box"][0], 450 / 612)
        self.assertLess(upper["box"][0] + upper["box"][2], 541 / 612)


FIVE = [
    "ms=본문 원고:main.tex",
    "rr=Response letter:rr.pdf",
    "hl=Highlights:hl.pdf",
    "cl=Cover letter:cl.pdf",
    "ap=부록 자료:ap.pdf",
]


def five_docs(app, src):
    """Serve five documents from app, named as a submission's are - the manuscript (본문 원고), a response letter,
    highlights, a cover letter and an appendix (부록 자료) - so the nav bar carries five links. The manuscript's build is
    the fourteen-page fixture with its outline; the others are view-only PDFs, the response letter's holding the
    three-page fixture's first two pages. Returns the documents, the manuscript first."""
    for name in ("rr", "hl", "cl", "ap"):
        (src / (name + ".pdf")).write_bytes(search_pdf(PAGES[:2]) if name == "rr" else minimal_pdf(name))
    docs = helpers_figure.startup_documents.make_docs(FIVE, src, app.C.paths)
    assert isinstance(docs, list), docs
    app.set_docs(docs)
    for D in docs[1:]:
        helpers_figure.viewer_build(D, helpers_figure.BUILD1)
    put_build(docs[0], helpers_figure.BUILD1, search_pdf(long_pages(), outline=True), N_LONG)
    return docs


class FiveDocsBase(SearchBase):
    """SearchBase with five documents in the nav bar and the fourteen-page manuscript with an outline (five_docs)."""

    def setUp(self):
        """Five documents; the manuscript is the one on screen."""
        super().setUp()
        self.docs = five_docs(ps.APP, ps.APP.C.src)
        self.doc = self.docs[0]
        self.addCleanup(ps.APP.set_docs, None)


class SearchAcrossDocuments(FiveDocsBase):
    """Several documents: the search belongs to the document on screen."""

    def link(self, page, label):
        """Press the nav bar's link of the document named label and wait until its PDF is the one open."""
        page.click("#doc-links button:has-text('%s')" % label)
        page.wait_for_function(
            "document.querySelector('#doc-links [aria-current=page]').textContent.includes('%s')&&%s"
            % (label, PDF_READY)
        )
        settle(page)

    def test_switching_documents_clears_the_search(self):
        """With hits on the manuscript, pressing another document's link empties the field and leaves no hit box, count
        or announcement; back on the manuscript the field is still empty."""
        page = self.view()
        self.search(page, "tide")
        self.assertEqual(self.count(page), "1/14")
        self.link(page, "Response letter")
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.hits(page), [])
        self.assertEqual((self.count(page), self.said(page)), ("", ""))
        self.link(page, "본문 원고")
        self.assertEqual(page.input_value("#search-q"), "")
        self.assertEqual(self.hits(page), [])

    def test_text_of_the_document_left_behind_does_not_reach_the_new_search(self):
        """The manuscript's page 1 is still being read when the response letter is opened and searched: the letter's
        own count stands - 1/4 - when the manuscript's late page arrives, and stays."""
        page = self.view()
        gate_text(page)
        self.disclose(page)
        page.keyboard.type("tide")
        page.wait_for_function("window.__text.held.has(1)")
        self.link(page, "Response letter")
        self.search(page, "tide")
        self.assertEqual(self.count(page), "1/4")
        page.evaluate("window.__text.all()")
        settle(page)
        self.assertEqual(self.count(page), "1/4")
        self.assertEqual(self.said(page), "4개 중 1번째 · 1쪽")

    def test_after_a_longer_build_the_search_marks_the_pages_it_comes_near(self):
        """A search on the response letter (two pages) is closed and the manuscript opened: stepping to the 'tide' on
        page 9 draws the boxes of the pages around it too - page 8 and page 10 - as the view comes near them."""
        page = self.view()
        self.link(page, "Response letter")
        self.search(page, "tide")
        page.keyboard.press("Escape")
        self.link(page, "본문 원고")
        self.search(page, "tide")
        for _ in range(8):
            page.keyboard.press("Enter")
        settle(page)
        self.assertEqual(self.count(page), "9/14")
        self.assertLessEqual({8, 9, 10}, {h["page"] for h in self.hits(page)})


# What is drawn and what answers a press across the nav bar while the field is open: the open box, every child of the bar
# with whether it shows, whether its box meets the open box and where it is, what a press reaches along the rows 2px above and 2px
# below the box (within the box's width), and the Tab order from the field.
OVER_BAR = """() => {const q = s => document.querySelector(s), box = q('#search-box').getBoundingClientRect(), nav = q('#doc-search').parentElement;
  const shows = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const meets = r => r.right > box.left + 0.01 && r.left < box.right - 0.01;
  const kids = [...nav.children].filter(e => e.id !== 'doc-search' && e.getClientRects().length).map(e => {const r = e.getBoundingClientRect(), m = getComputedStyle(e);
    // its place: the box less what a negative margin lets it reach past it (the document row's 2px each side, for its links' rings)
    return {id: e.id, shows: shows(e), meets: meets(r), cut: e.scrollWidth - e.clientWidth, l: r.left - Math.min(0, parseFloat(m.marginLeft) || 0), r: r.right + Math.min(0, parseFloat(m.marginRight) || 0)};});
  const reach = y => {const ids = new Set(); for (let x = Math.ceil(box.left) + 1; x < box.right - 1; x += 3) {const e = document.elementFromPoint(x, y);
    ids.add(e ? (e.closest('#doc-search') ? 'search' : e.id || (e.closest('#doc-nav>*') || e).id || e.tagName) : 'none');} return [...ids];};
  return {box: [box.left, box.top, box.right, box.bottom], nav: [nav.getBoundingClientRect().left, nav.getBoundingClientRect().right], kids, gap: parseFloat(getComputedStyle(nav).columnGap),
    end: q('#doc-search').getBoundingClientRect().right,
    above: reach(box.top - 2), below: reach(box.bottom + 2), mode: q('#doc-search').dataset.mode};}"""
# The bar's pixels in the strips above and below the open box, within its width: in each strip, how many pixels differ from
# the commonest colour of their own row (the bar's background or its bottom line - each one colour across).
STRAY = """async ([b64, dpr, rows]) => {const img = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), ch => ch.charCodeAt(0))], {type: 'image/png'}));
  const c = document.createElement('canvas'); c.width = img.width; c.height = img.height; const x = c.getContext('2d'); x.drawImage(img, 0, 0);
  return rows.map(([l, t, r, b]) => {const X0 = Math.ceil(l * dpr), Y0 = Math.ceil(t * dpr), W = Math.floor(r * dpr) - X0, H = Math.floor(b * dpr) - Y0; if (W < 1 || H < 1) return 0;
    const D = x.getImageData(X0, Y0, W, H).data; let off = 0;
    for (let y = 0; y < H; y++) {const seen = new Map(); for (let i = y * W * 4; i < (y + 1) * W * 4; i += 4) {const k = D[i] + ',' + D[i + 1] + ',' + D[i + 2]; seen.set(k, (seen.get(k) || 0) + 1);}
      let best = 0; for (const n of seen.values()) best = Math.max(best, n); off += W - best;}
    return off;});}"""


class PinFromAnotherDocument(FiveDocsBase):
    """[보기] on a pin of the manuscript while the response letter is on screen (documents/flow-switch.ts switchDoc,
    pins/flow-reading.ts readPassage): the reader ends up at the pin whatever else the arriving document brings back,
    and nothing is said about its words before the manuscript's PDF has been read. A hand on the pages meanwhile keeps
    them."""

    # What the PDF says on page 9 of long_pages(), and a sentence it does not say anywhere.
    KEPT, GONE = "The tide table of section 9 holds marker9.", "Seventeen lanterns burned beneath the old pier."
    SAID = (
        "() => [...document.querySelectorAll('.st-tx,#sr-status,#sr-alert')].map((e) => e.textContent).join(' ')"
        ".includes('현재 PDF에서 특정할 수 없습니다')"
    )
    TOP = "document.querySelector('#left').scrollTop"
    EARLIER = "pages-20200101000000"
    # The messages on the status line that say a place cannot be told.
    UNTOLD = "() => LINE.filter((notice) => (notice.title + notice.desc).includes('특정할 수 없습니다')).length"

    def setUp(self):
        """A pin whose words the PDF still says, one whose words are gone and one whose lines were rewritten, all
        placed by estimate; the manuscript's PDF is held in self.held while self.holding is true."""
        super().setUp()
        body = {"file": str(self.main), "page": 9, "lo": 4, "hi": 5}
        self.kept = add_pin({**body, "note": "kept", "frac": [0.1, 0.1, 0.8, 0.2]}, ALICE_ACTOR).record["id"]
        self.gone = add_pin({**body, "note": "gone", "frac": [0.1, 0.1, 0.8, 0.2]}, ALICE_ACTOR).record["id"]
        # its range prints on page 9 by the source's own map, but its record has no box, as when its lines were rewritten
        self.rewritten = add_pin({**body, "note": "rewritten"}, ALICE_ACTOR).record["id"]
        self.holding, self.held, self.letter_held, self.aged = False, [], False, False

    def route(self, route):
        """The fixture's routes, with the pins said to be estimates, as after a rebuild, the source's lines given the
        place they print at, and the manuscript's PDF held on request. The letter's never comes while letter_held.
        While aged, the pins are of an earlier build whose page images never come, and the source gives no place."""
        url = urlsplit(route.request.url)
        if self.aged and url.path.startswith("/pages/%s/" % self.EARLIER):
            return None
        if url.path == "/pdf" and self.letter_held and parse_qs(url.query).get("doc") == ["rr"]:
            return None
        if url.path == "/pdf" and self.holding and parse_qs(url.query).get("doc") != ["rr"]:
            self.held.append(route)
            return None
        piece = {"page": 9, "frac": [0.08, 0.05, 0.88, 0.2]}
        if url.path == "/api/snippet" and "boxes=1" in url.query and self.holding and not self.aged:
            answer = self.answer(route.request)
            ladder = json.loads(answer["body"])
            for rung in ladder.get("levels", []):
                rung["boxes"] = [piece]
            answer["body"] = json.dumps(ladder)
            return route.fulfill(**answer)
        if url.path != "/api/pins":
            return super().route(route)
        answer = self.answer(route.request)
        rows = json.loads(answer["body"])
        for row in rows:
            quote = self.KEPT if row["note"] == "kept" else self.GONE
            boxes = None if row["note"] == "rewritten" else [piece]
            row.update(est=True, kind="paragraph", scope="para", via="synctex", quote=quote, boxes=boxes)
            if self.aged:
                row.update(boxes=None, pdf_build=self.EARLIER)
        answer["body"] = json.dumps(rows)
        return route.fulfill(**answer)

    def letter(self, dev=DESKTOP):
        """The viewer on the response letter, its pin list open on every document's pins."""
        page = self.view(dev=dev, hash_="#doc=rr")
        self.list_all(page)
        return page

    def list_all(self, page):
        """Open the pin list on every document's pins."""
        page.evaluate("() => { setSide(true); setShowAll(true); drawPins(); }")
        page.wait_for_selector("#pins [data-id='%d'] [data-act=view]:visible" % self.kept, timeout=8000)

    def read(self, page, pin):
        """Press [보기] on pin's card and wait until the manuscript is on screen."""
        page.locator("#pins [data-id='%d'] [data-act=view]:visible" % pin).first.click()
        until(page, "DOC==='ms'")

    def release(self, page):
        """Let the held PDF arrive, and wait until the page is done with it."""
        until(page, lambda: page.evaluate("1") and self.held)
        self.holding = False
        for route in self.held:
            super().route(route)
        page.wait_for_function(PDF_READY, timeout=20000)
        settle(page)

    def in_view(self, page, pin):
        """Whether a mark of pin shows in the pages' pane."""
        return page.evaluate(
            """(id) => {const pane = document.querySelector('#left').getBoundingClientRect();
              return [...document.querySelectorAll(`#doc .mark[data-pin="${id}"]`)].map((e) => e.getBoundingClientRect())
                .some((r) => r.bottom > pane.top && r.top < pane.bottom);}""",
            pin,
        )

    def test_a_kept_draft_comes_back_without_taking_the_pins_place(self):
        """On a phone the manuscript keeps a note half written on page 1. [보기] on its pin on page 9 ends at the pin,
        and the note and its box are back all the same."""
        page = self.view(dev=device(390, 844, touch=False))
        box = page.locator("#p1").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.2, box["y"] + box["height"] * 0.3)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.35, steps=4)
        page.mouse.up()
        until(page, "!!COMPOSE.current")
        page.locator("#sel-pop textarea:visible, #note:visible").first.fill("half a note")
        settle(page)
        page.evaluate("switchDoc('rr')")
        until(page, "DOC==='rr'")
        settle(page)
        self.list_all(page)
        self.read(page, self.kept)
        settle(page)
        self.assertEqual(page.input_value("#note"), "half a note")
        self.assertEqual(page.locator("#p1 .sel").count(), 1)
        self.assertTrue(self.in_view(page, self.kept), "the view is on the kept draft, not on the pin")

    def test_words_the_pdf_still_says_are_not_called_missing_while_it_loads(self):
        """The manuscript's PDF comes after [보기]: nothing is said to be missing, and once it is read the words are
        lit in view and stay lit through a redraw of the marks."""
        page = self.letter()
        self.holding = True
        self.read(page, self.kept)
        page.wait_for_timeout(300)
        self.assertFalse(page.evaluate(self.SAID), "said to be missing before the PDF was read")
        self.release(page)
        page.wait_for_selector('#p9 .reading-passage.quoted[data-pin="%d"]' % self.kept, timeout=2000)
        page.evaluate("marks()")
        self.assertEqual(page.locator('#p9 .reading-passage[data-pin="%d"]' % self.kept).count(), 1)
        self.assertTrue(self.in_view(page, self.kept))
        self.assertFalse(page.evaluate(self.SAID))

    def test_words_gone_from_the_pdf_are_said_to_be_missing_once_it_is_read(self):
        """The other pin's words are in no page of the PDF: it is said so, but only after the PDF was read."""
        page = self.letter()
        self.holding = True
        self.read(page, self.gone)
        page.wait_for_timeout(300)
        self.assertFalse(page.evaluate(self.SAID), "said to be missing before the PDF was read")
        self.release(page)
        until(page, "(%s)()" % self.SAID)

    def test_a_place_in_the_source_is_shown_without_waiting_for_a_pdf_that_never_comes(self):
        """The server never answers for the PDF. A pin whose rewritten lines the source still places is shown there, as
        an estimate, while the PDF is still on its way."""
        page = self.letter()
        self.holding = True
        self.read(page, self.rewritten)
        page.wait_for_selector('#p9 .reading-passage[data-pin="%d"]' % self.rewritten, timeout=8000)
        self.assertEqual(page.evaluate("[VECTOR_PDF.doc,VECTOR_PDF.failed]"), [None, None])
        self.assertTrue(self.in_view(page, self.rewritten))
        self.assertFalse(page.evaluate(self.SAID))

    def test_a_manuscript_that_is_open_already_waits_for_no_other_document(self):
        """The letter's PDF never comes. Back in the manuscript, whose PDF was read before, a pin's missing words are
        said to be missing at once."""
        page = self.view()
        self.letter_held = True
        page.evaluate("switchDoc('rr')")
        until(page, "DOC==='rr'")
        self.list_all(page)
        self.read(page, self.gone)
        page.wait_for_function(self.SAID, timeout=5000)

    def test_a_reading_without_its_pdf_ends_and_starts_again_when_it_comes(self):
        """The PDF stays away for longer than a reader waits: it is said that the place cannot be told. When it comes
        after all, the pin's words are lit in view."""
        page = self.letter()
        self.holding = True
        self.read(page, self.kept)
        page.wait_for_function(self.SAID, timeout=20000)
        self.release(page)
        page.wait_for_selector('#p9 .reading-passage.quoted[data-pin="%d"]' % self.kept, timeout=5000)
        self.assertTrue(self.in_view(page, self.kept))
        self.assertEqual(page.evaluate(self.UNTOLD), 0, "the message is taken back")

    def test_a_second_reading_that_finds_nothing_says_so_once(self):
        """The words are not in the PDF that came late either: one message says so, not two."""
        page = self.letter()
        self.holding = True
        self.read(page, self.gone)
        page.wait_for_function(self.SAID, timeout=20000)
        self.release(page)
        page.wait_for_timeout(1500)
        self.assertEqual(page.evaluate(self.UNTOLD), 1)

    def test_page_images_that_never_come_do_not_hold_the_reading(self):
        """The pin's own build has pictures to compare, and the server does not answer for them. The PDF that opens
        meanwhile is read all the same; without it the reader is told within the time a reading waits."""
        self.aged = True
        page = self.letter()
        self.holding = True
        self.read(page, self.kept)
        page.wait_for_timeout(5000)
        self.release(page)
        page.wait_for_selector('#p9 .reading-passage.quoted[data-pin="%d"]' % self.kept, timeout=5000)
        self.assertTrue(self.in_view(page, self.kept))
        page = self.letter()
        self.holding, self.held = True, []
        self.read(page, self.gone)
        page.wait_for_function(self.UNTOLD, timeout=14000)

    def test_a_redraw_puts_out_the_light_of_a_pin_that_is_gone(self):
        """The lit passage of a pin stays through a redraw, but not once the pin is deleted."""
        page = self.letter()
        self.read(page, self.kept)
        page.wait_for_selector('.reading-passage[data-pin="%d"]' % self.kept, timeout=8000)
        page.evaluate(
            "id => { const rest = OPEN_ALL.filter((pin) => pin.id !== id); setOpenAll(rest); setPins(rest); marks(); }",
            self.kept,
        )
        self.assertEqual(page.locator('.mark[data-pin="%d"]' % self.kept).count(), 0)

    def test_a_pdf_that_cannot_be_opened_leaves_the_words_said_to_be_missing(self):
        """The manuscript's PDF is refused and its pages stay pictures: the reading ends, and says so."""
        page = self.letter()
        self.holding = True
        self.read(page, self.kept)
        until(page, lambda: page.evaluate("1") and self.held)
        self.held.pop().fulfill(status=403, body="no")
        until(page, "(%s)()" % self.SAID)

    def test_a_hand_on_the_pages_keeps_them_when_the_pdf_comes(self):
        """The reader scrolls on while the PDF loads: its arrival neither moves the pages nor lights a passage."""
        page = self.letter()
        self.holding = True
        self.read(page, self.kept)
        box = page.locator("#left").bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.wheel(0, 500)
        until(page, "document.querySelector('#left').scrollTop > 400")
        page.wait_for_timeout(300)
        top = page.evaluate(self.TOP)
        self.release(page)
        self.assertAlmostEqual(page.evaluate(self.TOP), top, delta=2)
        self.assertEqual(page.locator(".reading-passage").count(), 0)


class SearchCrowdedBar(FiveDocsBase):
    """A bar with five document links: the field gives way before its neighbours do, and while it is open over them
    nothing of them is left on screen."""

    def test_split_search_stays_in_its_own_quarter_and_leaves_tabs_alone(self):
        for touch in (False, True):
            with self.subTest(touch=touch):
                page = self.view(device(1440, 900, touch=touch))
                page.click("#split-open")
                page.wait_for_selector("body.split-row")
                page.focus("#split-grip")
                page.keyboard.press("End")
                settle(page)
                strip = page.locator("#section-strip")
                self.assertLess(strip.bounding_box()["width"], 350)
                self.assertEqual(strip.evaluate("e=>e.scrollWidth-e.clientWidth"), 0)
                tabs = page.locator("#doc-links").bounding_box()
                self.search(page, "tide")
                self.assertEqual(tabs, page.locator("#doc-links").bounding_box())
                self.assertTrue(page.is_visible("#view-switch"))
                bounds = strip.bounding_box()
                for selector in ("#search-q", "#search-next", "#search-close"):
                    rect = page.locator(selector).bounding_box()
                    self.assertGreaterEqual(rect["x"], bounds["x"])
                    self.assertLessEqual(rect["x"] + rect["width"], bounds["x"] + bounds["width"])
                page.click("#search-next", timeout=3000)
                page.click("#search-close", timeout=3000)
                self.assertTrue(page.is_visible("#search-open"))

    def test_the_field_shrinks_to_its_minimum_then_folds_to_the_magnifier(self):
        """A mouse window narrowed from 1560 to 710px: the field is its full 168px, then the room that is left, never
        under 136px, then the magnifier alone - and at every width the view switch ends before the search begins, the
        document links are not cut short while the field shows, and the bar does not spill."""
        page = self.view(device(1560, 800, touch=False))
        seen = []
        for width in range(1560, 700, -10):
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_function(
                "innerWidth===%d&&document.body.classList.contains('%s')"
                % (width, "lay-wide" if width >= 1100 else "lay-mid")
            )
            settle(page)
            g = page.evaluate(BAR)
            seen.append((g["mode"], round(g["search"]["w"])))
            if "strip" in g:
                self.assertLessEqual(g["bar1"]["r"], g["search"]["l"] + 0.01, width)
                self.assertLessEqual(g["search"]["r"], g["strip"]["r"], width)
            else:
                self.assertLessEqual(g["view"]["r"], g["search"]["l"] + 0.01, width)
            self.assertLessEqual(g["spill"], 0, width)
            if g["mode"] == "inline":
                self.assertLessEqual(g["linksCut"], 0, width)
                self.assertTrue(136 <= g["search"]["w"] <= 168, (width, g["search"]))
            else:
                self.assertEqual((g["mode"], g["box"]), ("icon", None), width)
                self.assertEqual((g["open"]["w"], g["open"]["h"]), (28, 28), width)
        modes = [m for m, _ in seen]
        self.assertEqual(seen[0], ("inline", 168))
        self.assertIn("icon", modes)
        self.assertEqual(modes[-1], "inline")  # the overlay leaves the document its full width
        self.assertTrue(any(m == "inline" and 136 <= w < 168 for m, w in seen), seen)

    @staticmethod
    def drawn_gaps(g):
        """The open bar as drawn, left to right (OVER_BAR): the gaps between consecutive drawn things - neighbours
        still shown and the open field - as (gap, whether the field is one of the two), and the gap from the last
        neighbour left of the field to the field (None when none is left of it)."""
        things = sorted([(k["l"], k["r"], False) for k in g["kids"] if k["shows"]] + [(g["box"][0], g["box"][2], True)])
        gaps = [(round(b[0] - a[1], 2), a[2] or b[2]) for a, b in zip(things, things[1:], strict=False)]
        before = [k["r"] for k in g["kids"] if k["shows"] and k["r"] <= g["box"][0] + 0.01]
        return gaps, (round(g["box"][0] - max(before), 2) if before else None)

    def check_compact_links(self, page):
        """At 760px the tablet keeps the first three links and an overflow menu."""
        self.assertTrue(page.is_visible("#doc-links [aria-current=page]"))
        self.assertTrue(page.is_visible("#nav-side"))
        self.assertTrue(page.is_visible("#btn-settings"))
        self.assertEqual(page.locator("#doc-links [data-doc]:visible").count(), 3)
        self.assertTrue(page.is_visible("#doc-more"))

    def open_folded(self, name):
        """The viewer on the crowded viewport `name` with the folded field opened by its magnifier and 'tide' typed.
        The browser's own tap highlight is turned off: Chrome washes the tapped magnifier's 44px box for a while after
        the tap, and that wash is not the page's drawing."""
        page = self.view(CROWDED[name])
        add_test_style(page, "*{-webkit-tap-highlight-color:transparent}")
        self.assertEqual(page.evaluate(BAR)["mode"], "icon", name)
        self.search(page, "tide")
        return page

    def test_the_opened_field_leaves_nothing_of_the_neighbours_it_covers(self):
        """With five links the field is folded on the two tablets, the unfolded foldable and a 760px tablet window (at
        scale factors 2 and 1). Opened with a query: every part of the bar that the field's box meets is not drawn and
        answers no press, every part still drawn is whole (not cut, clear of the box), a press 2px above or below the
        box reaches the search or the bare bar, and the rows of pixels above and below the box are the bar's own
        colour - no underline, separator or clipped word left over. The field takes the place of what it took off:
        it starts one bar gap after the last neighbour left on its left and ends where it ended, so no gap in the
        open bar is wider than the bar's gap - no blank run where the neighbours were."""
        for name, dev in CROWDED.items():
            with self.subTest(viewport=name):
                page = self.open_folded(name)
                g = page.evaluate(OVER_BAR)
                for kid in g["kids"]:
                    self.assertFalse(kid["shows"] and kid["meets"], kid)
                    if kid["shows"]:
                        self.assertLessEqual(kid["cut"], 0, kid)
                self.assertLessEqual(set(g["above"]) | set(g["below"]), {"search", "doc-nav"}, g)
                gaps, before = self.drawn_gaps(g)
                self.assertTrue(all(x <= g["gap"] + 0.5 for x, _ in gaps), (name, gaps, g["gap"]))  # no blank run
                self.assertAlmostEqual(before, g["gap"], delta=0.5, msg=name)  # one gap after what is left
                self.assertAlmostEqual(g["box"][2], g["end"], delta=0.01, msg=name)  # it ends where it ended
                self.assertGreaterEqual(g["box"][0], g["nav"][0])
                self.assertLessEqual(g["box"][2], g["nav"][1])
                page.evaluate("document.activeElement.blur()")  # no caret or ring in the shot
                settle(page)
                left, top, right, bottom = g["box"]
                band_t = page.evaluate("document.querySelector('#brand-stripe').getBoundingClientRect().bottom")
                nav_b = page.evaluate("document.querySelector('#doc-nav').getBoundingClientRect().bottom")
                shot = page.screenshot(clip={"x": 0, "y": 0, "width": dev["viewport"]["width"], "height": nav_b})
                stray = page.evaluate(
                    STRAY,
                    [
                        base64.b64encode(shot).decode(),
                        dev["device_scale_factor"],
                        [[left, band_t, right, top - 2], [left, bottom + 2, right, nav_b]],
                    ],
                )
                self.assertEqual(stray, [0, 0], name)

    def test_the_opened_fields_text_stays_put_from_its_first_frame(self):
        """In every crowded bar, from the first frame the field is open in - opened by its magnifier - through typing a
        query and its count arriving, the field's left edge and its text's left edge stay where they are: the field
        takes the neighbours' place in the frame it opens, not a frame later, and the count does not push the text."""
        record = """() => {window.__at = []; window.__stop = false; const tick = () => {
          if (document.body.classList.contains('search-open')) {const q = document.querySelector('#search-q').getBoundingClientRect(), b = document.querySelector('#search-box').getBoundingClientRect();
            window.__at.push([Math.round(b.left * 100) / 100, Math.round(q.left * 100) / 100]);}
          if (!window.__stop) requestAnimationFrame(tick);}; requestAnimationFrame(tick);}"""
        for name, dev in CROWDED.items():
            with self.subTest(viewport=name):
                page = self.view(dev)
                page.evaluate(record)
                self.press(page, "#search-open")
                page.wait_for_function("document.activeElement===document.querySelector('#search-q')")
                page.keyboard.type("tide")
                page.wait_for_function(COUNTED, timeout=8000)
                settle(page)
                page.evaluate("window.__stop = true")
                at = page.evaluate("window.__at")
                self.assertGreater(len(at), 2, name)
                self.assertEqual(sorted(set(map(tuple, at))), [tuple(at[-1])], name)

    def test_a_press_just_under_the_opened_field_does_not_reach_a_covered_tab(self):
        """In the 760px tablet window, a click 2px under the open field where [변경사항] lies covered leaves the
        manuscript on screen and the search as it was."""
        page = self.open_folded("tablet 760x800")
        box = page.evaluate(
            "(()=>{const b=document.querySelector('#search-box').getBoundingClientRect(); return [b.left,b.right,b.bottom];})()"
        )
        for x in range(int(box[0]) + 4, int(page.locator("#search-close").bounding_box()["x"]) - 4, 12):
            page.mouse.click(x, box[2] + 2)
        settle(page)
        self.assertFalse(page.is_visible("#revision-view"))
        self.assertEqual((page.input_value("#search-q"), self.count(page)), ("tide", "1/14"))

    def test_tab_from_the_opened_field_skips_what_it_covers(self):
        """In the 760px tablet window, Tab from the open field goes through its own three buttons, and Shift+Tab from
        it goes back past the covered tabs and links to a control that is on screen: no covered control takes the
        focus either way."""
        page = self.open_folded("tablet 760x800")
        where = "(e=>e.id||(e.closest('[id]')||e).id||e.tagName)(document.activeElement)"
        seen = []
        for _ in range(3):
            page.keyboard.press("Tab")
            seen.append(page.evaluate(where))
        self.assertEqual(seen, ["search-prev", "search-next", "search-close"])
        page.focus("#search-q")
        back = []
        for _ in range(3):
            page.keyboard.press("Shift+Tab")
            back.append(page.evaluate(where))
            self.assertTrue(
                page.evaluate(
                    "(e=>e===document.body||(e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden'))(document.activeElement)"
                ),
                back,
            )
        self.assertFalse({"doc-links", "view-manuscript", "view-revisions", "view-switch"} & set(back), back)
        self.assertEqual(back[0], "nav-toc-toggle")

    def test_closing_the_opened_field_brings_the_neighbours_back(self):
        """Esc folds the field to its magnifier with the focus on it, and the links and both tabs are drawn again,
        each exactly where it stood before the field opened."""
        page = self.view(CROWDED["tablet 760x800"])
        where = "[...document.querySelectorAll('#doc-nav>*,#doc-links button,#view-switch button')].filter(e=>e.getClientRects().length).map(e=>{const r=e.getBoundingClientRect(); return [e.id||e.textContent,r.left,r.top,r.width,r.height];})"
        rest = page.evaluate(where)
        self.search(page, "tide")
        page.keyboard.press("Escape")
        settle(page)
        self.assertEqual(page.evaluate("document.activeElement.id"), "search-open")
        g = page.evaluate(BAR)
        self.assertEqual((g["mode"], g["box"]), ("icon", None))
        self.assertTrue(g["links"] and g["view"])
        self.check_compact_links(page)
        self.assertEqual(page.evaluate(where), rest)

    def test_what_stays_beside_the_opened_field_keeps_the_bars_gap(self):
        """A mouse window with the field open and a query, narrowed from 1440 to 704px: at every width each neighbour
        still drawn ends at least one bar gap left of the open field, or right of it - nothing stands cramped against
        the field's border - and no neighbour the field meets is drawn. Wherever the field takes neighbours off, it
        starts exactly one bar gap after the last neighbour left on its left and no gap beside it is wider (gaps
        between two neighbours are the bar's own, as at rest: the paper's name keeps its wider margin) - also at
        the widths where only the view switch is taken off and the document links stay."""
        page = self.view(device(1440, 800, touch=False))
        self.search(page, "tide")
        seen = []
        for width in range(1440, 700, -8):
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_function("innerWidth===%d" % width)
            settle(page)
            g = page.evaluate(OVER_BAR)
            left, right = g["box"][0], g["box"][2]
            for kid in g["kids"]:
                if not kid["shows"]:
                    continue
                self.assertFalse(kid["meets"], (width, kid))
                self.assertTrue(
                    kid["r"] <= left - g["gap"] + 0.01 or kid["l"] >= right + g["gap"] - 0.01, (width, kid, g["box"])
                )
            hidden = {kid["id"] for kid in g["kids"] if not kid["shows"]}
            if hidden == {"bar1"}:
                self.assertEqual(right - left, 240)
            elif hidden:
                gaps, before = self.drawn_gaps(g)
                self.assertTrue(all(x <= g["gap"] + 0.5 for x, field in gaps if field), (width, gaps, hidden))
                self.assertAlmostEqual(before, g["gap"], delta=0.5, msg=(width, hidden))
                self.assertAlmostEqual(g["box"][2], g["end"], delta=0.01, msg=width)
            seen.append(hidden)
        self.assertIn({"bar1"}, seen)
        self.assertTrue(all("view-switch" not in group for group in seen))

    def test_switching_documents_with_the_focus_elsewhere_closes_the_search_in_the_same_frame(self):
        """In the 760px tablet window, with a query and the focus taken off the field, Ctrl+PgDn opens the next document:
        in the first frame after it the field is closed and empty and the document row, including its overflow menu and
        the newly current document, is drawn again."""
        page = self.open_folded("tablet 760x800")
        page.evaluate("document.activeElement.blur()")
        settle(page)
        page.keyboard.press("Control+PageDown")
        got = page.evaluate(
            """() => new Promise(r => requestAnimationFrame(() => r({open: document.body.classList.contains('search-open'), value: document.querySelector('#search-q').value,
              covered: [...document.querySelectorAll('#doc-nav>*')].filter(e => getComputedStyle(e).visibility === 'hidden').map(e => e.id),
              box: document.querySelector('#search-box').getClientRects().length})))"""
        )
        self.assertEqual(got, {"open": False, "value": "", "covered": [], "box": 0})
        page.wait_for_function(
            "document.querySelector('#doc-links [aria-current=page]').textContent.includes('Response letter')"
        )
        self.check_compact_links(page)

    def test_closing_the_field_draws_the_neighbours_in_the_same_frame(self):
        """Esc on the open field over the crowded bar: in the first frame after it every neighbour the field had taken
        off is drawn again."""
        for name in ("fold inner 673x841", "tablet 760x800"):
            with self.subTest(viewport=name):
                page = self.open_folded(name)
                page.keyboard.press("Escape")
                hidden = page.evaluate(
                    "new Promise(r=>requestAnimationFrame(()=>r([...document.querySelectorAll('#doc-nav>*')].filter(e=>getComputedStyle(e).visibility==='hidden').map(e=>e.id))))"
                )
                self.assertEqual(hidden, [])

    def test_a_new_build_folds_an_open_field_that_has_no_focus(self):
        """In the 760px tablet window the field is open over the bar with a query and the focus is taken off it; a new
        build of the manuscript arrives (refreshDoc, as the build poll calls it): the query goes and the field folds to
        its magnifier, with the document links visible again."""
        page = self.open_folded("tablet 760x800")
        page.evaluate("document.activeElement.blur()")
        settle(page)
        newer = put_build(self.doc, "pages-20260925110000", search_pdf(long_pages(), outline=True), N_LONG)
        page.evaluate("refreshDoc()")
        page.wait_for_function("META.pages_build==='%s'&&%s" % (newer.name, PDF_READY), timeout=8000)
        settle(page)
        g = page.evaluate(BAR)
        self.assertEqual((g["mode"], g["box"], page.input_value("#search-q")), ("icon", None, ""))
        self.check_compact_links(page)

    def test_esc_on_the_closed_search_is_the_viewers(self):
        """In the 760px tablet window the field is closed with Esc (the focus back on the magnifier) and the pin panel
        opened over the page: Esc on the magnifier is the viewer's again and folds the panel away."""
        page = self.open_folded("tablet 760x800")
        page.keyboard.press("Escape")
        settle(page)
        page.click("#btn-side")
        page.wait_for_function("document.body.classList.contains('side-open')")
        settle(page)
        page.focus("#search-open")
        page.keyboard.press("Escape")
        settle(page)
        self.assertFalse(page.evaluate("document.body.classList.contains('side-open')"))

    def test_on_touch_the_folded_magnifier_and_the_opened_field_answer_44px(self):
        """On the foldable's inner screen (673x841) the magnifier is the outline toggle's 44px box and answers 44x44px;
        tapped, the field opens inside the bar, 36px high, and it, its arrows and its close button answer 44x44px."""
        page = self.view(CROWDED["fold inner 673x841"])
        g = page.evaluate(BAR)
        self.assertEqual(g["mode"], "icon")
        self.assertEqual(
            (g["open"]["t"], g["open"]["b"], g["open"]["w"]), (g["toc"]["t"], g["toc"]["b"], g["toc"]["w"])
        )
        self.assertEqual(page.evaluate(MISSES_44, "#search-open"), [])
        self.assertLessEqual(g["spill"], 0)
        self.search(page, "tide")
        g = page.evaluate(BAR)
        self.assertEqual(g["box"]["h"], 36)
        self.assertGreaterEqual(g["box"]["l"], g["nav"]["l"] + g["padL"] - 0.01)
        self.assertLessEqual(g["box"]["r"], g["nav"]["r"] - g["padR"] + 0.01)
        self.assertEqual(page.evaluate(MISSES_44, "#search-field,#search-prev,#search-next,#search-close"), [])

    def test_a_hit_is_never_shown_under_the_overlay_panel(self):
        """On the unfolded foldable (841x673) and in an 841x673 mouse window, with the pin panel open over the page,
        'quayside' - at each page's right edge, under the panel while the page fills the screen's width - is shown in
        the part of the PDF the panel does not cover, every one of the fourteen stepped to: its box's centre and
        corners are the page's, not the panel's. The panel stays open, and closing the search gives the page its
        width back."""
        for name, dev in (("touch", VIEWPORTS["fold inner 841x673"]), ("mouse", device(841, 673, touch=False))):
            with self.subTest(pointer=name):
                page = self.view(dev)
                self.press(page, "#nav-side")
                page.wait_for_function("document.body.classList.contains('side-open')")
                settle(page)
                wide = page.evaluate("document.getElementById('p1').getBoundingClientRect().width")
                panel = page.evaluate("document.querySelector('#right').getBoundingClientRect().left")
                self.assertGreater(
                    8 + wide * 470 / 612, panel
                )  # where the word is drawn before the search: under the panel
                self.search(page, "quayside")
                self.assertEqual(self.count(page), "1/%d" % N_LONG)
                covered = []
                for i in range(N_LONG):
                    cur = self.current(page)
                    if cur is None or not all(b["shows"] for b in cur["boxes"]):
                        covered.append((i + 1, cur))
                    page.keyboard.press("Enter")
                    settle(page)
                self.assertEqual(covered, [])
                self.assertTrue(page.evaluate("document.body.classList.contains('side-open')"))
                self.press(page, "#search-close")
                page.wait_for_function("document.getElementById('p1').getBoundingClientRect().width===%r" % wide)


# The status line (#status) as drawn and as a screen reader meets it: shown or not, its box, its spoken region's text and
# whether that region is in the accessibility tree (not display:none or visibility:hidden on it or an ancestor), and its
# action button's box with what a press at its centre reaches.
STATUS = """() => {const s = document.querySelector('#status'), sr = s.querySelector('[role=status]'), b = s.querySelector('button');
  const tree = e => {for (let x = e; x; x = x.parentElement) {const c = getComputedStyle(x); if (c.display === 'none' || c.visibility === 'hidden') return false;} return true;};
  const R = e => {const r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height};};
  const at = e => {const r = e.getBoundingClientRect(), h = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!h && (h === e || e.contains(h));};
  return {shown: tree(s) && s.getClientRects().length > 0, box: s.getClientRects().length ? R(s) : null, said: sr ? sr.textContent : null, inTree: !!sr && tree(sr),
    action: b ? {box: R(b), reached: at(b), text: b.textContent.trim()} : null, text: s.querySelector('.st-body').textContent.trim()};}"""
# A status message with an action, as the viewer raises one (lineNote): the arrival has no control to press.
NOTE = "lineNote('연결이 끊겼습니다 — 다시 연결하는 중입니다', NOTICE_KIND.WARN, {label: '다시 시도', fn: () => {}})"
# The status line a manuscript newer than its PDF raises, with its action.
STALE = "lineNote('원고 수정됨', NOTICE_KIND.WARN, {label: '재빌드', fn: () => {}})"
# The phone's two search rows, including the optional status button inside the field row.
ROWS = """() => {const q = s => document.querySelector(s), R = s => {const e = q(s); if (!e || !e.getClientRects().length) return null; const r = e.getBoundingClientRect();
    return {l: r.left, r: r.right, t: r.top, b: r.bottom, c: (r.left + r.right) / 2};};
  const cs = getComputedStyle(document.body), px = v => parseFloat(cs.getPropertyValue(v));
  const range = document.createRange(), count = q('#search-count'); range.selectNodeContents(count);
  return {W: innerWidth, edge: px('--edge'), ink: px('--edge') + px('--space-3'), gap: px('--space-2'), field: R('#search-field'), count: range.getBoundingClientRect().left,
    next: R('#search-next .ic'), close: R('#search-close .ic'), stIcon: R('#status .st-ic'),
    dock: R('#status-dock'), countRow: R('#search-nav'),
    navIn: q('#doc-search').getBoundingClientRect().top + q('#doc-search').clientTop};}"""


class SearchStatusLine(FiveDocsBase):
    """The status line stays drawn, pressable and spoken while the search is open (docs/handbook/viewer.md §본문 검색):
    the short band's top row holds it beside the field, and the phone's search row holds its button."""

    def test_the_short_bands_open_field_leaves_the_status_line_whole_and_spoken(self):
        """On a landscape phone (844x390, 908x411) the status sits in the one top row. With a status up and the field
        opened over the row: the status is drawn, its action answers a press at its centre and its spoken region is in
        the accessibility tree; the field starts one bar gap after it and nothing is drawn between the outline toggle
        and the field wider than the bar's gap. A message arriving while the field is open is shown and said."""
        for name, dev in (("short 844x390", device(844, 390)), ("short 908x411", device(908, 411))):
            with self.subTest(viewport=name):
                page = self.view(dev)
                page.evaluate(NOTE)
                settle(page)
                self.assertTrue(page.evaluate(STATUS)["shown"])
                self.press(page, "#search-open")
                page.keyboard.type("tide")
                page.wait_for_function(COUNTED, timeout=8000)
                settle(page)
                st = page.evaluate(STATUS)
                self.assertTrue(st["shown"] and st["inTree"], st)
                self.assertTrue(st["action"]["reached"], st)
                g = page.evaluate(OVER_BAR)
                self.assertIn("status", [k["id"] for k in g["kids"] if k["shows"]])
                self.assertLessEqual(st["box"]["r"], g["box"][0] - g["gap"] + 0.5, (st, g["box"]))
                gaps, before = SearchCrowdedBar.drawn_gaps(g)
                self.assertTrue(all(x <= g["gap"] + 0.5 for x, _ in gaps), (name, gaps))
                self.assertAlmostEqual(before, g["gap"], delta=0.5)
                page.evaluate("lineNote('다시 연결했습니다', NOTICE_KIND.OK)")
                page.wait_for_function(
                    "document.querySelector('#status [role=status]').textContent.includes('다시 연결했습니다')"
                )
                self.assertTrue(page.evaluate(STATUS)["shown"])

    def test_the_short_bands_status_words_stay_whole_beside_the_field(self):
        """On a landscape phone (844x390, 908x411) with '원고 수정됨 [재빌드]' up and 'tide' searched, the status's words
        show whole - not cut to an ellipsis - its action answers a press and the outline toggle stays: the field gave way
        first, down to its minimum query width (120px on touch), then the document links and the view switch, then the
        status's dismiss button; the words come last."""
        for name, dev in (("short 844x390", device(844, 390)), ("short 908x411", device(908, 411))):
            with self.subTest(viewport=name):
                page = self.view(dev)
                page.evaluate(STALE)
                settle(page)
                self.press(page, "#search-open")
                page.keyboard.type("tide")
                page.wait_for_function(COUNTED, timeout=8000)
                settle(page)
                words = page.evaluate(
                    "(t=>[t.textContent,t.scrollWidth-t.clientWidth])(document.querySelector('#status .st-tx'))"
                )
                self.assertEqual(words[0], "원고 수정됨")
                self.assertLessEqual(words[1], 0, words)
                st = page.evaluate(STATUS)
                self.assertTrue(st["shown"] and st["action"]["reached"], st)
                self.assertGreaterEqual(
                    page.evaluate("document.querySelector('#search-q').getBoundingClientRect().width"), 120
                )
                g = page.evaluate(OVER_BAR)
                self.assertLessEqual(st["box"]["r"], g["box"][0] - g["gap"] + 0.5)
                self.assertIn("nav-toc-toggle", [k["id"] for k in g["kids"] if k["shows"]])  # the outline toggle stays

    def test_in_every_short_band_and_for_any_message_nothing_overlaps(self):
        """Landscape phones 720x320, 844x390 and 908x411, the field open with 'tide': with the stale-manuscript line, and
        then with a long message arriving while the field is open, the status line and the field never overlap (the
        field starts one bar gap after the status), every button of the status answers a press at its centre, no
        neighbour the field took off is drawn (nor anything under the field), and the status's words are shortened only
        once its dismiss button is
        gone - and the field goes under its least width only once the words are gone too."""
        long = (
            "lineNote('핀 #12 을 다른 사람이 고쳤습니다. 다시 읽은 뒤 저장하세요', NOTICE_KIND.WARN, null, {source: 'edit'});"
            "lineNote('지금 쓰던 메모는 그대로 둡니다', NOTICE_KIND.INFO)"
        )  # two messages: the line shows the first with '+1'
        check = """() => {const s = document.querySelector('#status'), box = document.querySelector('#search-box').getBoundingClientRect(), nav = document.querySelector('#doc-nav');
          const at = e => {const r = e.getBoundingClientRect(), h = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!h && (h === e || e.contains(h));};
          const t = s.querySelector('.st-tx'), x = s.querySelector('.nt-x');
          return {gap: parseFloat(getComputedStyle(nav).columnGap), right: s.getBoundingClientRect().right, left: box.left,
            buttons: [...s.querySelectorAll('button')].filter(b => b.getClientRects().length).map(b => [b.textContent.trim() || b.getAttribute('aria-label'), at(b)]),
            drawnCovered: [...nav.querySelectorAll(':scope>.search-covered')].filter(e => getComputedStyle(e).visibility !== 'hidden').map(e => e.id),
            under: [...nav.children].filter(e => e.id !== 'doc-search' && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')
              .filter(e => {const r = e.getBoundingClientRect(); return r.width > 0 && r.right > box.left + 0.5 && r.left < box.right - 0.5;}).map(e => e.id),
            cut: t ? t.scrollWidth - t.clientWidth : 0, dismiss: !!x && x.getClientRects().length > 0, words: t ? t.clientWidth : 0,
            query: document.querySelector('#search-q').getBoundingClientRect().width};}"""
        for name, dev in (
            ("short 720x320", device(720, 320)),
            ("short 844x390", device(844, 390)),
            ("short 908x411", device(908, 411)),
        ):
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.assertTrue(page.evaluate("document.body.classList.contains('band-short')"))
                page.evaluate(STALE)
                settle(page)
                self.press(page, "#search-open")
                page.keyboard.type("tide")
                page.wait_for_function(COUNTED, timeout=8000)
                settle(page)
                for message in ("stale", "long", "one long"):
                    if message == "long":
                        page.evaluate(long)
                        settle(page)
                    if message == "one long":
                        page.evaluate("for (const n of [...LINE]) endNotice(n, true)")
                        page.evaluate(
                            "m=>lineNote(m, NOTICE_KIND.WARN, null, {literal: true})",
                            "핀 #12 을 다른 사람이 고쳤습니다. 다시 읽은 뒤 저장하세요 — 지금 쓰던 메모는 그대로 둡니다",
                        )
                        settle(page)
                    m = page.evaluate(check)
                    self.assertLessEqual(m["right"], m["left"] - m["gap"] + 0.5, (message, m))
                    self.assertTrue(all(ok for _, ok in m["buttons"]), (message, m))  # its action, '+N', dismiss
                    self.assertEqual(m["drawnCovered"], [], (message, m))
                    self.assertEqual(m["under"], [], (message, m))  # nothing drawn under the field
                    if m["cut"] > 0:
                        self.assertFalse(m["dismiss"], (message, m))
                    if (
                        m["query"] < 110
                    ):  # the field well under its least width (a 118px query) only once the words are gone
                        self.assertLessEqual(m["words"], 1, (message, m))

    def test_an_empty_search_costs_the_pdf_no_height_with_or_without_a_status_line(self):
        """On each phone, opening the search from the navigation sheet with nothing typed leaves the PDF its visible height
        when the search row replaces the sheet toolbar, including its optional status button."""
        free = """() => {const top = document.querySelector('#brand-stripe').getBoundingClientRect().bottom;
          const tops = [...document.querySelectorAll('#right,.search-open #doc-search')].filter(e => e.getClientRects().length && getComputedStyle(e).display !== 'none').map(e => e.getBoundingClientRect().top);
          return Math.min(...tops) - top;}"""
        for name, dev in PHONES.items():
            for status in (False, True):
                with self.subTest(viewport=name, status=status):
                    page = self.view(dev)
                    if status:
                        page.evaluate(STALE)
                        settle(page)
                    rest = page.evaluate(free)
                    self.disclose(page)
                    self.assertEqual(page.evaluate(free), rest)

    def test_the_phones_rows_share_their_edges_and_one_rhythm(self):
        """The optional status button sits in the field row, leaving the count, arrows and close in place."""
        for name, dev in PHONES.items():
            for status in (False, True):
                with self.subTest(viewport=name, status=status):
                    page = self.view(dev)
                    if status:
                        page.evaluate(STALE)
                        settle(page)
                    self.search(page, "tide")
                    m = page.evaluate(ROWS)
                    self.assertAlmostEqual(m["field"]["l"], m["edge"], delta=0.5, msg=m)
                    self.assertAlmostEqual(m["count"], m["ink"], delta=0.5, msg=m)
                    self.assertAlmostEqual(m["next"]["c"], m["close"]["c"], delta=0.5, msg=m)
                    self.assertAlmostEqual(m["countRow"]["t"] - m["navIn"], m["gap"], delta=0.5, msg=m)
                    self.assertAlmostEqual(m["field"]["t"] - m["countRow"]["b"], m["gap"], delta=0.5, msg=m)
                    if status:
                        self.assertAlmostEqual(m["dock"]["l"] - m["field"]["r"], m["gap"], delta=0.5, msg=m)
                        self.assertAlmostEqual(m["dock"]["r"] - m["dock"]["l"], 44, delta=0.5, msg=m)
                        self.assertLess(m["dock"]["r"], m["close"]["l"], m)
                        self.assertAlmostEqual(m["stIcon"]["c"], m["dock"]["c"], delta=0.5, msg=m)
                        self.assertAlmostEqual(
                            m["dock"]["t"] + m["dock"]["b"], m["field"]["t"] + m["field"]["b"], delta=1, msg=m
                        )
                    else:
                        self.assertIsNone(m["dock"])

    def test_the_phones_status_button_shares_the_search_row(self):
        """A status stays spoken and opens its actions in the search row. Hits stay clear of both rows."""
        for name, dev in PHONES.items():
            with self.subTest(viewport=name):
                page = self.view(dev)
                page.evaluate(NOTE)
                settle(page)
                self.search(page, "tide")
                st = page.evaluate(STATUS)
                rows = page.evaluate("document.querySelector('#doc-search').getBoundingClientRect().top")
                self.assertTrue(st["shown"] and st["inTree"], st)
                self.assertGreater(st["box"]["t"], rows)
                self.assertTrue(st["action"]["reached"], st)
                cur = self.current(page)
                self.assertTrue(all(b["shows"] and b["bottom"] <= rows for b in cur["boxes"]), (cur, rows))
                self.press(page, "#search-box #status .st-more")
                self.assertTrue(page.locator("#status-list .nt-act", has_text="다시 시도").is_visible())
                page.keyboard.press("Escape")
                self.press(page, "#search-close")
                self.assertTrue(page.is_visible("#bar1 #status .st-more"))


# The navigation sheet's search row as a finger meets it: how many px of its height answer a tap down its middle (nothing
# else drawn over them), its height, whether a tap at its centre reaches it, how far the sheet is scrolled, how many
# documents it lists and where the row stands in the sheet.
SHEET_ROW = """() => {const d = document.querySelector('#nav-sheet'), e = document.querySelector('#ns-search'), r = e.getBoundingClientRect(), D = d.getBoundingClientRect();
  const own = y => {if (y < 0 || y >= innerHeight) return false; const h = document.elementFromPoint(r.left + r.width / 2, y); return !!h && (h === e || e.contains(h));};
  let shown = 0; for (let y = Math.round(r.top); y < Math.round(r.bottom); y++) if (own(y + 0.5)) shown++;
  return {shown, h: r.height, reaches: own(r.top + r.height / 2), scrolled: d.scrollTop, docs: document.querySelectorAll('#ns-docs-list .dm-item').length, top: r.top - D.top};}"""


class SearchPhoneSheetRow(FiveDocsBase):
    """The navigation sheet's search row is on screen whenever the sheet opens."""

    def rows(self, dev, pages):
        """Open the navigation sheet at each of `pages` on dev and read the search row (SHEET_ROW), then expand the
        outline, scroll the sheet to its end and read it again; the sheet is closed between pages."""
        page = self.view(dev)
        out = {}
        for n in pages:
            page.evaluate("n=>document.getElementById('p'+n).scrollIntoView()", n)
            settle(page)
            page.tap("#btn-pos")
            page.wait_for_selector("#nav-sheet[open]")
            settle(page)
            opened = page.evaluate(SHEET_ROW)
            page.tap("#ns-outline-toggle")
            page.evaluate("document.querySelector('#nav-sheet').scrollTop=1e6")
            settle(page)
            out[n] = (opened, page.evaluate(SHEET_ROW))
            page.tap("#nav-sheet [data-act=nav-sheet-close]")
            page.wait_for_function("!document.querySelector('#nav-sheet').open")
        return out

    def test_the_row_shows_whole_with_five_documents_on_any_page(self):
        """Five documents, pages 1, 5, 12 and 14, on the three phones: the row is 44px high, all of it shows and a tap
        at its centre reaches it when the sheet opens - and still when the sheet is scrolled to its end, because the
        row is part of the sheet's head. Where the lists fit under the documents the sheet does not scroll at all (#340);
        the smallest phone still makes it scroll, so the head is tried scrolled."""
        moved = []
        for name, dev in PHONES.items():
            with self.subTest(viewport=name):
                for n, (opened, scrolled) in self.rows(dev, (1, 5, 12, 14)).items():
                    for state in (opened, scrolled):
                        self.assertEqual(
                            (state["docs"], state["h"], state["shown"], state["reaches"]), (5, 44, 44, True), (n, state)
                        )
                    self.assertEqual(opened["top"], scrolled["top"], n)
                    moved.append(scrolled["scrolled"] > 0)
        self.assertTrue(any(moved), moved)

    def test_the_row_shows_whole_with_one_document_on_any_page(self):
        """The same with the manuscript alone (no document list in the sheet)."""
        ps.APP.set_docs([self.docs[0]])
        for name, dev in PHONES.items():
            with self.subTest(viewport=name):
                for n, (opened, scrolled) in self.rows(dev, (1, 12)).items():
                    for state in (opened, scrolled):
                        self.assertEqual((state["h"], state["shown"], state["reaches"]), (44, 44, True), (n, state))

    def test_the_sheet_turns_to_the_current_section_and_keeps_the_current_document_in_view(self):
        """Five documents, page 12, 390x844: the outline's current section (the twelfth) shows whole in the outline's own list,
        the search row stays in the head, and the current document's row shows whole on top under it - with five documents the
        sheet must scroll as well, by whole rows, and that row stays pinned under the head over the row the step brought there.
        No row is cut by the head, the search row, the outline's filter or the sheet's bottom. (Before #335 the sheet held the
        document's row and left every outline row below the screen; then it turned to the section and the document's row went
        under the head.)"""
        page = self.view(PHONES["phone 390x844"])
        page.evaluate("document.getElementById('p12').scrollIntoView()")
        settle(page)
        page.tap("#btn-pos")
        page.wait_for_selector("#nav-sheet[open]")
        page.click("#ns-outline-toggle")
        settle(page)
        got = page.evaluate(SHEET_ROWS)
        head = page.evaluate(
            """() => {const d = document.querySelector('#nav-sheet'), R = s => d.querySelector(s).getBoundingClientRect(), head = R('.ns-head'), row = R('#ns-search');
              return {rowInHead: row.top >= head.top - 0.5 && row.bottom <= head.bottom + 0.5, section: d.querySelector('#ns-outline-items .ol-active').textContent};}"""
        )
        self.assertEqual((got["cut"], got["doc"], got["focus"]), ([], "whole", "ns-outline-toggle"), got)
        self.assertTrue(got["current"], got)
        self.assertTrue(head["rowInHead"], head)
        self.assertIn("Section 12", head["section"])


class SearchPhoneSheetStill(FiveDocsBase):
    """The phone's navigation sheet keeps its fixed part still (docs/handbook/viewer.md §모바일 레이아웃): only the page list and
    the outline's rows give up rows and scroll, through a filter, a keyboard's height and a reopening, and no row is cut."""

    def sheet_on(self, page, n):
        """Read page n and open the navigation sheet; what SHEET_ROWS reads."""
        page.evaluate("n=>document.getElementById('p'+n).scrollIntoView()", n)
        settle(page)
        page.tap("#btn-pos")
        page.wait_for_selector("#nav-sheet[open]")
        page.click("#ns-outline-toggle")
        settle(page)
        return page.evaluate(SHEET_ROWS)

    def still(self, page, name, got):
        """The sheet's fixed part in place - the sheet itself not scrolled, the page field whole under the head and reached by a
        press - and no row cut anywhere (SHEET_ROWS)."""
        field = page.evaluate(
            """() => {const d = document.querySelector('#nav-sheet'), h = d.querySelector('.ns-head').getBoundingClientRect().bottom,
              f = document.querySelector('#ns-page-in'), r = f.getBoundingClientRect(), at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
              return {under: r.top - h, reached: at === f};}"""
        )
        self.assertEqual((got["cut"], got["sheet"]), ([], 0), (name, got))
        self.assertTrue(field["under"] >= -0.5 and field["reached"], (name, field))

    def test_only_the_outline_scrolls_through_a_filter_a_keyboard_and_a_reopening(self):
        """One document, its last page (14), on a phone; the outline filtered, the screen made as short as a keyboard leaves it,
        the filter emptied, the sheet closed and opened again short, the screen restored: at every step the sheet's fixed part
        stays put - the sheet itself never scrolls, the page field stays whole and reachable - only the page list and the
        outline's rows give up rows, and no row is cut, the page list's first included (review of #340: the sheet scrolled 297px,
        the field went 79px under the head, and a page row was cut 8px at its list's top). Emptied, the filter brings the current
        section back into view."""
        ps.APP.set_docs([self.docs[0]])
        for name, (w, h, short) in {"390x844": (390, 844, 534), "320x720": (320, 720, 410)}.items():
            with self.subTest(phone=name):
                dev = {**PHONES["phone 390x844"], "viewport": {"width": w, "height": h}}
                page = self.view(dev)
                got = self.sheet_on(page, 14)
                self.still(page, "open", got)
                self.assertTrue(got["current"], got)
                page.locator("#ns-outline-search").press_sequentially("Section 1", delay=20)
                settle(page)
                self.still(page, "typed", page.evaluate(SHEET_ROWS))
                page.set_viewport_size({"width": w, "height": short})
                page.wait_for_timeout(200)
                settle(page)
                self.still(page, "short", page.evaluate(SHEET_ROWS))
                page.fill("#ns-outline-search", "")
                settle(page)
                got = page.evaluate(SHEET_ROWS)
                self.still(page, "emptied", got)
                self.assertEqual(
                    (got["index"], got["current"]), (13, True), got
                )  # Section 14, the current one, in view again
                page.tap("#nav-sheet [data-act=nav-sheet-close]")
                page.wait_for_function("!document.querySelector('#nav-sheet').open")
                page.tap("#btn-pos")
                page.wait_for_selector("#nav-sheet[open]")
                page.click("#ns-outline-toggle")
                settle(page)
                self.still(page, "reopened", page.evaluate(SHEET_ROWS))
                page.set_viewport_size({"width": w, "height": h})
                page.wait_for_timeout(200)
                settle(page)
                self.still(page, "restored", page.evaluate(SHEET_ROWS))

    def test_the_sheets_top_stands_still_from_page_to_page_and_the_page_field_shows(self):
        """One document at 320x720: the sheet opens with its top at one height on every page, and a filter's fewer results
        keep it there; the page field is never covered by the view above it (review of #340: the top moved 48-100px between
        pages, and on page 30 of a long document the field lay under the 원고/변경사항 row)."""
        ps.APP.set_docs([self.docs[0]])
        page = self.view({**PHONES["phone 390x844"], "viewport": {"width": 320, "height": 720}})
        tops = []
        for n in (1, 7, 14):
            got = self.sheet_on(page, n)
            self.still(page, "page %d" % n, got)
            tops.append(page.evaluate("document.querySelector('#nav-sheet').getBoundingClientRect().top"))
            if n == 14:
                page.locator("#ns-outline-search").press_sequentially("Section 1", delay=20)
                settle(page)
                tops.append(page.evaluate("document.querySelector('#nav-sheet').getBoundingClientRect().top"))
            page.tap("#nav-sheet [data-act=nav-sheet-close]")
            page.wait_for_function("!document.querySelector('#nav-sheet').open")
        self.assertLessEqual(max(tops) - min(tops), 1, tops)

    def test_a_filter_that_finds_nothing_keeps_the_sheet_still(self):
        """One document at 390x844 on page 14: a filter that finds something, then nothing, then something again, a keyboard's
        height while it finds nothing, and the filter emptied - the sheet's top stays at one height, the sheet itself never
        scrolls and no row is cut, and emptied, the current section is back (review of #340: with no result the sheet lost the
        height it kept and its top moved)."""
        ps.APP.set_docs([self.docs[0]])
        page = self.view({**PHONES["phone 390x844"], "viewport": {"width": 390, "height": 844}})
        self.still(page, "open", self.sheet_on(page, 14))
        top = "document.querySelector('#nav-sheet').getBoundingClientRect().top"
        tops = [page.evaluate(top)]
        for name, typed in (("some", "Section 1"), ("none", "Section 1zz"), ("again", "Section 1")):
            page.fill("#ns-outline-search", typed)
            settle(page)
            self.still(page, name, page.evaluate(SHEET_ROWS))
            tops.append(page.evaluate(top))
        self.assertLessEqual(max(tops) - min(tops), 1, tops)
        page.fill("#ns-outline-search", "Section 1zz")
        page.set_viewport_size({"width": 390, "height": 534})
        page.wait_for_timeout(200)
        settle(page)
        self.still(page, "none, short", page.evaluate(SHEET_ROWS))
        page.fill("#ns-outline-search", "")
        settle(page)
        got = page.evaluate(SHEET_ROWS)
        self.still(page, "emptied", got)
        self.assertEqual((got["index"], got["current"]), (13, True), got)


class SearchPhoneSheetStillWebKit(SearchPhoneSheetStill):
    """The same in WebKit, the engine of a phone's Safari (an emulated phone, not a device)."""

    BROWSER_ENGINE = "webkit"


class SearchBarGeometry(SearchBase):
    """The field's size and place in the nav bar on every viewport that has one (docs/handbook/viewer.md §본문 검색):
    measured, not judged."""

    def bar(self, dev, dark=False, init=None):
        """The viewer on dev and the bar's geometry (BAR)."""
        page = self.view(dev, dark=dark, init=init)
        self.assertEqual(fonts_ready(page), "loaded")
        return page, page.evaluate(BAR)

    def assert_search_tail(self, g, *between):
        """The search, its neighbours, pin list and settings are separated by exactly one gap each."""
        if "strip" in g:
            self.assertNotIn("doc-search", g["kids"])
            self.assertNotIn("bar1", g["kids"])
            self.assertLessEqual(g["nav"]["b"], g["search"]["t"])
            self.assertAlmostEqual(g["search"]["l"] - g["bar1"]["r"], 8, delta=0.01)
            self.assertIn(g["strip"]["r"] - g["search"]["r"], (16, 44))
            self.assertAlmostEqual(g["settings"]["l"] - g["side"]["r"], g["gap"], delta=0.01)
            self.assertLessEqual(g["spill"], 0)
            return
        tail = g["kids"][g["kids"].index("view-switch") :]
        self.assertEqual(tail, ["view-switch", "doc-search", *between, "nav-side", "btn-settings"])
        self.assertLessEqual(g["spill"], 0)
        self.assertGreaterEqual(g["search"]["l"] - g["view"]["r"], g["gap"] - 0.01)
        previous = g["search"]
        for key in (*between, "side", "settings"):
            self.assertAlmostEqual(g[key]["l"] - previous["r"], g["gap"], delta=0.01, msg=key)
            previous = g[key]
        self.assertAlmostEqual(g["settings"]["r"], g["nav"]["r"] - g["padR"], delta=0.01)

    def test_the_search_keeps_the_workspace_actions_together(self):
        """The page button stays next to the documents on both tablet orientations."""
        for name, dev in BARS.items():
            with self.subTest(viewport=name):
                page, g = self.bar(dev)
                self.assertEqual(g["mode"], "inline")
                self.assertEqual(g["search"]["w"], 168)
                if "strip" in g:
                    self.assert_search_tail(g, "bar1")
                else:
                    self.assertTrue(page.is_visible("#doc-nav #nav-page"))
                    self.assert_search_tail(g)

    def test_a_collapsed_wide_panel_keeps_its_toggle_beside_settings(self):
        """The tools, pin toggle and settings keep their positions after the desktop panel folds."""
        page = self.view()
        page.keyboard.press("Control+\\")
        page.wait_for_selector("#nav-side", state="visible")
        settle(page)
        g = page.evaluate(BAR)
        self.assert_search_tail(g, "bar1")
        self.assertEqual(g["box"]["m"], g["strip"]["m"])

    def test_the_field_is_its_rows_control_height_and_centred_in_the_band(self):
        """At rest, centre a 16px icon inside the compact field on the control row's centre line."""
        for name, dev in BARS.items():
            with self.subTest(viewport=name):
                _, g = self.bar(dev)
                touch = dev.get("has_touch", False)
                band = (g["band"]["t"] + g["band"]["b"]) / 2
                self.assertEqual(g["box"]["h"], 28 if touch else 24)
                if touch and "strip" not in g:
                    self.assertEqual((g["box"]["t"] - g["band"]["t"], g["band"]["b"] - g["box"]["b"]), (8, 8))
                for k in ("box", "toc", "tocIcon", "viewLbl", "icon"):
                    centre = g["strip"]["m"] if k in ("box", "icon") and "strip" in g else band
                    self.assertAlmostEqual(g[k]["m"], centre, delta=0.5, msg=k)
                self.assertEqual((g["icon"]["w"], g["icon"]["h"]), (16, 16))
                self.assertEqual(g["icon"]["t"] % 1, 0)  # icons are drawn on whole pixels

    def test_mode_track_and_both_choices_have_concentric_corners(self):
        for name, dev in {**BARS, **PHONES}.items():
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.assertEqual(
                    page.evaluate("""() => {
                      const group = document.querySelector('#view-switch'), box = group.getBoundingClientRect();
                      const track = getComputedStyle(group, '::before'), px = parseFloat;
                      return [...group.querySelectorAll('button')].map((button, i) => {
                        const b = button.getBoundingClientRect(), inner = getComputedStyle(button, '::before');
                        return [b.top + px(inner.top) - box.top - px(track.top),
                          box.bottom - px(track.bottom) - b.bottom + px(inner.bottom),
                          i ? box.right - px(track.right) - b.right + px(inner.right)
                            : b.left + px(inner.left) - box.left - px(track.left),
                          px(track.borderTopLeftRadius) - px(inner.borderTopLeftRadius)];
                      });
                    }"""),
                    [[4, 4, 4, 4], [4, 4, 4, 4]],
                )

    def test_showing_the_search_moves_nothing_before_it(self):
        """The view switch, the document links and the outline toggle stand where they stand without the search."""
        for name, dev in BARS.items():
            with self.subTest(viewport=name):
                page, g = self.bar(dev)
                page.evaluate("document.querySelector('#doc-search').hidden=true")
                bare = page.evaluate(BAR)
                for k in ("toc", "view", "viewLbl"):
                    self.assertEqual(g[k], bare[k], k)

    def test_spacing_is_on_the_4px_grid(self):
        """Every padding, margin and gap of the search's parts is a multiple of 4px, or a 1px hairline inset; the one
        exception is the search's left margin in the bar, which is the bar's flexible gap."""
        for name, dev in list(BARS.items()) + list(PHONES.items()):
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.search(page, "tide")
                off = page.evaluate(
                    """() => {const bad = []; for (const e of [document.querySelector('#doc-search'), ...document.querySelectorAll('#doc-search *')]) {
                      if (!e.getClientRects().length || e.closest('svg')) continue; const cs = getComputedStyle(e);
                      for (const p of ['paddingTop','paddingRight','paddingBottom','paddingLeft','marginTop','marginRight','marginBottom','marginLeft','columnGap','rowGap']) {
                        if (e.id === 'doc-search' && p === 'marginLeft') continue;
                        const v = parseFloat(cs[p]); if (!isNaN(v) && Math.abs(v) > 1 && v % 4 !== 0) bad.push((e.id || e.tagName) + ' ' + p + ' ' + cs[p]);}}
                      return bad;}"""
                )
                self.assertEqual(off, [])

    def test_the_hint_is_small_muted_right_aligned_and_gone_with_a_query(self):
        """On the desktop the empty field shows the shortcut at the smallest text size in the muted colour, its right
        end one 8px step inside the field's border and its centre on the field's; focusing the field keeps it, the
        first character removes it. Touch screens show no shortcut."""
        page, g = self.bar(DESKTOP)
        style = page.evaluate(
            "(()=>{const h=getComputedStyle(document.querySelector('#search-hint')),r=getComputedStyle(document.documentElement),"
            "p=document.createElement('i'); p.style.color='var(--muted-foreground)'; document.body.append(p); const c=getComputedStyle(p).color; p.remove();"
            "return [h.fontSize,getComputedStyle(document.querySelector('#search-q')).fontSize,h.color,c,r.getPropertyValue('--text-xs').trim(),"
            "getComputedStyle(document.querySelector('#view-revisions .lbl')).fontSize];})()"
        )
        self.assertEqual(style[0], style[4])
        self.assertEqual(style[1], style[5])
        self.assertLess(float(style[0][:-2]), float(style[1][:-2]))
        self.assertEqual(style[2], style[3])
        self.assertAlmostEqual(hint_inner_inset(page), 8, delta=0.01)
        self.assertAlmostEqual(g["hint"]["m"], g["box"]["m"], delta=0.5)
        page.click("#search-q")
        self.assertTrue(page.is_visible("#search-hint"))
        page.keyboard.type("t")
        self.assertFalse(page.is_visible("#search-hint"))
        page.keyboard.press("Backspace")
        self.assertTrue(page.is_visible("#search-hint"))
        touch = self.view(BARS["tablet 768x1024"])
        self.assertFalse(touch.is_visible("#search-hint"))

    def test_the_fields_parts_draw_no_box_inside_its_box(self):
        """The field's border is the one outline: the input, the count and the buttons inside it have no border and
        no outline of their own while the field shows its focus ring."""
        page = self.view()
        self.search(page, "tide")
        inner = page.evaluate(
            """() => [...document.querySelectorAll('#search-box *')].filter(e => e.getClientRects().length && !e.closest('svg')).map(e => {
              const cs = getComputedStyle(e); return [e.id || e.tagName, cs.borderTopWidth, cs.borderLeftWidth, cs.outlineStyle];}).filter(x => x[1] !== '0px' || x[2] !== '0px' || x[3] !== 'none')"""
        )
        self.assertEqual(inner, [])
        ring = page.evaluate(
            "(()=>{const c=getComputedStyle(document.querySelector('#search-box')); return [c.outlineStyle,c.outlineWidth,c.borderTopWidth];})()"
        )
        self.assertEqual(ring, ["solid", "2px", "1px"])

    def test_the_query_keeps_its_minimum_width_beside_the_count_and_the_buttons(self):
        """With a query whose count is three digits over four ('tide' written into a long count is stood in for by the
        widest count the fixture gives, then by a made-up one), the part of the field that shows the query is at
        least 80px with a mouse and 120px on touch, and the open field is still inside the bar."""
        for name, dev in BARS.items():
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.search(page, "tide")
                page.evaluate("document.querySelector('#search-count').textContent='888/8888'")
                settle(page)
                g = page.evaluate(BAR)
                self.assertGreaterEqual(g["q"]["w"], 120 if dev.get("has_touch") else 80, g["q"])
                self.assertGreaterEqual(g["box"]["l"], g["nav"]["l"] + g["padL"] - 0.01)
                self.assertAlmostEqual(g["box"]["r"], g["search"]["r"], delta=0.01)

    def test_dark_theme_keeps_the_geometry(self):
        """The dark theme changes colours only: the bar's boxes are those of the light theme."""
        _, light = self.bar(DESKTOP)
        _, dark = self.bar(DESKTOP, dark=True)
        self.assertEqual(light, dark)


class SearchHintInsetChromium(SearchBase):
    """The rendered inner hint spacing stays eight CSS pixels across integer and fractional device scales."""

    def test_the_hint_keeps_eight_pixels_inside_its_actual_border(self):
        """The native light-theme hint ends eight pixels inside its actual border, with an inert, restored probe."""
        for dpr in (1, 1.25, 1.5, 2):
            with self.subTest(dpr=dpr):
                page = self.view(device(1440, 900, touch=False, dpr=dpr))
                self.assertAlmostEqual(hint_inner_inset(page), 8, delta=0.01)


class SearchHintInsetFirefox(SearchHintInsetChromium):
    """Firefox's used inner border preserves the same strict hint-spacing contract at all four scales."""

    BROWSER_ENGINE = "firefox"


class SearchHintInsetWebKit(SearchHintInsetChromium):
    """WebKit's fractional-scale border snapping preserves the strict eight-pixel inner hint spacing."""

    BROWSER_ENGINE = "webkit"


class SearchInk(SearchBase):
    """The field's text on the row's ink reference (docs/handbook/viewer.md §글자 가운데): the cap-height centre the
    row's trimmed labels stand on, read from the pixels drawn."""

    def inks(self, page, dpr, typed=None, write=None):
        """Ink centres minus the band's centre (CSS px), read from a screenshot of the bar: the field's text (`typed`
        typed into it, or its placeholder), the two view tabs' labels (with `write` written into [변경사항]'s label,
        as a neighbour showing the same string) and the shortcut hint (None when it does not show)."""
        if write is not None:
            page.evaluate("t=>{document.querySelector('#view-revisions .lbl').textContent=t;}", write)
        if typed is not None:
            page.fill("#search-q", typed)
            page.evaluate("document.activeElement.blur()")
        settle(page)
        self.assertEqual(fonts_ready(page), "loaded")
        g = page.evaluate(BAR)
        shown = page.evaluate(
            "(()=>{const q=document.querySelector('#search-q'),c=document.createElement('canvas').getContext('2d'),cs=getComputedStyle(q);"
            "c.font=cs.fontWeight+' '+cs.fontSize+' '+cs.fontFamily; return c.measureText(q.value||q.placeholder).width;})()"
        )
        shot = page.screenshot(
            clip={"x": 0, "y": 0, "width": g["nav"]["w"], "height": max(g["nav"]["b"], g["box"]["b"]) + 2}
        )
        band = g["band"]
        # Sample the same vertical strip for field and labels. The active tab's lower shadow
        # otherwise registers as a row of Hangul ink at fractional device scale factors.
        top, bottom = g["box"]["t"] + 2, g["box"]["b"] - 2
        offset = g["box"]["m"] - (band["t"] + band["b"]) / 2
        boxes = [
            [g["q"]["l"], top, min(g["q"]["r"], g["q"]["l"] + shown + 1), bottom],
            [g["viewLbl"]["l"], top - offset, g["viewLbl"]["r"], bottom - offset],
            [g["otherLbl"]["l"], top - offset, g["otherLbl"]["r"], bottom - offset],
        ]
        if g["hint"]:
            boxes.append([g["hint"]["l"], top, g["hint"]["r"], bottom])
        mids = page.evaluate(INK_MID, [base64.b64encode(shot).decode(), dpr, boxes])
        centre = (band["t"] + band["b"]) / 2
        field, tab, other = (m - centre for m in mids[:3])
        return {
            "field": field - offset,
            "tab": tab,
            "other": other,
            "hint": mids[3] - centre - offset if g["hint"] else None,
        }

    def assert_on_the_rows_line(self, dev, dpr, init=None):
        """On dev: the placeholder against the regular-weight tab label beside it, capitals and digits typed against
        the same string in that label, Hangul typed against the Hangul tab label, and the hint against the band's
        centre - each within half a pixel."""
        page = self.view(dev, init=init)
        if not page.is_visible("#search-q"):
            self.disclose(page)
            page.evaluate("document.activeElement.blur()")
        rest = self.inks(page, dpr, write=page.get_attribute("#search-q", "placeholder"))
        self.assertLessEqual(abs(rest["field"] - rest["other"]), 0.5, ("placeholder", rest))
        if rest["hint"] is not None:
            self.assertLessEqual(abs(rest["hint"]), 0.5, ("hint", rest))
        caps = self.inks(page, dpr, typed="H1080", write="H1080")
        self.assertLessEqual(abs(caps["field"] - caps["other"]), 0.5, ("capitals and digits", caps))
        hangul = self.inks(page, dpr, typed="원고")
        self.assertLessEqual(abs(hangul["field"] - hangul["tab"]), 0.5, ("Hangul", hangul))

    def test_the_fields_text_is_on_its_neighbours_line_at_every_scale_factor(self):
        """A mouse desktop at device scale factors 1, 1.25, 1.5 and 2, in the bundled Pretendard."""
        for dpr in (1, 1.25, 1.5, 2):
            with self.subTest(scale=dpr):
                self.assert_on_the_rows_line(device(1440, 900, touch=False, dpr=dpr), dpr)

    def test_the_fields_text_is_on_its_neighbours_line_in_fallback_fonts(self):
        """The same with the system's sans-serif (the font stack's last resort) and monospace (metrics far from it) in
        Pretendard's place, at scale factors 1 and 2."""
        for font in ("sans-serif", "monospace"):
            for dpr in (1, 2):
                with self.subTest(font=font, scale=dpr):
                    self.assert_on_the_rows_line(device(1440, 900, touch=False, dpr=dpr), dpr, init=FONT % font)

    def test_the_fields_text_is_on_its_neighbours_line_on_touch(self):
        """A touch tablet's bar (16px text in the field beside 12px labels) at scale factors 2 and 3."""
        for dpr in (2, 3):
            with self.subTest(scale=dpr):
                self.assert_on_the_rows_line(device(768, 1024, dpr=dpr), dpr)

    def test_on_touch_the_layout_is_exact_and_the_paint_within_one_device_pixel(self):
        """16px text in the field beside 12px labels (a touch tablet's bar) and in the phone's row, at scale factors 1,
        1.25, 1.5 and 2. In layout - before painting - the field's cap-height centre is the trimmed reference's (the
        labels' line, the field's middle on the phone) within 0.1px. Painted, the text and the labels are snapped to
        device pixels each in its own way, so the ink centres agree within one device pixel."""
        layout = """() => {const q = document.querySelector('#search-q').getBoundingClientRect(), p = document.querySelector('#search-probe'), R = document.querySelector('#search-ref-row').getBoundingClientRect();
          const base = p.firstElementChild.getBoundingClientRect().bottom - p.getBoundingClientRect().top, own = document.querySelector('#search-ref-own').getBoundingClientRect().height;
          return (q.top + base - own / 2) - (R.top + R.bottom) / 2;}"""
        for name, (w, h) in (("tablet 768x1024", (768, 1024)), ("phone 390x844", (390, 844))):
            for dpr in (1, 1.25, 1.5, 2):
                with self.subTest(viewport=name, scale=dpr):
                    page = self.view(device(w, h, dpr=dpr))
                    if name.startswith("phone"):
                        self.disclose(page)
                    page.fill("#search-q", "H1080")
                    page.evaluate("document.activeElement.blur()")
                    settle(page)
                    self.assertLessEqual(abs(page.evaluate(layout)), 0.1)
                    if name.startswith("tablet"):
                        caps = self.inks(page, dpr, typed="H1080", write="H1080")
                        self.assertLessEqual(abs(caps["field"] - caps["other"]), 1 / dpr + 0.01, caps)


class SearchTouch(SearchBase):
    """Coarse pointers: targets and text size."""

    def test_every_search_target_answers_44px_and_the_field_types_at_16px(self):
        """On each touch viewport, with a query: the field, previous, next and close each answer at least 44x44px
        while drawn smaller - the three buttons at one height, the field's inside (34px in a bar, the 36px row on a
        phone) - and the input's text is 16px so that focusing it does not zoom the page."""
        for name, dev in list(BARS.items())[1:] + list(PHONES.items()):
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.search(page, "tide")
                self.assertEqual(page.evaluate(MISSES_44, "#search-field,#search-prev,#search-next,#search-close"), [])
                drawn = page.evaluate(
                    "['#search-prev','#search-next','#search-close'].map(s=>document.querySelector(s).getBoundingClientRect().height)"
                )
                self.assertEqual(drawn, [36 if name in PHONES else 34] * 3)
                self.assertEqual(
                    page.evaluate("getComputedStyle(document.querySelector('#search-q')).fontSize"), "16px"
                )


class SearchPhone(SearchBase):
    """The phone band (docs/handbook/viewer.md §본문 검색): no field at rest, a row that replaces the bottom bar while
    searching."""

    @staticmethod
    def free(page):
        """The PDF's visible height: from under the stripe to the top of whatever stands at the screen's bottom (the
        sheet, or the search row over it)."""
        return page.evaluate(
            """() => {const top = document.querySelector('#doc-nav').getBoundingClientRect().bottom, nav = document.querySelector('.search-open #doc-search');
              const tops = [document.querySelector('#right').getBoundingClientRect().top]; if (nav && nav.getClientRects().length) tops.push(nav.getBoundingClientRect().top);
              return Math.min(...tops) - top;}"""
        )

    def test_phone_navigation_and_search_return_to_their_header_buttons(self):
        page = self.view(next(iter(PHONES.values())))
        for trigger, target in (("#phone-doc", "#nav-sheet"), ("#search-open", "#search-q")):
            page.focus(trigger)
            page.keyboard.press("Enter")
            page.wait_for_selector(target)
            page.keyboard.press("Escape")
            page.wait_for_selector(trigger + ":focus")
            settle(page)
            self.assertFalse(page.is_visible(target))

    def test_at_rest_the_phone_search_uses_a_single_header_icon(self):
        """The field only takes room once opened. The header and sheet remain available at rest."""

        for name, dev in PHONES.items():
            with self.subTest(viewport=name):
                page = self.view(dev)
                self.assertTrue(page.is_visible("#doc-nav #search-open"))
                self.assertFalse(page.is_visible("#search-q"))
                self.assertEqual(self.free(page), dev["viewport"]["height"] - 48 - 53)

    def test_the_navigation_sheets_row_discloses_the_field_in_place_of_the_bar(self):
        """The navigation sheet's [본문 검색] row closes the sheet and puts the field with a close button where the bar
        was - same height, so the PDF keeps its visible height - with the focus in the field; a query adds one 36px
        row, 8px above it, that holds the count and the two arrows and nothing else, both rows inside the 12px edge
        lines with nothing spilling sideways; [검색 닫기] brings the bar back and the focus to the position button."""
        for name, dev in PHONES.items():
            with self.subTest(viewport=name):
                page = self.view(dev)
                rest = self.free(page)
                self.disclose(page)
                self.assertEqual(self.free(page), rest)
                self.assertTrue(page.is_visible("#search-close"))
                self.assertFalse(page.is_visible("#search-prev"))
                self.assertFalse(
                    page.evaluate(
                        "(()=>{const b=document.querySelector('#btn-pos').getBoundingClientRect(); return document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)===document.querySelector('#btn-pos');})()"
                    )
                )
                self.search(page, "tide")
                self.assertEqual(self.free(page), rest - 44)
                row = page.evaluate(
                    """() => {const R = s => document.querySelector(s).getBoundingClientRect(), f = R('#search-field'), n = R('#search-nav'), c = R('#search-close');
                      return {above: n.bottom <= f.top + 0.01, h: n.height, shown: [...document.querySelector('#search-nav').children].filter(e => e.getClientRects().length).map(e => e.id),
                        field: f.height, closeRow: Math.abs((c.top + c.bottom) / 2 - (f.top + f.bottom) / 2),
                        edges: [f.left, innerWidth - c.right, n.left, innerWidth - n.right], spill: (d=>d.scrollWidth-d.clientWidth)(document.documentElement)};}"""
                )
                self.assertEqual(
                    row,
                    {
                        "above": True,
                        "h": 36,
                        "shown": ["search-count", "search-prev", "search-next"],
                        "field": 36,
                        "closeRow": 0,
                        "edges": [12, 12, 12, 12],  # both rows start and end on the phone's 12px edge line
                        "spill": 0,
                    },
                )
                page.tap("#search-close")
                settle(page)
                self.assertTrue(page.is_visible("#doc-nav #search-open"))
                self.assertEqual(self.free(page), rest)
                self.assertEqual(page.evaluate("document.activeElement.id"), "btn-pos")

    def test_an_empty_row_folds_when_the_page_is_tapped_and_a_row_with_a_query_stays(self):
        """With nothing typed, a tap on the PDF folds the search row away and the bar is back; with a query the row
        stays through a tap on the PDF, so the hits can be read with the arrows at hand."""
        page = self.view(PHONES["phone 390x844"])
        self.disclose(page)
        page.touchscreen.tap(195, 300)
        settle(page)
        self.assertTrue(page.is_visible("#doc-nav #search-open"))
        self.assertTrue(page.is_visible("#btn-pos"))
        self.search(page, "tide")
        page.touchscreen.tap(195, 300)
        settle(page)
        self.assertTrue(page.is_visible("#search-q"))
        self.assertEqual(self.count(page), "1/7")

    def test_a_hit_is_shown_above_the_search_row(self):
        """Stepping to a hit near a page's foot scrolls it into the part of the PDF the search row does not cover."""
        page = self.view(PHONES["phone 390x844"])
        self.search(page, "ebb")
        cur = self.current(page)
        self.assertEqual((cur["page"], [b["shows"] for b in cur["boxes"]]), (3, [True]))
        self.assertLessEqual(
            cur["boxes"][0]["bottom"],
            page.evaluate("document.querySelector('#doc-search').getBoundingClientRect().top"),
        )

    def test_a_phone_draft_survives_a_search(self):
        """With a region picked by a long press and a note half written in the sheet's composer, a search opened from
        the navigation sheet and closed again leaves the composer open with the note as typed and the sheet up."""
        page = self.view(PHONES["phone 390x844"])
        cdp = page.context.new_cdp_session(page)
        point = [{"x": 150, "y": 250}]
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point})
        page.wait_for_selector("#sel-pop", state="visible", timeout=8000)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_function("document.querySelector('#c-loc').textContent.trim()!==''", timeout=8000)
        settle(page)
        page.tap("[data-act=pop-more]")
        page.fill("#note", "휴대폰 초안")
        page.evaluate("document.activeElement.blur()")
        settle(page)
        self.search(page, "tide")
        page.tap("#search-close")
        settle(page)
        self.assertEqual(page.input_value("#note"), "휴대폰 초안")
        self.assertTrue(page.is_visible("#composer"))
        self.assertTrue(page.is_visible("#note"))


class SearchAccessible(SearchBase):
    """Names, roles and what is announced."""

    def test_the_search_is_a_landmark_with_a_labelled_field_and_named_buttons(self):
        """A search landmark named 본문 검색 holds a search box of the same name - from a real <label>, and with nothing
        else in its name - and the previous, next and close buttons carry their names; in English every name is
        English."""
        for lang, names in (
            ("ko", ["본문 검색", "이전 결과", "다음 결과", "검색 닫기"]),
            ("en", ["Search the text", "Previous result", "Next result", "Close search"]),
        ):
            with self.subTest(lang=lang):
                page = self.view(lang=lang)
                self.search(page, "tide")
                landmark = page.get_by_role("search", name=names[0], exact=True)
                self.assertEqual(landmark.count(), 1)
                self.assertEqual(landmark.get_by_role("searchbox", name=names[0], exact=True).count(), 1)
                for name in names[1:]:
                    self.assertEqual(landmark.get_by_role("button", name=name, exact=True).count(), 1, name)
                self.assertEqual(page.evaluate("document.querySelector('#search-q').labels.length"), 1)

    def test_the_result_is_announced_politely_once_it_is_known(self):
        """A polite live region says the place among the hits and the page once every page has been read, the new
        place after a step, and that there is none for a query without hits; the count on screen is not read twice."""
        page = self.view()
        live = page.evaluate(
            "(()=>{const e=document.querySelector('#search-sr'); return [e.getAttribute('role'),e.getAttribute('aria-live'),document.querySelector('#search-count').getAttribute('aria-hidden')];})()"
        )
        self.assertEqual(live, ["status", "polite", "true"])
        self.search(page, "tide")
        self.assertEqual(self.said(page), "7개 중 1번째 · 1쪽")
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
        self.assertEqual(self.said(page), "7개 중 4번째 · 2쪽")
        self.search(page, "nothing here")
        self.assertEqual(self.said(page), "결과 없음")
        english = self.view(lang="en")
        self.search(english, "tide")
        self.assertEqual(self.said(english), "1 of 7 · page 1")


# ---------------------------------------------------------------- the section strip over an outline out of page order


# The section strip as drawn: the section's name and the page count.
STRIP = (
    "[document.querySelector('#section-current').textContent, document.querySelector('#section-page-t').textContent]"
)
# True once the document's pane has kept its scroll position for three frames in a row: a smooth scroll has ended. Polled
# on every animation frame (wait_for_function's default), so the count is of frames.
SCROLL_STILL = """() => {const w = window, t = document.querySelector('#left').scrollTop;
  w.__stillFrames = w.__stillTop === t ? (w.__stillFrames || 0) + 1 : 0; w.__stillTop = t; return w.__stillFrames >= 3;}"""


# Picks entry i in the outline and, in the same task - before the smooth scroll it starts has moved the pages at all -
# does what `how` names: the reader's wheel, a scrolling key or a press on the pages, a new window size, or a second pick
# (entry 8); then, given `away`, puts page `away`'s top at the top of the pane at once, as the reader's own scroll does.
PICK_AND = """([i, how, away]) => {
  const L = document.querySelector('#left'), row = n => document.querySelector('#outline-items button[data-index="' + n + '"]');
  row(i).click();
  if (how === 'scroll') L.dispatchEvent(new PointerEvent('pointermove', {buttons: 1, bubbles: true}));   // a scroll bar dragged
  if (how === 'wheel') L.dispatchEvent(new WheelEvent('wheel', {deltaY: 120, bubbles: true}));
  if (how === 'key') {document.activeElement.blur(); document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 'PageDown', bubbles: true}));}
  if (how === 'press') L.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
  if (how === 'resize') dispatchEvent(new Event('resize'));
  if (how === 'pick') row(8).click();
  if (away) L.scrollTop += document.getElementById('p' + away).getBoundingClientRect().top - L.getBoundingClientRect().top;
}"""
# Picks entry i in the outline and keeps the viewer busy for twice the time a pick waits for the pages to move
# (OUTLINE_PICK_SETTLE_MS), as a loaded machine or a long redraw does: at once, before the smooth scroll's first frame, or
# given `at`, in the scroll event that first shows page `at`'s top in the pane, half way there. The browser goes on with
# the scroll meanwhile, and the viewer hears of it only in a frame after the busy task, after the wait has run out.
PICK_BUSY = """([i, at]) => {
  const L = document.querySelector('#left'), busy = () => {const end = performance.now() + 2 * OUTLINE_PICK_SETTLE_MS; while (performance.now() < end);};
  if (at) {const hold = () => {if (document.getElementById('p' + at).getBoundingClientRect().top < L.getBoundingClientRect().top) return;
    L.removeEventListener('scroll', hold); busy();}; L.addEventListener('scroll', hold);}
  document.querySelector('#outline-items button[data-index="' + i + '"]').click();
  if (!at) busy();
}"""
# Picks entry i in the outline and keeps the pages' scroll events from the viewer for twice the time a pick waits for the
# pages to move (OUTLINE_PICK_SETTLE_MS), then tells it of the scroll with one: the frame that carries them comes late, as
# on a loaded machine, and the viewer's timers run before it.
PICK_HELD = """i => {
  const L = document.querySelector('#left'), wait = 2 * OUTLINE_PICK_SETTLE_MS, until = performance.now() + wait;
  const hold = e => {if (e.target === L && performance.now() < until) e.stopImmediatePropagation();};
  addEventListener('scroll', hold, true);
  setTimeout(() => {removeEventListener('scroll', hold, true); L.dispatchEvent(new Event('scroll'));}, wait);
  document.querySelector('#outline-items button[data-index="' + i + '"]').click();
}"""
# Picks entry i in the outline, and in the scroll event that first shows page 7's top in the pane - half way from page 10
# to page 5 - page 1 grows by 60px and the reading spot is put back (restoreAnchor), as a build landing in the middle of a
# jump does: the write stops the glide there, and the jump's settling (layout/flow-scroll.ts arrivalSettle) takes the pages on once the
# glide guard is down. Given `growing`, the pages' column then changes height on every frame, below the pages on screen (a
# far line drawn at its new height), until the guard has been down for twice the time a pick waits for the pages to move
# (OUTLINE_PICK_SETTLE_MS): the settling waits for the column to keep still, so the pages rest on page 7 meanwhile.
PICK_STOPPED = """([i, growing]) => {
  const L = document.querySelector('#left'), first = document.getElementById('p1').parentElement;
  const last = [...document.querySelectorAll('#doc .pgw')].pop();
  let n = 0, down = 0;
  const grow = () => {last.style.paddingBottom = (n++ % 2) + 'px';
    if (JUMP_TARGET !== null || isAutoScrolling()) down = 0; else if (!down) down = performance.now();
    if (!down || performance.now() - down < 2 * OUTLINE_PICK_SETTLE_MS) requestAnimationFrame(grow);};
  const stop = () => {if (document.getElementById('p7').getBoundingClientRect().top < L.getBoundingClientRect().top) return;
    L.removeEventListener('scroll', stop); const a = topAnchor();
    first.style.paddingBottom = (parseFloat(first.style.paddingBottom || '0') + 60) + 'px'; restoreAnchor(a);
    if (growing) grow();};
  L.addEventListener('scroll', stop);
  document.querySelector('#outline-items button[data-index="' + i + '"]').click();
}"""


class HitInAJump(SearchBase):
    """A search's first hit is shown when the PDF's text has been read as far as it, with no input before it, and that can be in
    the middle of a jump the person started meanwhile (layout/flow-scroll.ts arrivalSettle, endJumpForScroll)."""

    def setUp(self):
        """Fourteen long pages, so the jump from page 1 to page 14 is far."""
        super().setUp()
        put_build(self.doc, build_dir(self.doc).name, search_pdf(long_pages(14)), 14)

    def test_a_hit_that_lands_on_a_jump_s_way_stays_on_screen(self):
        """The search for page 2's marker waits for the text; page 14 is picked from the page list, and the text comes once
        the pages have left page 2 behind. The hit is shown and stays, clear of the bars: the settling took the pages on to page
        14 with the hit off the screen, and a glide stopped by the write ran on and put it under the section strip."""
        page = self.view()
        gate_text(page)
        self.disclose(page)
        page.fill("#search-q", "marker2")
        page.wait_for_function("__text.held.size>0")
        page.evaluate("""() => {const L = $('#left'), far = document.getElementById('p4').offsetTop,
          go = () => {if (L.scrollTop < far) return; L.removeEventListener('scroll', go); __text.all();};
          L.addEventListener('scroll', go);}""")
        page.locator("#section-page").click()
        page.locator('#page-pop [data-act="page-go"][data-page="14"]').click()
        page.wait_for_function(COUNTED, timeout=20000)
        page.wait_for_function("()=>SEARCH.cur&&SEARCH.cur.page===2")
        settle(page)
        self.assertIsNone(page.evaluate("()=>JUMP_TARGET"))
        self.assertTrue(all(b["shows"] for b in self.current(page)["boxes"]), self.current(page))


class SectionStripOutlineOrder(SearchBase):
    """The section strip and the outline's highlight on a document whose outline is not in page order (issue #279): a
    figure set's outline grouped by status (STATUS_OUTLINE). The strip named the last entry in the outline's order that
    points at or before the page - page 2's candidate on page 3 - because it took the outline to be in page order."""

    def setUp(self):
        """The manuscript's build is the ten-page PDF with the status outline."""
        super().setUp()
        put_build(
            self.doc,
            build_dir(self.doc).name,
            search_pdf(long_pages(STATUS_PAGES), outline=STATUS_OUTLINE),
            STATUS_PAGES,
        )

    def outlined(self, dev=DESKTOP):
        """The viewer on the desktop (dev) with the outline read and drawn."""
        page = self.view(dev)
        page.wait_for_function("OUTLINE_ENTRIES.length===%d" % len(STATUS_OUTLINE))
        settle(page)
        return page

    @staticmethod
    def scroll_to(page, n, frac=0.0):
        """Scroll the pane at once, as a wheel or the scroll bar does, so that the point frac of page n's height is at its
        top; wait until the scroll has been answered."""
        page.evaluate(
            """([n, f]) => {const L = document.querySelector('#left'), p = document.getElementById('p' + n).getBoundingClientRect();
              L.scrollTop += p.top - L.getBoundingClientRect().top + f * p.height;}""",
            [n, frac],
        )
        settle(page)

    def test_scrolling_names_the_entry_of_the_page_being_read(self):
        """Scrolled to the top and to the middle of each page, down from page 1 and up from page 10, the strip names the
        page's own entry (STATUS_OWN) - [본문] FP1 on page 3, not page 2's [후보] D4-scale; [본문] P2 on page 8 and [본문]
        P4 on page 9, not page 7's [후보] FP5-three-decisions - and the outline highlights that entry."""
        page = self.outlined()
        for order in (range(1, STATUS_PAGES + 1), range(STATUS_PAGES, 0, -1)):
            for n in order:
                for frac in (0.0, 0.5):
                    with self.subTest(page=n, frac=frac, down=order.start == 1):
                        self.scroll_to(page, n, frac)
                        self.assertEqual(page.evaluate(STRIP), [STATUS_OWN[n], "%d / %d쪽" % (n, STATUS_PAGES)])
                        self.assertEqual(
                            page.evaluate("document.querySelector('#outline-items .ol-active .ol-name').textContent"),
                            STATUS_OWN[n],
                        )

    def test_an_outline_click_names_the_entry_clicked_until_the_reader_leaves_its_page(self):
        """Each entry clicked in the outline's order, from page 10: once the page has scrolled there, the strip names the
        entry clicked - also [후보] A5, which shares page 5's top with [채택] A5 - and the outline highlights it. Leaving
        page 5 and coming back, the strip names the page's own entry again."""
        page = self.outlined()
        self.scroll_to(page, STATUS_PAGES)
        for i, (title, n) in enumerate(STATUS_OUTLINE):
            with self.subTest(entry=title):
                page.click('#outline-items button[data-index="%d"]' % i)
                page.wait_for_function(
                    "document.querySelector('#section-page-t').textContent===%s"
                    % json.dumps("%d / %d쪽" % (n, STATUS_PAGES))
                )
                page.wait_for_function(SCROLL_STILL)
                settle(page)
                self.assertEqual(page.evaluate(STRIP), [title, "%d / %d쪽" % (n, STATUS_PAGES)])
                self.assertEqual(
                    page.evaluate("document.querySelector('#outline-items .ol-active').dataset.index"), str(i)
                )
        self.assertEqual(page.evaluate(STRIP)[0], "[후보] C10")
        page.click('#outline-items button[data-index="7"]')  # [후보] A5
        page.wait_for_function("document.querySelector('#section-page-t').textContent==='5 / %d쪽'" % STATUS_PAGES)
        page.wait_for_function(SCROLL_STILL)
        settle(page)
        self.assertEqual(page.evaluate(STRIP)[0], "[후보] A5")
        self.scroll_to(page, 6)
        self.assertEqual(page.evaluate(STRIP)[0], "[후보] C6")
        self.scroll_to(page, 5)
        self.assertEqual(page.evaluate(STRIP)[0], "[채택] A5")

    def still(self, page):
        """Wait until the pages have stopped scrolling and the viewer has answered (its pick wait included)."""
        page.wait_for_function(SCROLL_STILL)
        settle(page)

    def test_a_pick_whose_scroll_ends_elsewhere_is_not_named_on_a_later_visit(self):
        """[후보] A5 (page 5) picked from page 10, and before its scroll gets there the scroll ends on page 8 - the reader
        scrolled, wheeled, pressed a key or the pages, or the window changed size - or a second pick takes the reader to
        page 6. Coming to page 5 later by hand, the strip names the page's own entry, [채택] A5: the pick that never got
        there is gone."""
        page = self.outlined()
        for how, away in (("scroll", 8), ("wheel", 8), ("key", 8), ("press", 8), ("resize", 8), ("pick", None)):
            with self.subTest(how=how):
                self.scroll_to(page, STATUS_PAGES)
                page.evaluate(PICK_AND, [7, how, away])
                self.still(page)
                self.assertEqual(
                    page.evaluate(STRIP),
                    ["[후보] C6" if how == "pick" else "[본문] P2", "%d / %d쪽" % (away or 6, STATUS_PAGES)],
                )
                self.scroll_to(page, 5)
                self.assertEqual(page.evaluate(STRIP)[0], "[채택] A5")

    def test_the_reader_taking_over_lets_go_of_a_pick_on_its_way(self):
        """[후보] A5 picked from page 10 and, before its scroll has moved, a wheel, a scrolling key or a press on the
        pages: the reader has taken over, so where the scroll ends - on page 5 here, since these stand-in events do not
        stop it - the strip names the page's own entry, [채택] A5, not the pick."""
        page = self.outlined()
        for how in ("wheel", "key", "press"):
            with self.subTest(how=how):
                self.scroll_to(page, STATUS_PAGES)
                page.evaluate(PICK_AND, [7, how, None])
                self.still(page)
                self.assertEqual(page.evaluate(STRIP), ["[채택] A5", "5 / %d쪽" % STATUS_PAGES])

    def test_a_pick_whose_scroll_the_viewer_hears_of_late_is_named_where_it_lands(self):
        """[후보] A5 picked from page 10, and the viewer hears of the scroll later than a pick waits for the pages to move:
        it is busy right after the click, before the scroll's first frame, or half way, on page 7; with reduced motion,
        where the jump is instant and over at once, the frame that tells of it comes after that wait. A busy machine showed
        page 5's own [채택] A5 where the pages landed: the wait ran out before the scroll's first frame and let the pick
        go. The pages never stood still short of page 5, so the strip names the entry picked, [후보] A5."""
        pages = {"smooth": self.outlined(), "reduce": self.outlined(dict(DESKTOP, reduced_motion="reduce"))}
        self.assertEqual(pages["reduce"].evaluate("scrollMotion()"), "auto")
        late = (("smooth", "busy at once", PICK_BUSY, [7, None]), ("smooth", "busy half way", PICK_BUSY, [7, 7]))
        for motion, how, pick, arg in late + (("reduce", "frame held", PICK_HELD, 7),):
            with self.subTest(motion=motion, late=how):
                page = pages[motion]
                self.scroll_to(page, STATUS_PAGES)
                page.evaluate(pick, arg)
                page.wait_for_function(
                    "document.querySelector('#section-page-t').textContent==='5 / %d쪽'" % STATUS_PAGES
                )
                self.still(page)
                self.assertEqual(page.evaluate(STRIP), ["[후보] A5", "5 / %d쪽" % STATUS_PAGES])
                self.assertEqual(
                    page.evaluate("document.querySelector('#outline-items .ol-active').dataset.index"), "7"
                )

    def test_a_pick_whose_glide_stops_on_the_way_is_named_where_the_settling_takes_it(self):
        """[후보] A5 picked from page 10, and half way, on page 7, a write that keeps the view stops the glide (a build
        landing in the middle of the jump); the second time the pages' column then goes on changing height for a while, so
        the settling waits. The pages stand still on page 7 for longer than a pick waits, but the jump is not over: its
        settling takes them on to page 5, and there the strip names the entry picked, [후보] A5."""
        page = self.outlined()
        for growing in (False, True):
            with self.subTest(column="growing" if growing else "still"):
                self.scroll_to(page, STATUS_PAGES)
                page.evaluate(PICK_STOPPED, [7, growing])
                page.wait_for_function(
                    "document.querySelector('#section-page-t').textContent==='5 / %d쪽'" % STATUS_PAGES
                )
                self.still(page)
                self.assertEqual(page.evaluate(STRIP), ["[후보] A5", "5 / %d쪽" % STATUS_PAGES])


# A manuscript's headings inside their pages: 'Foot of page k.' stands at 300pt (its top at 312) on each page of
# long_pages(4), and two destinations sit low on pages 3 and 4 (90pt from the bottom); page 4 also has an entry for the whole
# page (Fit). Every entry is (title, page, top in points from the page's bottom or None).
INSIDE_OUTLINE = [
    ("Section 1", 1, 740),
    ("Foot of page 1", 1, 312),
    ("Section 2", 2, 740),
    ("Foot of page 2", 2, 312),
    ("Low on page 3", 3, 90),
    ("Page 4", 4, None),
    ("Low on page 4", 4, 90),
]
# Where page n's point `top` (in points from its bottom, of 792) is on screen, how far under the top of the document's
# pane, and the pane's height: read from the page's box, not from the viewer's own numbers.
UNDER_TOP = """([n, top]) => {const L = document.querySelector('#left').getBoundingClientRect(), r = document.getElementById('p' + n).getBoundingClientRect();
  return {under: r.top + (1 - top / 792) * r.height - L.top, pane: L.height};}"""


class OutlinePickScroll(SearchBase):
    """Where an outline pick takes the pages (docs/handbook/viewer.md §모바일 레이아웃 under 목차에서 고르기): a heading
    with a place inside its page to just under the top of the PDF area, a whole-page entry to its page's top."""

    def setUp(self):
        """The manuscript's build is long_pages(4) with INSIDE_OUTLINE."""
        super().setUp()
        put_build(self.doc, build_dir(self.doc).name, search_pdf(long_pages(4), outline=INSIDE_OUTLINE), 4)

    def pick(self, page, i):
        """Click entry i in the outline and wait until its scroll is over and the viewer has answered."""
        n = INSIDE_OUTLINE[i][1]
        page.click('#outline-items button[data-index="%d"]' % i)
        page.wait_for_function("document.querySelector('#section-page-t').textContent==='%d / 4쪽'" % n)
        page.wait_for_function(SCROLL_STILL)
        settle(page)

    def test_the_mouse_overlay_stays_open_for_successive_section_jumps(self):
        page = self.view({"viewport": {"width": 1070, "height": 900}})
        page.click("#nav-toc-toggle")
        for index in (2, 0):
            self.pick(page, index)
            self.assertTrue(page.is_visible("#outline"))
            self.assertEqual(page.get_attribute("#nav-toc-toggle", "aria-expanded"), "true")
        page.click("#nav-toc-toggle")
        self.assertFalse(page.is_visible("#outline"))

    def test_a_heading_inside_its_page_lands_just_under_the_top(self):
        """Picked in a jumbled order from page 4: each heading with a place on its page stands 0-16px under the top of
        the pane - in view, at the top, not 60-90% down the page or under the pane's bottom as at the page's top - and
        the strip names it with its page. A heading low on its page stands no lower than the reading line (a quarter of
        the pane, at most 160px), so that the line still falls on its page; so does one the document's end keeps from
        rising further. The whole-page entry puts its page's top at the pane's top."""
        page = self.view()
        page.wait_for_function("OUTLINE_ENTRIES.length===%d" % len(INSIDE_OUTLINE))
        settle(page)
        page.evaluate("document.getElementById('p4').scrollIntoView()")
        settle(page)
        for i in (4, 1, 3, 0, 6, 5, 2):
            title, n, top = INSIDE_OUTLINE[i]
            with self.subTest(entry=title):
                self.pick(page, i)
                at = page.evaluate(UNDER_TOP, [n, 792 if top is None else top])
                if top is None:
                    self.assertAlmostEqual(at["under"], 0, delta=1, msg=at)
                else:
                    self.assertGreaterEqual(at["under"], 0, at)
                    self.assertLessEqual(at["under"], 16 if top > 90 else min(160, at["pane"] / 4), at)
                self.assertEqual(page.evaluate(STRIP), [title, "%d / 4쪽" % n])


class OutlinePickFigure(SearchBase):
    """A figure document's pages are its figures: a pick lands on its page's top even when its destination sits inside
    the page."""

    def setUp(self):
        """The manuscript, the figure document and a view-only PDF; the figure's two-page build carries an outline whose
        destinations sit 60% down their pages."""
        super().setUp()
        docs = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        self.addCleanup(ps.APP.set_docs, None)
        outline = [("B2 calendar", 1, 312), ("B3 review flow", 2, 312)]
        put_build(docs[1], helpers_figure.BUILD1, search_pdf(long_pages(2), outline=outline), 2)

    def test_a_pick_lands_on_its_page_s_top(self):
        """Each figure picked: its page's top at the pane's top, and the strip names it."""
        page = self.view(hash_="#doc=fig")
        page.wait_for_function("DOC==='fig'&&OUTLINE_ENTRIES.length===2")
        settle(page)
        for i, (title, n) in ((1, ("B3 review flow", 2)), (0, ("B2 calendar", 1))):
            with self.subTest(entry=title):
                page.click('#outline-items button[data-index="%d"]' % i)
                page.wait_for_function("document.querySelector('#section-page-t').textContent==='%d / 2쪽'" % n)
                page.wait_for_function(SCROLL_STILL)
                settle(page)
                self.assertAlmostEqual(page.evaluate(UNDER_TOP, [n, 792])["under"], 0, delta=1)
                self.assertEqual(page.evaluate(STRIP)[0], title)

    def test_a_pick_of_a_page_with_a_figure_body_lands_on_its_figure_then_on_its_top(self):
        """Page 1's map names its figure body 60% down the page (docs/handbook/viewer.md §그림 쪽 도착): its entry
        arrives at the figure (figureTop), picked again at the page's top, and once more at the figure; the strip
        names it each time."""
        copy = Path(ps.APP.docs[1].dir) / helpers_figure.BUILD1 / helpers_figure.FIGMAP_NAME
        fmap = json.loads(copy.read_text("utf-8"))
        fmap["pages"][0]["elements"].append({"id": "B2/@figure", "parent": "B2", "frac": [0.06, 0.6, 0.88, 0.3]})
        copy.write_text(json.dumps(fmap, ensure_ascii=False), "utf-8")
        page = self.view(hash_="#doc=fig")
        page.wait_for_function("DOC==='fig'&&OUTLINE_ENTRIES.length===2")
        settle(page)
        for want in ("figure", "top", "figure"):
            with self.subTest(press=want):
                page.click('#outline-items button[data-index="0"]')
                page.wait_for_function(SCROLL_STILL)
                settle(page)
                if want == "top":
                    self.assertAlmostEqual(page.evaluate(UNDER_TOP, [1, 792])["under"], 0, delta=1)
                else:
                    got = page.evaluate("()=>[document.querySelector('#left').scrollTop, figureTop(1)]")
                    self.assertLessEqual(abs(got[0] - got[1]), 2, got)
                self.assertEqual(page.evaluate(STRIP), ["B2 calendar", "1 / 2쪽"])


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
