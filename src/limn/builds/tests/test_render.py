"""limn.builds.page_publication_service.render_pages and limn.builds.png_parse - the page images of one build.

A build draws every page with its own pdftoppm process (a bounded pool) and turns each page's PPM into a PNG with the
standard library. The images must stay what `pdftoppm -png` made before, pixel for pixel and name for name, and a page
that cannot be drawn must fail the whole build without leaving a page folder a client could reach.

The real-poppler cases carry the `tex` marker (needs_tex); the rest use small pdfinfo/pdftoppm stand-ins on PATH.

Run: uv run pytest -q src/limn/builds/tests/test_render.py
"""

import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

from limn.builds import (
    build_history_parse,
    document_store,
    page_drawing_service,
    page_folder_store,
    page_publication_service,
    png_parse,
)
from limn.builds.values import PagesDrawn, PagesNotRendered
from limn.runtime.documents import DrawnMemo

from helpers import needs_tex
from helpers_crash import Flushes


@dataclass
class RenderDoc:
    """The part of a document render_pages reads: its state folder, PDF copy name and build state."""

    dir: Path
    pdf_name: str = "main.pdf"
    bstate: dict = field(default_factory=lambda: {"state": "running"})
    bstate_lock: threading.Lock = field(default_factory=threading.Lock)
    builds_lock: threading.Lock = field(default_factory=threading.Lock)
    holds_lock: threading.Lock = field(default_factory=threading.Lock)
    drawn: DrawnMemo = field(default_factory=DrawnMemo)


def rect_pdf(pages: int, size: tuple[int, int] = (200, 300)) -> bytes:
    """A valid PDF of `pages` pages of `size` points, each with a filled box and a stroked diagonal at a place and in a
    colour of its own (so page order shows in the pixels) - no fonts, so poppler draws it the same everywhere."""
    w, h = size
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for i in range(pages):
        stream = b"%.2f %.2f %.2f rg %d %d 40 30 re f %.2f 0 0 RG 3 w 5 5 m %d %d l S" % (
            (i * 0.37) % 1,
            (i * 0.61) % 1,
            (i * 0.13) % 1,
            10 + (i * 13) % (w - 60),
            10 + (i * 29) % (h - 50),
            (i * 0.29) % 1,
            w - 5,
            h - 5 - i,
        )
        kids.append(len(objs) + 1)
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R >>" % (w, h, len(objs) + 2))
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), pages)
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return bytes(out)


def edited(pdf: bytes, page: int) -> bytes:
    """A rect_pdf whose page `page` has a thicker diagonal; every byte stays where it is."""
    parts = pdf.split(b" RG 3 w ")
    return b" RG 3 w ".join(parts[:page]) + b" RG 5 w " + b" RG 3 w ".join(parts[page:])


def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """The (type, body) chunks of a PNG, each CRC checked; fails on a bad signature or CRC."""
    assert data[:8] == png_parse.PNG_SIGNATURE, "not a PNG"
    out, i = [], 8
    while i < len(data):
        (n,) = struct.unpack(">I", data[i : i + 4])
        kind, body = data[i + 4 : i + 8], data[i + 8 : i + 8 + n]
        (crc,) = struct.unpack(">I", data[i + 8 + n : i + 12 + n])
        assert crc == zlib.crc32(kind + body), "bad CRC in %r" % kind
        out.append((kind, body))
        i += 12 + n
    return out


def decode_rgb_png(data: bytes) -> tuple[int, int, bytes]:
    """(width, height, RGB pixels) of an 8-bit truecolour, non-interlaced PNG, every row filter undone - the decoder
    the pixel comparison needs, since pdftoppm's own PNGs use all five filters."""
    chunks = png_chunks(data)
    w, h, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    assert (depth, ctype, interlace) == (8, 2, 0), (depth, ctype, interlace)
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    stride, bpp = w * 3, 3
    prev, rows = bytearray(stride), []
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b, c = prev[x], (prev[x - bpp] if x >= bpp else 0)
            if f == 1:
                line[x] = (line[x] + a) & 0xFF
            elif f == 2:
                line[x] = (line[x] + b) & 0xFF
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 0xFF
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
            else:
                assert f == 0, "unknown filter %d" % f
        rows.append(bytes(line))
        prev = line
    return w, h, b"".join(rows)


def ppm(w: int, h: int, pixels: bytes) -> bytes:
    """A binary PPM (P6, maxval 255) of w x h RGB pixels, as pdftoppm writes it."""
    return b"P6\n%d %d\n255\n" % (w, h) + pixels


class PngFromPpm(unittest.TestCase):
    """png_parse.parse_ppm reads pdftoppm's PPM and png_parse.png_from_ppm writes it as a PNG with filter 0 and one zlib
    stream."""

    def test_a_ppm_comes_back_from_its_png_row_for_row(self):
        """The PNG holds the PPM's size (png_size reads it), a pHYs of the dpi in pixels per metre, and IDAT that
        inflates to every row behind filter byte 0 - the PPM's pixels unchanged."""
        pixels = bytes((i * 7) % 256 for i in range(5 * 3 * 3))
        img = png_parse.parse_ppm(ppm(5, 3, pixels))
        self.assertIsNotNone(img)
        data = png_parse.png_from_ppm(img, 150)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "page-1.png"
            f.write_bytes(data)
            self.assertEqual(page_folder_store.png_size(f), (5, 3))
        chunks = png_chunks(data)
        self.assertEqual([k for k, _ in chunks], [b"IHDR", b"pHYs", b"IDAT", b"IEND"])
        self.assertEqual(struct.unpack(">IIBBBBB", chunks[0][1]), (5, 3, 8, 2, 0, 0, 0))
        self.assertEqual(struct.unpack(">IIB", chunks[1][1]), (5905, 5905, 1))  # int(150 / 0.0254), as pdftoppm
        raw = zlib.decompress(chunks[2][1])
        self.assertEqual(raw, b"".join(b"\x00" + pixels[y * 15 : (y + 1) * 15] for y in range(3)))
        self.assertEqual(decode_rgb_png(data), (5, 3, pixels))

    def test_a_tall_page_is_compressed_in_pieces_into_one_stream(self):
        """A page taller than one compression piece still inflates to every row in order."""
        w, h = 3, 5000
        pixels = bytes((y * 3 + x) % 251 for y in range(h) for x in range(w * 3))
        img = png_parse.parse_ppm(ppm(w, h, pixels))
        with mock.patch.object(png_parse, "PIECE_BYTES", 64):
            data = png_parse.png_from_ppm(img, 72)
        self.assertEqual(decode_rgb_png(data), (w, h, pixels))

    def test_anything_but_an_8_bit_rgb_ppm_is_refused(self):
        """Another magic, another maxval, a zero or missing size, short or long pixel data, or no header at all are
        None - never a PNG of the wrong size."""
        good = ppm(2, 2, bytes(12))
        self.assertIsNotNone(png_parse.parse_ppm(good))
        for name, data in (
            ("grey P5", b"P5\n2 2\n255\n" + bytes(4)),
            ("16-bit", b"P6\n2 2\n65535\n" + bytes(24)),
            ("zero width", b"P6\n0 2\n255\n"),
            ("short", good[:-1]),
            ("long", good + b"\x00"),
            ("no header", b""),
            ("text", b"Syntax Error: not a PDF\n"),
            ("no size", b"P6\n255\n" + bytes(12)),
        ):
            with self.subTest(name):
                self.assertIsNone(png_parse.parse_ppm(data))

    def test_images_one_behind_the_other_are_told_apart_by_their_sizes(self):
        """What pdftoppm writes for several pages: each image comes back whole, of its own size, pixel bytes that look
        like a header included; a number of images other than the one asked for is no answer."""
        first, second = ppm(2, 2, b"P6\n9 9\n255\n!"), ppm(3, 1, bytes(range(9)))
        self.assertEqual(png_parse.split_ppms(first + second, 2), [first, second])
        for data, count in ((first + second, 1), (first + second, 3), (first + second[:-1], 2), (first + b"x", 2)):
            with self.subTest(size=len(data), count=count):
                self.assertIsNone(png_parse.split_ppms(data, count))


# pdfinfo stand-in: LIMN_TEST_PAGES pages after LIMN_TEST_PDFINFO_SLEEP seconds, or exit 1 when LIMN_TEST_PDFINFO is
# "fail"; each page a sheet of LIMN_TEST_PAPER points where that is set.
FAKE_PDFINFO = """#!/bin/sh
sleep "${LIMN_TEST_PDFINFO_SLEEP:-0}"
[ "$LIMN_TEST_PDFINFO" = fail ] && { echo "Syntax Error: broken" >&2; exit 1; }
echo "Title: x"
echo "Pages:          ${LIMN_TEST_PAGES:-3}"
[ -z "$LIMN_TEST_PAPER" ] || seq 1 "$LIMN_TEST_PAGES" | sed "s/.*/Page & MediaBox: 0 0 $LIMN_TEST_PAPER/"
"""

# pdftoppm stand-in for `pdftoppm -r DPI -f N -l M ... PDF`: a 4x2 PPM of each page from N to M on stdout. It lists the
# state folder into $LIMN_TEST_SEEN while it runs, notes "N M" in $LIMN_TEST_ASKED, counts how many copies run at once
# (max in $LIMN_TEST_MAX), and fails at page $LIMN_TEST_FAIL_PAGE, with the pages before it already written.
FAKE_PDFTOPPM = """#!/bin/sh
page=$4
mkdir -p "$LIMN_TEST_RUN"
touch "$LIMN_TEST_RUN/$page"
n=$(ls "$LIMN_TEST_RUN" | wc -l)
[ "$n" -gt "$(cat "$LIMN_TEST_MAX" 2>/dev/null || echo 0)" ] && echo "$n" > "$LIMN_TEST_MAX"
ls -a "$LIMN_TEST_DIR" >> "$LIMN_TEST_SEEN"
sleep "${LIMN_TEST_SLEEP:-0}"
rm -f "$LIMN_TEST_RUN/$page"
echo "$4 $6" >> "$LIMN_TEST_ASKED"
while [ "$page" -le "$6" ]; do
if [ "$page" = "$LIMN_TEST_FAIL_PAGE" ]; then echo "Syntax Error: page $page" >&2; exit 3; fi
printf 'P6\\n4 2\\n255\\n'
head -c 24 /dev/zero | tr '\\000' "\\\\$(printf '%03o' "$page")"
page=$((page + 1))
done
"""


class StandIns(unittest.TestCase):
    """A document whose PDF is counted and drawn by stand-ins for the poppler tools."""

    def setUp(self):
        """A state folder, a fake PDF and the stand-ins first on PATH."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.D = RenderDoc(dir=root / "state" / "docs" / "ms")
        self.D.dir.mkdir(parents=True)
        self.pdf = root / "main.pdf"
        self.pdf.write_bytes(b"%PDF-1.4 stand-in")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        for name, text in (("pdfinfo", FAKE_PDFINFO), ("pdftoppm", FAKE_PDFTOPPM)):
            (bin_dir / name).write_text(text, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.seen, self.max = root / "seen.txt", root / "max.txt"
        env = mock.patch.dict(
            os.environ,
            {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "LIMN_TEST_RUN": str(root / "running"),
                "LIMN_TEST_MAX": str(self.max),
                "LIMN_TEST_SEEN": str(self.seen),
                "LIMN_TEST_DIR": str(self.D.dir),
                "LIMN_TEST_PAGES": "3",
                "LIMN_TEST_FAIL_PAGE": "",
                "LIMN_TEST_ASKED": str(root / "asked.txt"),
                "LIMN_TEST_PAPER": "",
                "LIMN_TEST_PDFINFO": "ok",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def render(self, workers: int | None = None, **env: str) -> Path | PagesNotRendered:
        """render_pages of the fake PDF at 72 dpi with the stand-ins in the given modes."""
        with mock.patch.dict(os.environ, env):
            return page_publication_service.render_pages(self.D, self.pdf, [], 72, workers)

    def asked(self) -> list[tuple[int, int]]:
        """The first and last page of every pdftoppm that ran, by its first page."""
        lines = Path(os.environ["LIMN_TEST_ASKED"]).read_text(encoding="utf-8").splitlines()
        return sorted((int(first), int(last)) for first, last in map(str.split, lines))


class RenderWithStandIns(StandIns):
    """render_pages' contract with stand-in poppler tools: names, order, the pool bound and every failure."""

    def test_pages_are_named_as_pdftoppm_names_them(self):
        """Nine pages are page-1..page-9 and ten are page-01..page-10 - zero-padded to the page count's digits, as
        `pdftoppm -png` does (page_list sorts by name) - each the PNG of its own page's PPM."""
        for pages, names in (
            ("9", ["page-%d.png" % i for i in range(1, 10)]),
            ("10", ["page-%02d.png" % i for i in range(1, 11)]),
        ):
            with self.subTest(pages=pages):
                out = self.render(LIMN_TEST_PAGES=pages)
                self.assertIsInstance(out, Path)
                self.assertEqual(sorted(p.name for p in out.glob("page-*.png")), names)
                self.assertEqual([p["name"] for p in page_folder_store.page_list(out, 72)], names)
                last = out / names[-1]
                self.assertEqual(decode_rgb_png(last.read_bytes()), (4, 2, bytes([int(pages)]) * 24))

    def test_a_page_folder_gets_its_name_once_every_page_is_on_the_disk(self):
        """pages.cur outlives a loss of power, and a start without a build shows what it names: no page may be empty."""
        flushes, lost, real = Flushes(), [], os.rename

        def rename(source, target):
            """os.rename, after a look at what the disk has of the folder."""
            lost.append(flushes.missing(Path(source)))
            real(source, target)

        with flushes.watching(), mock.patch.object(os, "rename", rename):
            self.assertIsInstance(self.render(LIMN_TEST_PAGES="3"), Path)
        self.assertEqual(lost, [[]])

    def test_at_most_the_given_number_of_pdftoppm_run_at_once(self):
        """With a pool of 2, six pages never have more than two pdftoppm processes at once, and do overlap."""
        out = self.render(workers=2, LIMN_TEST_PAGES="6", LIMN_TEST_SLEEP="0.5")
        self.assertIsInstance(out, Path)
        self.assertEqual(int(self.max.read_text()), 2)

    def test_the_pool_is_at_most_eight_and_at_most_the_cpus_this_process_may_use(self):
        """The default pool is min(8, the CPUs of the process's affinity set) - a container or taskset narrows it below
        the machine's count - and without an affinity call min(8, os.cpu_count()), one when that is unknown too."""
        for allowed, cpus, want in ((range(64), 64, 8), (range(3), 64, 3), (range(1), 64, 1)):
            with (
                self.subTest(allowed=len(allowed)),
                mock.patch.object(os, "sched_getaffinity", return_value=set(allowed), create=True),
                mock.patch.object(os, "cpu_count", return_value=cpus),
            ):
                self.assertEqual(page_drawing_service.render_workers(), want)
        for cpus, want in ((64, 8), (8, 8), (3, 3), (1, 1), (None, 1)):
            with (
                self.subTest(cpus=cpus),
                mock.patch.object(os, "sched_getaffinity", side_effect=AttributeError, create=True),
                mock.patch.object(os, "cpu_count", return_value=cpus),
            ):
                self.assertEqual(page_drawing_service.render_workers(), want)

    def test_counting_pages_spends_the_renders_budget_not_a_fresh_one(self):
        """pdfinfo gets what is left of the render's time budget: with a one-second budget a pdfinfo that hangs ends the
        render as 'pdfinfo timed out' within that budget."""
        start = time.monotonic()
        with mock.patch.object(page_drawing_service, "RENDER_TIMEOUT_S", 1):
            out = self.render(LIMN_TEST_PDFINFO_SLEEP="5")
        self.assertIsInstance(out, PagesNotRendered)
        self.assertEqual((out.kind, out.detail), ("render", "pdfinfo timed out"))
        self.assertLess(time.monotonic() - start, 4)

    def test_a_render_past_its_time_says_the_limit_and_what_to_do(self):
        """Pages that take longer than the budget end the render with its seconds and the switch that shortens it."""
        with mock.patch.object(page_drawing_service, "RENDER_TIMEOUT_S", 1):
            out = self.render(LIMN_TEST_PAGES="2", LIMN_TEST_SLEEP="5")
        self.assertIsInstance(out, PagesNotRendered)
        self.assertIn("시간 한도(1초)", out.detail)
        self.assertIn("--dpi", out.detail)

    def test_one_failed_page_fails_the_render_and_leaves_no_page_folder(self):
        """Page 2 of 5 failing is PagesNotRendered render naming that page and pdftoppm's message; no pages-* folder
        and no half-made folder stays behind, and the pointer is untouched."""
        out = self.render(LIMN_TEST_PAGES="5", LIMN_TEST_FAIL_PAGE="2")
        self.assertIsInstance(out, PagesNotRendered)
        self.assertEqual(out.kind, "render")
        self.assertIn("page 2", out.detail)
        self.assertIn("Syntax Error: page 2", out.detail)
        self.assertEqual(sorted(p.name for p in self.D.dir.iterdir()), [])
        self.assertFalse((self.D.dir / "pages.cur").exists())

    def test_a_pdf_without_a_page_count_fails_the_render(self):
        """pdfinfo failing, or answering no page count, is PagesNotRendered render naming pdfinfo; nothing is left."""
        out = self.render(LIMN_TEST_PDFINFO="fail")
        self.assertIsInstance(out, PagesNotRendered)
        self.assertEqual(out.kind, "render")
        self.assertIn("pdfinfo", out.detail)
        out = self.render(LIMN_TEST_PAGES="0")
        self.assertIsInstance(out, PagesNotRendered)
        self.assertIn("no pages", out.detail)
        self.assertEqual(list(self.D.dir.iterdir()), [])

    def test_no_page_folder_is_visible_while_pages_are_drawn(self):
        """While pdftoppm runs, the state folder holds no name a client may ask for (valid_build_name); the finished
        folder appears whole, with its PDF copy, only once every page is written."""
        out = self.render(LIMN_TEST_PAGES="4")
        self.assertIsInstance(out, Path)
        listed = {ln.strip() for ln in self.seen.read_text().splitlines()} - {".", ".."}
        self.assertTrue(listed, "the stand-in never listed the folder")
        self.assertFalse([n for n in listed if build_history_parse.valid_build_name(n)], listed)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["main.pdf"] + ["page-%d.png" % i for i in range(1, 5)])

    def test_the_drawn_count_rises_one_page_at_a_time_from_none_to_all(self):
        """draw_pages reports 0 of 6 once pdfinfo has counted the pages, then one more for each page written - counted
        as pages finish, in whatever order the two pdftoppm processes end - and last 6 of 6, so the count only grows."""
        seen: list[PagesDrawn] = []
        folder = self.D.dir / "drawn"
        folder.mkdir()
        with mock.patch.dict(os.environ, {"LIMN_TEST_PAGES": "6", "LIMN_TEST_SLEEP": "0.05"}):
            why = page_drawing_service.draw_pages(self.pdf, folder, 72, 2, seen.append)
        self.assertIsNone(why)
        self.assertEqual(seen, [PagesDrawn(k, 6) for k in range(7)])

    def test_a_failed_page_stops_the_count_short_of_all(self):
        """Page 2 of 5 failing, one pdftoppm at a time: the count says 0 and then 1 of 5 (page 1) and never reaches 5 of
        5 - the pages not started are not drawn, and the failure is what the render answers."""
        seen: list[PagesDrawn] = []
        folder = self.D.dir / "drawn"
        folder.mkdir()
        with mock.patch.dict(os.environ, {"LIMN_TEST_PAGES": "5", "LIMN_TEST_FAIL_PAGE": "2"}):
            why = page_drawing_service.draw_pages(self.pdf, folder, 72, 1, seen.append)
        self.assertIn("page 2", why or "")
        self.assertEqual(seen, [PagesDrawn(0, 5), PagesDrawn(1, 5)])

    def test_a_long_pdf_is_drawn_a_few_pages_to_a_process(self):
        """In a book the start of a pdftoppm costs more than a page, so past RUN_FROM pages four neighbours share one.
        The pages, their names and the count are what they are with a process each."""
        seen: list[PagesDrawn] = []
        folder = self.D.dir / "drawn"
        folder.mkdir()
        with (
            mock.patch.object(page_drawing_service, "RUN_FROM", 9),
            mock.patch.dict(os.environ, {"LIMN_TEST_PAGES": "10", "LIMN_TEST_PAPER": "595 842"}),
        ):
            why = page_drawing_service.draw_pages(self.pdf, folder, 72, 2, seen.append)
        self.assertIsNone(why)
        self.assertEqual(self.asked(), [(1, 4), (5, 8), (9, 10)])
        self.assertEqual(seen, [PagesDrawn(k, 10) for k in range(11)])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["page-%02d.png" % i for i in range(1, 11)])
        for page in range(1, 11):
            got = decode_rgb_png((folder / ("page-%02d.png" % page)).read_bytes())
            self.assertEqual(got, (4, 2, bytes([page]) * 24))

    def test_a_short_pdf_and_large_pages_keep_a_process_each(self):
        """Up to RUN_FROM pages nothing is shared. Past it a poster still has its process to itself, and so has a page
        whose size pdfinfo did not tell: the images of a run are held in memory together."""
        for name, run_from, paper in (("short", 6, "595 842"), ("poster", 5, "3370 4768"), ("unknown", 5, "")):
            with self.subTest(name), mock.patch.object(page_drawing_service, "RUN_FROM", run_from):
                Path(os.environ["LIMN_TEST_ASKED"]).unlink(missing_ok=True)
                with mock.patch.object(page_drawing_service, "RUN_BYTES", 40_000_000):
                    self.assertIsInstance(self.render(LIMN_TEST_PAGES="6", LIMN_TEST_PAPER=paper), Path)
                self.assertEqual(self.asked(), [(page, page) for page in range(1, 7)])

    def test_a_run_is_of_pages_shown_alike(self):
        """pdftoppm crops all pages of one call or none, so a cropped page starts a run and the page behind it too.
        A page that is not asked for ends one."""
        report = b"".join(b"Page %d MediaBox: 0 0 100 100\n" % page for page in range(1, 8))
        with mock.patch.object(page_drawing_service, "RUN_FROM", 1):
            runs = page_drawing_service.page_runs(range(1, 8), 7, report, {3, 4}, 72)
            apart = page_drawing_service.page_runs([1, 2, 5, 7], 7, report, frozenset(), 72)
        self.assertEqual(runs, [range(1, 3), range(3, 5), range(5, 8)])
        self.assertEqual(apart, [range(1, 3), range(5, 6), range(7, 8)])

    def test_a_page_that_fails_in_a_run_is_named_and_the_ones_before_it_are_drawn(self):
        """Page 7 of 10 cannot be drawn: its run is drawn again a page at a time, so the failure names page 7 and says
        what pdftoppm said of it, as with a process each."""
        seen: list[PagesDrawn] = []
        folder = self.D.dir / "drawn"
        folder.mkdir()
        env = {"LIMN_TEST_PAGES": "10", "LIMN_TEST_PAPER": "595 842", "LIMN_TEST_FAIL_PAGE": "7"}
        with mock.patch.object(page_drawing_service, "RUN_FROM", 9), mock.patch.dict(os.environ, env):
            why = page_drawing_service.draw_pages(self.pdf, folder, 72, 1, seen.append)
        self.assertEqual(why, "page 7: pdftoppm exit 3: Syntax Error: page 7")
        self.assertEqual(seen[-1], PagesDrawn(6, 10))
        self.assertEqual(self.asked(), [(1, 4), (5, 5), (5, 8), (6, 6), (7, 7)])

    def test_a_pdf_without_pages_reports_no_count(self):
        """pdfinfo failing or counting no page: nothing is reported - there is no total to count against."""
        for env in ({"LIMN_TEST_PDFINFO": "fail"}, {"LIMN_TEST_PAGES": "0"}):
            with self.subTest(env=env):
                seen: list[PagesDrawn] = []
                with mock.patch.dict(os.environ, env):
                    why = page_drawing_service.draw_pages(self.pdf, self.D.dir, 72, 2, seen.append)
                self.assertIsNotNone(why)
                self.assertEqual(seen, [])

    def test_a_render_publishes_its_count_in_the_document_build_state(self):
        """render_pages hands the count to the document's build state: a running build in its render answers progress
        3 of 3 once its three pages are written (state_snapshot, what GET /api/build serves)."""
        out = self.render(LIMN_TEST_PAGES="3")
        self.assertIsInstance(out, Path)
        snap = document_store.state_snapshot(self.D)
        self.assertEqual((snap["phase"], snap["progress"]), ("render", {"done": 3, "total": 3}))

    def test_a_name_from_the_history_is_never_used_again(self):
        """A page folder name that builds.json still lists - its folder long deleted - is not reused even when the
        clock gives the same second again, so a URL that names a build never meets other images."""
        (self.D.dir / "builds.json").write_text(
            '{"seq": 1, "last": null, "builds": [{"build": "pages-20260927120000", "src_hash": "h"}]}'
        )
        with mock.patch.object(time, "strftime", return_value="20260927120000"):
            out = self.render()
        self.assertIsInstance(out, Path)
        self.assertEqual(out.name, "pages-20260927120000-1")

    def test_a_stale_half_made_folder_is_cleared_by_the_next_render(self):
        """A half-made folder a killed process left behind is removed when the document renders again."""
        stale = self.D.dir / ".pages-20260927120000.part"
        stale.mkdir()
        (stale / "page-1.png").write_bytes(b"partial")
        out = self.render()
        self.assertIsInstance(out, Path)
        self.assertFalse(stale.exists())


class OnlyTheChangedPages(StandIns):
    """A render after another draws the pages that show something else; the others keep the image they have."""

    def after(self, first: bytes, second: bytes, pages: int, dpi: int = 72) -> tuple[Path, Path, list[tuple[int, int]]]:
        """The page folders of a render of first and then of second, a PDF of `pages`, and what was drawn for that."""
        self.pdf.write_bytes(first)
        old = self.render(LIMN_TEST_PAGES="10")
        Path(os.environ["LIMN_TEST_ASKED"]).unlink()
        self.pdf.write_bytes(second)
        with mock.patch.dict(os.environ, {"LIMN_TEST_PAGES": str(pages)}):
            new = page_publication_service.render_pages(self.D, self.pdf, [], dpi)
        assert isinstance(old, Path) and isinstance(new, Path)
        drawn = self.asked() if Path(os.environ["LIMN_TEST_ASKED"]).exists() else []
        return old, new, drawn

    def test_one_edited_page_is_one_page_drawn(self):
        """The count starts with the pages that need no drawing, and the folder holds every page under its name."""
        seen: list[object] = []
        with mock.patch.object(document_store, "state_update", lambda _doc, **told: seen.append(told.get("drawn"))):
            old, new, drawn = self.after(rect_pdf(10), edited(rect_pdf(10), 7), 10)
        self.assertEqual(drawn, [(7, 7)])
        self.assertEqual(seen[-2:], [{"done": 9, "total": 10}, {"done": 10, "total": 10}])
        self.assertEqual(sorted(p.name for p in new.glob("page-*")), ["page-%02d.png" % n for n in range(1, 11)])
        self.assertEqual((new / "page-03.png").read_bytes(), (old / "page-03.png").read_bytes())

    def test_a_page_taken_out_leaves_nothing_to_draw(self):
        """Pages are told by what they show, not by their number, and take the names of the new page count."""
        _old, new, drawn = self.after(rect_pdf(10), rect_pdf(9), 9)
        self.assertEqual(drawn, [])
        self.assertEqual(sorted(p.name for p in new.glob("page-*")), ["page-%d.png" % n for n in range(1, 10)])

    def test_the_last_builds_images_outlive_its_folder_and_a_lost_one_is_drawn(self):
        """The old folder goes with the next build but one; an image that is gone from it is drawn."""
        old, new, _drawn = self.after(rect_pdf(10), rect_pdf(10), 10)
        kept = (new / "page-01.png").read_bytes()
        for image in old.iterdir():
            image.unlink()
        self.assertEqual((new / "page-01.png").read_bytes(), kept)
        (new / "page-04.png").unlink()
        Path(os.environ["LIMN_TEST_ASKED"]).unlink(missing_ok=True)
        self.assertIsInstance(self.render(LIMN_TEST_PAGES="10"), Path)
        self.assertEqual(self.asked(), [(4, 4)])

    def test_every_page_is_drawn_at_another_size_with_another_tool_and_after_forgetting(self):
        """An image is only good for the dpi and the program it was drawn with."""
        everything = [(n, n) for n in range(1, 11)]
        self.assertEqual(self.after(rect_pdf(10), rect_pdf(10), 10, dpi=96)[2], everything)
        for what in ("tool", "forgotten"):
            with self.subTest(what):
                Path(os.environ["LIMN_TEST_ASKED"]).unlink()
                if what == "tool":
                    tool = Path(shutil.which("pdftoppm") or "")
                    tool.write_text(tool.read_text(encoding="utf-8") + "# newer\n", encoding="utf-8")
                else:
                    self.D.drawn.forget()
                self.assertIsInstance(self.render(LIMN_TEST_PAGES="10"), Path)
                self.assertEqual(self.asked(), everything)

    def test_every_page_is_drawn_where_the_disk_gives_no_second_name(self):
        """Without hard links a render is what it was before."""
        with mock.patch.object(os, "link", side_effect=OSError("not here")):
            self.assertEqual(len(self.after(rect_pdf(10), rect_pdf(10), 10)[2]), 10)


class RenderWithPoppler(unittest.TestCase):
    """render_pages against the real `pdftoppm -png` on a ten-page PDF: the same names, sizes and pixels."""

    def setUp(self):
        """A ten-page PDF in a temporary folder."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.pdf = root / "main.pdf"
        self.pdf.write_bytes(rect_pdf(10))
        self.ref = root / "ref"
        self.D = RenderDoc(dir=root / "state")

    @needs_tex("pdftoppm", "pdfinfo")
    def test_every_page_matches_pdftoppm_png_pixel_for_pixel(self):
        """Each page image has pdftoppm's name, the same size in points (page_list), and decodes to exactly the
        pixels of pdftoppm's own PNG; the PDF copy sits beside them."""
        self.ref.mkdir()
        subprocess.run(["pdftoppm", "-r", "72", "-png", str(self.pdf), str(self.ref / "page")], check=True)
        out = page_publication_service.render_pages(self.D, self.pdf, [], 72)
        self.assertIsInstance(out, Path)
        ref_names = sorted(p.name for p in self.ref.glob("page-*.png"))
        self.assertEqual(ref_names[:2], ["page-01.png", "page-02.png"])
        self.assertEqual(sorted(p.name for p in out.glob("page-*.png")), ref_names)
        self.assertEqual(page_folder_store.page_list(out, 72), page_folder_store.page_list(self.ref, 72))
        for name in ref_names:
            with self.subTest(page=name):
                self.assertEqual(
                    decode_rgb_png((out / name).read_bytes()), decode_rgb_png((self.ref / name).read_bytes())
                )
        self.assertEqual((out / "main.pdf").read_bytes(), self.pdf.read_bytes())

    @needs_tex("pdftoppm", "pdfinfo")
    def test_after_an_edit_the_pages_are_those_of_a_render_from_nothing(self):
        """The folder made with the images of the last render is the one made without them, byte for byte."""
        page_publication_service.render_pages(self.D, self.pdf, [], 72)
        self.pdf.write_bytes(edited(rect_pdf(10), 4))
        after = page_publication_service.render_pages(self.D, self.pdf, [], 72)
        fresh = page_publication_service.render_pages(RenderDoc(dir=self.ref), self.pdf, [], 72)
        assert isinstance(after, Path) and isinstance(fresh, Path)
        for name in ["page-%02d.png" % n for n in range(1, 11)]:
            self.assertEqual((after / name).read_bytes(), (fresh / name).read_bytes(), name)

    @needs_tex("pdftoppm", "pdfinfo")
    def test_pages_drawn_together_are_the_ones_drawn_alone(self):
        """The same ten pages, four to a process, are the same files byte for byte."""
        alone, together = self.ref / "alone", self.ref / "together"
        for folder, run_from in ((alone, 10), (together, 9)):
            folder.mkdir(parents=True)
            with mock.patch.object(page_drawing_service, "RUN_FROM", run_from):
                self.assertIsNone(page_drawing_service.draw_pages(self.pdf, folder, 72, 2))
        names = sorted(p.name for p in alone.iterdir())
        self.assertEqual(len(names), 10)
        self.assertEqual(sorted(p.name for p in together.iterdir()), names)
        for name in names:
            self.assertEqual((together / name).read_bytes(), (alone / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
