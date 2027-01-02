"""The import build of a figure document (limn.builds.figure) and, at the end, its wiring through server.py.

A figure repository writes a PDF, then its element map; Limn imports the pair only when the map's pdf_sha256 is the
PDF's SHA-256, renders exactly the bytes it checked, and keeps the map in the new page directory. Files that do not
agree yet are left alone - no build, no failure - until one of them changes again. The classes up to NoServerState
call the module on a real temporary tree with a fake pdftoppm on PATH (it copies a 200x100 PNG), so no Poppler is
needed; FigureDocumentThroughTheServer drives the same through server.py's build service and routes.

Run: uv run pytest -q src/limn/builds/tests/test_figure.py
"""

import ast
import contextlib
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import typing
import unittest
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from hypothesis import given, strategies as st

from limn.administration import serve_documents as startup_documents
from limn.builds import (
    build_history_store,
    built_source,
    document_store,
    figure,
    figure_map as figmap,
    pdf_document_service,
    published_maps,
)
from limn.builds.answer import build_failure_log
from limn.builds.document_store import BuildConfig
from limn.builds.figure_map import FigureMap
from limn.builds.service import BuildRequests
from limn.builds.values import BuildAborted, BuildFailed, BuildOk, BuildSkipped
from limn.runtime.documents import Doc, RunPaths

from helpers import MINI_PDF, Base, figure_map, map_bytes, ps, req, split_resp
from helpers_files import replace_in_same_tick, rewrite_in_place
from helpers_time import least_seconds

# pdftoppm stand-in (pdftoppm -r DPI -f N -l N -singlefile PDF): the 200x100 PPM named by LIMN_TEST_PAGE_PNG on
# stdout; exit 1 when LIMN_TEST_PDFTOPPM is "fail", and first wait, half a minute at most, while the file named by
# LIMN_TEST_PDFTOPPM_WAITS is there.
FAKE_PDFTOPPM = """#!/bin/sh
[ "$LIMN_TEST_PDFTOPPM" = fail ] && exit 1
n=0
while [ -n "$LIMN_TEST_PDFTOPPM_WAITS" ] && [ -e "$LIMN_TEST_PDFTOPPM_WAITS" ] && [ $n -lt 600 ]; do
  sleep 0.05
  n=$((n + 1))
done
cat "$LIMN_TEST_PAGE_PNG"
"""
# pdfinfo stand-in: every PDF has one page.
FAKE_PDFINFO = """#!/bin/sh
echo "Pages:          1"
"""
OTHER_PDF = MINI_PDF.replace(b"Reviewer one", b"Reviewer two")  # the same size, other bytes


def fake_pdftoppm(case: unittest.TestCase, root: Path) -> None:
    """Put FAKE_PDFTOPPM first on PATH for the rest of case, with a 200x100 page image under root."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name, text in (("pdftoppm", FAKE_PDFTOPPM), ("pdfinfo", FAKE_PDFINFO)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    page = root / "page.ppm"
    page.write_bytes(b"P6\n200 100\n255\n" + b"\xff" * (200 * 100 * 3))
    env = mock.patch.dict(
        os.environ,
        {
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "LIMN_TEST_PAGE_PNG": str(page),
            "LIMN_TEST_PDFTOPPM": "ok",
        },
    )
    env.start()
    case.addCleanup(env.stop)


class Producer:
    """Writes a figure repository's files the way its render does, each write with a later mtime than the one before
    (so a same-size rewrite still changes the watch signature)."""

    def __init__(self, pdf: Path, map_file: Path) -> None:
        """Bind the PDF path and the map path the producer writes."""
        self.pdf, self.map = pdf, map_file
        self.clock = time.time_ns() + 10**9

    def write(self, path: Path, raw: bytes) -> None:
        """Write raw to path and stamp it one second after the last write."""
        path.write_bytes(raw)
        self.clock += 10**9
        os.utime(path, ns=(self.clock, self.clock))

    def render(self, pdf: bytes = MINI_PDF, described: bytes | None = None, **over: object) -> None:
        """A whole render: the PDF first, then the map describing `described` (default: that PDF), its top-level keys
        replaced by over."""
        self.write(self.pdf, pdf)
        m = figure_map(pdf if described is None else described)
        m.update(over)
        self.write(self.map, map_bytes(m))


class FigureTree(unittest.TestCase):
    """figs/out/figures.pdf and figs/out/figures.limnmap.json under a manuscript, served as figure document fig with
    folder figs/, a fake pdftoppm, and no server."""

    def setUp(self):
        """A temporary root holding the tree (use_tree), build settings at 72 dpi and the fake pdftoppm."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.use_tree(self.root)
        self.cfg = BuildConfig(state=self.root / "state", dpi=72, timeout=5)
        fake_pdftoppm(self, self.root)

    def use_tree(self, base: Path) -> None:
        """Make base/ms/figs/out and bind to it: the paths, document fig (state folder under base/state, made), a
        fresh map memo and a producer. A test calls it again with a new base to start over on a tree of its own."""
        self.ms = base / "ms"
        self.figs = self.ms / "figs"
        (self.figs / "out").mkdir(parents=True)
        self.pdf = self.figs / "out" / "figures.pdf"
        self.map = self.figs / "out" / "figures.limnmap.json"
        paths = RunPaths(self.ms, self.ms / "main.tex", base / "state")
        self.doc = Doc("fig", "그림", "figure", self.figs, self.map, paths=paths)
        self.doc.dir.mkdir(parents=True)
        self.looks = figure.MapLooks()
        self.producer = Producer(self.pdf, self.map)

    def pending(self, first: bool = False) -> figure.FigureImport | None:
        """figure.pending_import for the document, its stderr line swallowed."""
        with contextlib.redirect_stderr(io.StringIO()):
            return figure.pending_import(self.doc, self.looks, 72, first=first)

    def imported(self) -> BuildOk | BuildFailed:
        """Import the files as they are now (startup rules), expecting them to agree."""
        ready = self.pending(first=True)
        self.assertIsInstance(ready, figure.FigureImport)
        return figure.render_figure_doc(self.doc, self.cfg, ready)


class Signatures(FigureTree):
    """watch_signature: what one 3-second tick looks at - the map's bytes (read, and parsed only when they changed) and
    the stat of the PDF the map names."""

    def test_the_signature_names_the_map_and_the_pdf_it_points_to(self):
        """mtime_ns:size:inode:digest of the map (the first 32 hex digits of the SHA-256 of its bytes), a bar, then
        mtime_ns:size:inode of the PDF the map names."""
        self.producer.render()
        m, p = self.map.stat(), self.pdf.stat()
        digest = hashlib.sha256(self.map.read_bytes()).hexdigest()[:32]
        self.assertEqual(
            figure.watch_signature(self.doc, self.looks),
            "%d:%d:%d:%s|%d:%d:%d" % (m.st_mtime_ns, m.st_size, m.st_ino, digest, p.st_mtime_ns, p.st_size, p.st_ino),
        )

    def test_an_undecodable_settled_record_rejects_the_files_until_they_change(self):
        """A record that cannot be decoded may have been a failed run's rejection: the files on disk are rejected like
        one, at startup too, and the next pair the producer writes is imported."""
        self.producer.render()
        record = self.doc.dir / figure.SIG_FILE
        record.write_bytes(figure.watch_signature(self.doc, self.looks).encode() + b"\nrejected\xff")
        self.assertIsNone(figure.settled_record(self.doc))
        for first in (True, False):
            with self.subTest(first=first):
                self.assertIsNone(self.pending(first=first))
                self.assertTrue(figure.settled_rejected(self.doc))
                self.assertEqual(figure.settled_signature(self.doc), figure.watch_signature(self.doc, self.looks))
        self.producer.write(self.pdf, OTHER_PDF)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_a_new_export_past_an_undecodable_record_is_imported_when_its_first_line_shows_the_change(self):
        """A pair the producer wrote after the record was damaged is new if the record's intact first line names other
        files; with that line damaged too, or not a signature at all, nothing shows the change and the files are
        rejected until the next one."""
        self.producer.render()
        old = figure.watch_signature(self.doc, self.looks)
        assert old is not None
        record = self.doc.dir / figure.SIG_FILE
        self.producer.write(self.pdf, OTHER_PDF)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        record.write_bytes(old.encode() + b"\nrejected\xff")
        self.assertIsInstance(self.pending(), figure.FigureImport)
        for damaged in (b"\xff" + old.encode() + b"\nrejected", b"garbage\nrejected\xff", old[:-1].encode() + b"\xff"):
            with self.subTest(damaged=damaged):
                record.write_bytes(damaged)
                self.assertIsNone(self.pending())
                self.assertTrue(figure.settled_rejected(self.doc))

    def test_no_signature_without_a_map(self):
        """A figure document whose map is missing has nothing to look at."""
        self.producer.write(self.pdf, MINI_PDF)
        self.assertIsNone(figure.watch_signature(self.doc, self.looks))

    def test_a_rejected_map_or_a_missing_pdf_leaves_the_pdf_half_empty(self):
        """The PDF half is NO_FILE when the map is rejected or the PDF it names does not exist."""
        self.producer.render(format="limn-figure-map/2")
        self.assertTrue(figure.watch_signature(self.doc, self.looks).endswith("|" + figure.NO_FILE))
        self.producer.render()
        self.pdf.unlink()
        self.assertTrue(figure.watch_signature(self.doc, self.looks).endswith("|" + figure.NO_FILE))

    def test_a_changed_map_is_parsed_again_and_its_new_pdf_followed(self):
        """An unchanged map is not parsed again (its memo holds), but once the map changes to name another PDF, the
        signature follows that PDF."""
        self.producer.render()
        first = figure.watch_signature(self.doc, self.looks)
        with mock.patch.object(figure, "parse_map", side_effect=AssertionError("an unchanged map is not re-read")):
            self.assertEqual(figure.watch_signature(self.doc, self.looks), first)
        other = self.figs / "out" / "other.pdf"
        self.producer.write(other, OTHER_PDF)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF, "other.pdf")))
        o = other.stat()
        now = figure.watch_signature(self.doc, self.looks)
        self.assertNotEqual(now, first)
        self.assertTrue(now.endswith("|%d:%d:%d" % (o.st_mtime_ns, o.st_size, o.st_ino)))

    def test_the_memo_keeps_what_the_map_names_not_its_parse(self):
        """A map may be up to MAP_MAX_BYTES and parses into a few times its bytes, so the watch remembers per document
        only the PDF name the parse gave (or None for a rejected map), never the parse itself - by watch_signature and
        by read_figure_import alike."""
        self.producer.render()
        figure.watch_signature(self.doc, self.looks)
        self.assertEqual([named for _, named in self.looks.seen.values()], ["figures.pdf"])
        self.producer.render(format="limn-figure-map/2")
        figure.read_figure_import(self.doc, self.looks)
        self.assertEqual([named for _, named in self.looks.seen.values()], [None])

    def test_two_documents_registering_one_map_share_its_parse(self):
        """The parse is the map's bytes alone, so the memo is keyed by the map's path: fig2, whose folder is the map's
        own, finds the parse fig made and reads the map no more than once."""
        self.producer.render()
        fig2 = Doc("fig2", "그림 2", "figure", self.figs / "out", self.map, paths=self.doc.paths)
        fig2.dir.mkdir(parents=True)
        first = figure.watch_signature(self.doc, self.looks)
        with mock.patch.object(figure, "parse_map", side_effect=AssertionError("the parse is shared, not made again")):
            self.assertEqual(figure.watch_signature(fig2, self.looks), first)


class SameTickRewrites(FigureTree):
    """A second version of the map or the PDF that lands in the first one's timestamp tick with the same size (issue
    #165): the map is told apart by its bytes, the PDF by its inode (an atomic replacement). A signature settled in the
    old format redraws once. Each scenario first lets the watch settle on a deferral - the state in which a missed
    second version stays missed until a file changes again."""

    def test_a_map_rewritten_in_place_in_the_same_tick_after_a_mismatch_is_imported(self):
        """The map names the digest of another PDF than the one on disk: deferred pdf_mismatch and settled. The export
        tool then overwrites that same file in place with the right digest - the same length, so the same mtime_ns,
        size and inode. The pair is read again and imported."""
        self.producer.write(self.pdf, OTHER_PDF)
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF)))
        self.assertIsNone(self.pending())
        rewrite_in_place(self.map, map_bytes(figure_map(OTHER_PDF)))
        ready = self.pending()
        self.assertIsInstance(ready, figure.FigureImport)
        self.assertEqual(ready.pdf_raw, OTHER_PDF)

    def test_a_pdf_replaced_atomically_in_the_same_tick_after_a_mismatch_is_imported(self):
        """The map already describes OTHER_PDF while the PDF on disk is the old one: deferred pdf_mismatch and settled.
        The producer then replaces the PDF atomically with OTHER_PDF, same size and stamped with the old file's mtime_ns
        (a new inode). The pair is read again and imported."""
        self.producer.write(self.pdf, MINI_PDF)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        self.assertIsNone(self.pending())
        replace_in_same_tick(self.pdf, OTHER_PDF)
        ready = self.pending()
        self.assertIsInstance(ready, figure.FigureImport)
        self.assertEqual(ready.pdf_raw, OTHER_PDF)

    def test_the_map_half_follows_the_map_bytes_and_the_pdf_half_the_pdf(self):
        """An in-place rewrite of the map that keeps mtime_ns, size and inode moves the map half of the signature and
        leaves the PDF half where it was."""
        self.producer.render()
        before = figure.watch_signature(self.doc, self.looks)
        rewrite_in_place(self.map, map_bytes(figure_map(OTHER_PDF)))
        after = figure.watch_signature(self.doc, self.looks)
        self.assertNotEqual(after.split("|")[0], before.split("|")[0])
        self.assertEqual(after.split("|")[1], before.split("|")[1])

    def test_a_settled_signature_in_the_old_format_imports_once_and_then_settles(self):
        """Upgrade: SIG_FILE holds "<map mtime_ns>:<size>|<pdf mtime_ns>:<size>" of the unchanged files. The first tick
        imports the pair once and settles the new format; the ticks after it find nothing to do."""
        self.producer.render()
        m, p = self.map.stat(), self.pdf.stat()
        figure.settle(self.doc, "%d:%d|%d:%d" % (m.st_mtime_ns, m.st_size, p.st_mtime_ns, p.st_size))
        ready = self.pending()
        self.assertIsInstance(ready, figure.FigureImport)
        self.assertIsInstance(figure.render_figure_doc(self.doc, self.cfg, ready), BuildOk)
        self.assertEqual([self.pending(), self.pending()], [None, None])
        self.assertEqual(len(list(self.doc.dir.glob("pages-*"))), 1)
        self.assertEqual(figure.settled_signature(self.doc), figure.watch_signature(self.doc, self.looks))

    def test_an_oversized_map_is_deferred_once_and_then_left_alone(self):
        """A map over MAP_MAX_BYTES, which the watch now reads on every tick, is read only up to that cap: one
        map_rejected too_large line, then ticks that log nothing (docs/handbook/build-sync.md §그림 문서)."""
        self.producer.write(self.pdf, MINI_PDF)
        self.producer.write(self.map, b" " * (figmap.MAP_MAX_BYTES + 10))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ticks = [figure.pending_import(self.doc, self.looks, 72, first=False) for _ in range(3)]
        self.assertEqual(ticks, [None, None, None])
        self.assertEqual(err.getvalue().count("map_rejected: too_large"), 1, err.getvalue())

    def test_a_map_that_is_a_symlink_has_no_signature(self):
        """The map is opened without following a link: a symlink in its place is read as no map at all, so the watch has
        nothing to look at and nothing to import."""
        self.producer.render()
        real = self.figs / "out" / "real.json"
        real.write_bytes(self.map.read_bytes())
        self.map.unlink()
        self.map.symlink_to(real)
        self.assertIsNone(figure.watch_signature(self.doc, self.looks))
        self.assertIsNone(self.pending(first=True))

    def test_a_folder_in_place_of_the_pdf_leaves_the_pdf_half_empty(self):
        """Only a regular file has a signature: the map names dir.pdf, which is a folder, so the PDF half is NO_FILE."""
        (self.figs / "out" / "dir.pdf").mkdir()
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "dir.pdf")))
        self.assertTrue(figure.watch_signature(self.doc, self.looks).endswith("|" + figure.NO_FILE))


class ImportDue(unittest.TestCase):
    """import_due: the pure rule for when the files are read and checked."""

    def test_files_are_read_only_when_their_signature_moved_or_startup_lacks_pages(self):
        """No map: never. A new signature: always. The settled one: only at startup without page images (and not when
        it is a rejection, below)."""
        for now, settled, missing, want in (
            (None, None, True, False),
            ("a|b", None, False, True),
            ("a|b", "a|c", False, True),
            ("a|b", "a|b", False, False),
            ("a|b", "a|b", True, True),
        ):
            with self.subTest(now=now, settled=settled, missing=missing):
                self.assertIs(figure.import_due(now, settled, missing), want)

    def test_a_rejected_signature_wins_over_missing_pages_until_the_files_change(self):
        """A settled rejection is read again only once the signature moves - even at startup without page images."""
        self.assertIs(figure.import_due("a|b", "a|b", True, rejected=True), False)
        self.assertIs(figure.import_due("a|c", "a|b", True, rejected=True), True)
        self.assertIs(figure.import_due("a|c", "a|b", False, rejected=True), True)


class Deferral(FigureTree):
    """Files that do not agree are left alone: no build, no failure, one log line, and a look again on change."""

    def test_a_pdf_newer_than_its_map_is_not_imported_and_records_no_build(self):
        """The producer has written the new PDF but not yet its map: nothing renders, no page directory, no
        builds.json, build_seq stays 0, one stderr line names pdf_mismatch, and the next tick reads nothing. When the
        map lands, the new pair is ready."""
        self.producer.render()
        self.producer.write(self.pdf, OTHER_PDF)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=True))
            self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=False))
        self.assertEqual(err.getvalue().count("pdf_mismatch"), 1)
        self.assertEqual(list(self.doc.dir.glob("pages-*")), [])
        self.assertFalse((self.doc.dir / "builds.json").exists())
        self.assertEqual(document_store.state_snapshot(self.doc)["seq"], 0)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        ready = self.pending()
        self.assertIsInstance(ready, figure.FigureImport)
        self.assertEqual(ready.pdf_raw, OTHER_PDF)

    def test_a_map_written_before_its_pdf_waits_for_the_pdf(self):
        """The other order: the new map lands first and describes a PDF not yet written. The pair waits and is ready
        once the PDF matches."""
        self.producer.render()
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        self.assertIsNone(self.pending())
        self.producer.write(self.pdf, OTHER_PDF)
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_a_rejected_map_waits_for_its_next_change(self):
        """A map breaking a rule (a box of zero width) is logged once as map_rejected with the parser's reason, is
        not read again while unchanged, and the fixed map is imported."""
        self.producer.write(self.pdf, MINI_PDF)
        broken = figure_map(MINI_PDF)
        broken["pages"][0]["elements"][1]["frac"] = [0.1, 0.1, 0, 0]
        self.producer.write(self.map, map_bytes(broken))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=False))
            self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=False))
        self.assertEqual(err.getvalue().count("map_rejected: bad_frac"), 1)
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF)))
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_a_pdf_outside_the_figure_folder_is_never_read(self):
        """A map naming a PDF outside figs/ - by ../ or through a symlink - is pdf_outside even though that file
        exists and matches the hash; nothing is rendered (docs/handbook/code-style-roadmap.md §R10)."""
        outside = self.ms / "elsewhere.pdf"
        outside.write_bytes(MINI_PDF)
        (self.figs / "out" / "link.pdf").symlink_to(outside)
        for name in ("../../elsewhere.pdf", "link.pdf"):
            with self.subTest(pdf=name):
                self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, name)))
                got = figure.read_figure_import(self.doc)
                self.assertIsInstance(got, figure.ImportDeferred)
                self.assertEqual(got.reason, "pdf_outside")
                self.assertIsNone(self.pending(first=True))
        self.assertEqual(list(self.doc.dir.glob("pages-*")), [])

    def test_a_map_naming_a_path_that_is_not_canonical_is_rejected(self):
        """A src.file that climbs out of figs/ by '..' is not a canonical relative path: the whole map is rejected
        (path_outside), so the pair is not imported. Unchanged by where scripts are judged: it is the map's shape."""
        m = figure_map(MINI_PDF)
        m["pages"][0]["elements"][1]["src"]["file"] = "../../main.tex"
        self.producer.write(self.pdf, MINI_PDF)
        self.producer.write(self.map, map_bytes(m))
        got = figure.read_figure_import(self.doc)
        self.assertEqual((got.reason, got.detail.split(":")[0]), ("map_rejected", "path_outside"))

    def test_a_map_whose_script_leads_out_of_the_folder_is_imported(self):
        """figs/src is a symlink out of the folder, so the script src/B2_calendar.py the map names cannot be read
        inside figs/. The map still describes its PDF: the pair is imported, nothing is deferred and nothing is logged.
        Whether a script may be read is decided when a pick reads it (limn.pins.location.figure.read_source), so
        one script that links out costs its own elements, not the whole figure."""
        elsewhere = self.ms / "elsewhere"
        elsewhere.mkdir()
        (self.figs / "src").symlink_to(elsewhere)
        self.producer.render()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ready = figure.pending_import(self.doc, self.looks, 72, first=True)
        self.assertIsInstance(ready, figure.FigureImport)
        self.assertEqual(err.getvalue(), "")
        self.assertIsInstance(figure.render_figure_doc(self.doc, self.cfg, ready), BuildOk)

    def test_a_script_that_becomes_a_link_out_after_an_import_does_not_hold_back_the_next_one(self):
        """The map was imported, then lib/ became a symlink out of the folder and the producer wrote the PDF again with
        the same map bytes: the new pair is imported. (Before, the same folder judgement was made again on the
        unchanged map and deferred it map_rejected.)"""
        self.producer.render()
        self.imported()
        elsewhere = self.ms / "elsewhere"
        elsewhere.mkdir()
        (self.figs / "lib").symlink_to(elsewhere)
        self.producer.write(self.pdf, MINI_PDF)
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_a_missing_map_imports_nothing_and_records_nothing(self):
        """No map: no signature, no read, nothing settled - the last pages stay."""
        self.producer.write(self.pdf, MINI_PDF)
        self.assertIsNone(self.pending(first=True))
        self.assertIsNone(figure.settled_signature(self.doc))

    def test_a_symlinked_pdf_repointed_to_a_new_target_is_seen_without_a_map_change(self):
        """The map names current.pdf, a symlink first pointing at v1.pdf (whose bytes do not match the map's declared
        hash - deferred pdf_mismatch). Repointing the same symlink to v2.pdf, whose bytes do match, is picked up on
        the next tick even though the map's own bytes never change: the resolved target must be recomputed on every
        tick, not cached from the first look - a cached target would report pdf_mismatch, or nothing, forever."""
        v1, v2 = self.figs / "out" / "v1.pdf", self.figs / "out" / "v2.pdf"
        self.producer.write(v1, MINI_PDF)
        self.producer.write(v2, OTHER_PDF)
        link = self.figs / "out" / "current.pdf"
        link.symlink_to(v1)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF, "current.pdf")))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=True))
        self.assertIn("pdf_mismatch", err.getvalue())
        link.unlink()
        link.symlink_to(v2)
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_a_pdf_that_becomes_a_symlink_after_the_map_named_it_is_still_found(self):
        """The map names current.pdf before that path exists at all (deferred pdf_missing - there is nothing yet for
        figure_pdf's resolve to follow, so it reports the literal, nonexistent path). Once current.pdf appears as a
        symlink to a real PDF matching the map's hash, the pair is ready on the next tick: the target must be
        resolved again then, not reused from the earlier look, which could not have resolved through a symlink that
        did not exist yet."""
        v1 = self.figs / "out" / "v1.pdf"
        self.producer.write(v1, MINI_PDF)
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "current.pdf")))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=True))
        self.assertIn("pdf_missing", err.getvalue())
        (self.figs / "out" / "current.pdf").symlink_to(v1)
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_the_pdf_a_map_names_reaches_the_log_quoted_and_cut(self):
        """The map's pdf text appears in the log line of pdf_outside, pdf_missing and pdf_mismatch only as a quoted
        literal of at most DETAIL_TEXT_MAX characters: a newline in it cannot start a forged second line, and a long
        name cannot flood the log."""
        tail = "x" * 200 + "\nforged"
        (self.figs / "out" / ("fig" + tail + ".pdf")).write_bytes(OTHER_PDF)
        for reason, name in (
            ("pdf_outside", "../../" + tail + ".pdf"),
            ("pdf_missing", "absent" + tail + ".pdf"),
            ("pdf_mismatch", "fig" + tail + ".pdf"),
        ):
            with self.subTest(reason=reason):
                self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, name)))
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=False))
                line = err.getvalue()
                self.assertEqual(line.count("\n"), 1, line)
                self.assertIn("(%s: %r)" % (reason, name[: figmap.DETAIL_TEXT_MAX]), line)

    def test_a_pdf_over_the_size_cap_is_deferred_before_it_is_hashed(self):
        """A PDF bigger than PDF_MAX_BYTES is deferred pdf_too_large: logged once, settled from its real size so an
        unchanged oversized file is not re-checked on the next tick, no page directory, no builds.json - all without
        ever holding the file whole in memory (the cap is patched small here so the test does not write real
        megabytes)."""
        with mock.patch.object(figure, "PDF_MAX_BYTES", 16):
            self.producer.write(self.pdf, MINI_PDF)
            self.producer.write(self.map, map_bytes(figure_map(MINI_PDF)))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=True))
                self.assertIsNone(figure.pending_import(self.doc, self.looks, 72, first=False))
            self.assertEqual(err.getvalue().count("pdf_too_large"), 1)
            self.assertEqual(list(self.doc.dir.glob("pages-*")), [])
            self.assertFalse((self.doc.dir / "builds.json").exists())


class OneLookPerChange(FigureTree):
    """A deferral settles the very signature the next tick's watch_signature computes, whatever its reason, so files
    that do not agree are checked and logged once per change and never on every tick. Each scenario below sets up one
    way to defer on a tree of its own and returns what must stay active while the ticks run."""

    def rule_broken(self) -> contextlib.AbstractContextManager[object]:
        """map_rejected: the map breaks a rule of its own (a box of zero width)."""
        broken = figure_map(MINI_PDF)
        broken["pages"][0]["elements"][1]["frac"] = [0.1, 0.1, 0, 0]
        self.producer.write(self.pdf, MINI_PDF)
        self.producer.write(self.map, map_bytes(broken))
        return contextlib.nullcontext()

    def pdf_flipped_out(self) -> contextlib.AbstractContextManager[object]:
        """pdf_outside: the map names current.pdf, a symlink inside the folder that the watch has resolved and imported;
        then a matching PDF is written outside the folder and the link is repointed at it - the map's bytes never
        changed, so the watch still remembers it as accepted and must resolve the PDF afresh."""
        inside = self.figs / "out" / "inside.pdf"
        (self.figs / "out" / "current.pdf").symlink_to(inside)
        self.producer.write(inside, MINI_PDF)
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "current.pdf")))
        self.imported()
        outside = self.ms / "elsewhere.pdf"
        outside.write_bytes(MINI_PDF)
        (self.figs / "out" / "current.pdf").unlink()
        (self.figs / "out" / "current.pdf").symlink_to(outside)
        return contextlib.nullcontext()

    def pdf_up_and_out(self) -> contextlib.AbstractContextManager[object]:
        """pdf_outside: the map names ../../elsewhere.pdf, a file that exists and matches the hash."""
        (self.ms / "elsewhere.pdf").write_bytes(MINI_PDF)
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "../../elsewhere.pdf")))
        return contextlib.nullcontext()

    def pdf_linked_out(self) -> contextlib.AbstractContextManager[object]:
        """pdf_outside: the map names link.pdf, a symlink to a matching PDF outside the folder."""
        (self.ms / "elsewhere.pdf").write_bytes(MINI_PDF)
        (self.figs / "out" / "link.pdf").symlink_to(self.ms / "elsewhere.pdf")
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "link.pdf")))
        return contextlib.nullcontext()

    def pdf_absent(self) -> contextlib.AbstractContextManager[object]:
        """pdf_missing: the map names a PDF that does not exist."""
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "absent.pdf")))
        return contextlib.nullcontext()

    def pdf_a_folder(self) -> contextlib.AbstractContextManager[object]:
        """pdf_missing: the map names dir.pdf, which is a folder."""
        (self.figs / "out" / "dir.pdf").mkdir()
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "dir.pdf")))
        return contextlib.nullcontext()

    def pdf_unreadable(self) -> contextlib.AbstractContextManager[object]:
        """pdf_missing: the PDF is there and can be stat'ed, but not opened (mode 000)."""
        self.producer.render()
        self.pdf.chmod(0)
        self.addCleanup(self.pdf.chmod, 0o644)
        return contextlib.nullcontext()

    def pdf_over_cap(self) -> contextlib.AbstractContextManager[object]:
        """pdf_too_large: the matching PDF is bigger than PDF_MAX_BYTES (patched small while the ticks run)."""
        self.producer.render()
        return mock.patch.object(figure, "PDF_MAX_BYTES", 16)

    def pdf_newer(self) -> contextlib.AbstractContextManager[object]:
        """pdf_mismatch: a new PDF has been written and its map not yet."""
        self.producer.render()
        self.producer.write(self.pdf, OTHER_PDF)
        return contextlib.nullcontext()

    def map_newer(self) -> contextlib.AbstractContextManager[object]:
        """pdf_mismatch: a new map has been written and its PDF not yet."""
        self.producer.render()
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        return contextlib.nullcontext()

    def scenarios(
        self,
    ) -> list[tuple[figure.DeferReason, Callable[[], contextlib.AbstractContextManager[object]]]]:
        """Every scenario with the reason it defers for. pdf_unreadable is left out when running as root, who opens a
        file whatever its mode."""
        out: list[tuple[figure.DeferReason, Callable[[], contextlib.AbstractContextManager[object]]]] = [
            ("map_rejected", self.rule_broken),
            ("pdf_outside", self.pdf_flipped_out),
            ("pdf_outside", self.pdf_up_and_out),
            ("pdf_outside", self.pdf_linked_out),
            ("pdf_missing", self.pdf_absent),
            ("pdf_missing", self.pdf_a_folder),
            ("pdf_too_large", self.pdf_over_cap),
            ("pdf_mismatch", self.pdf_newer),
            ("pdf_mismatch", self.map_newer),
        ]
        if os.geteuid() != 0:
            out.append(("pdf_missing", self.pdf_unreadable))
        return out

    def tick(self) -> tuple[figure.FigureImport | None, str, int]:
        """One watch tick of the document: what pending_import returned, what it wrote to stderr, and how many files
        it read (figure._read_file): the map on every tick, the PDF only when the pair is checked."""
        err = io.StringIO()
        with mock.patch.object(figure, "_read_file", wraps=figure._read_file) as reads, contextlib.redirect_stderr(err):
            got = figure.pending_import(self.doc, self.looks, 72, first=False)
        return got, err.getvalue(), reads.call_count

    def test_every_deferral_settles_the_signature_the_next_tick_computes(self):
        """For every reason a deferral can have (map_missing settles nothing), and for the cases where the files
        and what the watch sees can drift apart - a PDF that can be stat'ed but not read, a PDF judged again after
        its link was pointed out of the folder with the map's bytes unchanged: right after the deferring tick,
        watch_signature equals the settled signature, and the next tick reads the map alone (its digest is part of the
        signature) - no PDF, no parse, no log line."""
        scenarios = self.scenarios()
        reasons = set(typing.get_args(figure.DeferReason)) - {"map_missing"}
        self.assertEqual({reason for reason, _ in scenarios}, reasons)
        for reason, setup in scenarios:
            with self.subTest(reason=reason, scenario=setup.__name__):
                self.use_tree(self.root / setup.__name__)
                with setup():
                    got, log, _ = self.tick()
                    self.assertIsNone(got)
                    self.assertEqual(log.count("(%s: " % reason), 1, log)
                    self.assertEqual(figure.watch_signature(self.doc, self.looks), figure.settled_signature(self.doc))
                    self.assertEqual(self.tick(), (None, "", 1))

    @unittest.skipIf(os.geteuid() == 0, "root opens a file whatever its mode")
    def test_an_unreadable_pdf_is_logged_once_and_imported_once_it_is_written_again(self):
        """A PDF the server may stat but not open is pdf_missing: one log line, then ticks that read the map and
        nothing else - not a line and a check of the pair every 3 seconds. Its mode changing alone moves neither
        mtime, size nor inode, so the pair waits for the next write, which is imported."""
        self.producer.render()
        self.pdf.chmod(0)
        self.addCleanup(self.pdf.chmod, 0o644)
        ticks = [self.tick() for _ in range(3)]
        self.assertEqual(ticks[0][1].count("(pdf_missing: "), 1)
        self.assertEqual(ticks[1:], [(None, "", 1)] * 2)
        self.pdf.chmod(0o644)
        self.producer.render()
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_one_map_under_two_folders_is_judged_per_document_and_imported_once(self):
        """The same map registered twice: fig with folder figs/, fig2 with the map's own folder figs/out/. The map
        names ../figures.pdf, a PDF inside figs/ but outside figs/out/, so fig imports it and fig2 defers it
        pdf_outside. The parse is the map's bytes alone and is shared through one memo, while the PDF is judged per
        document (published_maps.figure_pdf): over three rounds of ticks, fig imports once and fig2 logs once - a judgement is
        never borrowed from the other document."""
        self.producer.write(self.figs / "figures.pdf", MINI_PDF)
        self.producer.write(self.map, map_bytes(figure_map(MINI_PDF, "../figures.pdf")))
        fig2 = Doc("fig2", "그림 2", "figure", self.figs / "out", self.map, paths=self.doc.paths)
        fig2.dir.mkdir(parents=True)
        imports = {"fig": 0, "fig2": 0}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for _ in range(3):
                for doc in (fig2, self.doc):
                    ready = figure.pending_import(doc, self.looks, 72, first=False)
                    if ready is not None:
                        imports[doc.key] += 1
                        self.assertIsInstance(figure.render_figure_doc(doc, self.cfg, ready), BuildOk)
        self.assertEqual(imports, {"fig": 1, "fig2": 0})
        self.assertEqual(err.getvalue().count("(pdf_outside: "), 1, err.getvalue())
        self.assertEqual(len(list(self.doc.dir.glob("pages-*"))), 1)

    def test_a_script_that_leads_out_of_one_documents_folder_is_imported_by_both_documents(self):
        """The same map registered with folders figs/ and figs/out/, whose script src/B2_calendar.py lies inside figs/
        but through a symlink that leads out of figs/out/: both documents import it. Before, fig2 rejected the map
        (path_outside) for that script; now the script's folder is judged only when a pick reads it."""
        (self.figs / "src").mkdir()
        (self.figs / "out" / "src").symlink_to(self.figs / "src")
        self.producer.render()
        fig2 = Doc("fig2", "그림 2", "figure", self.figs / "out", self.map, paths=self.doc.paths)
        fig2.dir.mkdir(parents=True)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = [figure.pending_import(doc, self.looks, 72, first=False) for doc in (fig2, self.doc)]
        self.assertTrue(all(isinstance(ready, figure.FigureImport) for ready in got), got)
        self.assertEqual(err.getvalue(), "")


class Render(FigureTree):
    """render_figure_doc and import_now: the pages, the PDF copy and the map copy land together."""

    def test_an_import_publishes_the_pages_the_pdf_and_the_map_together(self):
        """One page directory holds the page image, the PDF bytes that were checked (named after the map) and the
        map bytes; pages.cur points at it; the staging folder is gone; the settled signature is the files' own."""
        self.producer.render()
        res = self.imported()
        self.assertIsInstance(res, BuildOk)
        pdir = document_store.cur_pages(self.doc)
        self.assertEqual((res.build, res.pages, res.log, res.src_mtime), (pdir.name, 1, "", None))
        self.assertEqual(
            sorted(p.name for p in pdir.iterdir()),
            [published_maps.FIGMAP_NAME, "figures.pdf", "page-1.png", built_source.SOURCE_NAME],
        )
        self.assertEqual((pdir / "figures.pdf").read_bytes(), self.pdf.read_bytes())
        self.assertEqual((pdir / published_maps.FIGMAP_NAME).read_bytes(), self.map.read_bytes())
        pair_hash = figure.figure_src_hash(self.pdf.read_bytes(), self.map.read_bytes())
        self.assertEqual(res.src_hash, figure.registered_figure_hash(self.doc, pair_hash))
        self.assertEqual(figure.settled_signature(self.doc), figure.watch_signature(self.doc, self.looks))
        self.assertFalse((self.doc.dir / figure.STAGE_DIR).exists())
        self.assertIsInstance(published_maps.load_build_map(self.doc, pdir.name), FigureMap)

    def script(self, rel: str, text: str = "one\ntwo\n") -> Path:
        """Write text as the file rel below the figure folder, making its folders; its path."""
        path = self.figs / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def record(self) -> dict:
        """The files of the source record in the page directory on screen."""
        text = (document_store.cur_pages(self.doc) / built_source.SOURCE_NAME).read_text(encoding="utf-8")
        return json.loads(text)["files"]

    def test_an_import_keeps_the_lines_of_the_scripts_its_map_names(self):
        """The map's elements are drawn by src/B2_calendar.py and one names lib/components.py as its shared
        implementation: the record holds the script's lines as they are at the import, and not the implementation,
        which no pick opens. An edit of the script afterwards does not change what that build kept."""
        script = self.script("src/B2_calendar.py", "draw()\nmore()\n")
        self.script("lib/components.py")
        self.producer.render()
        self.assertIsInstance(self.imported(), BuildOk)
        self.assertEqual(self.record(), {"src/B2_calendar.py": ["draw()", "more()"]})
        script.write_text("edited()\n", encoding="utf-8")
        pages = document_store.cur_pages(self.doc)
        self.assertEqual(
            built_source.record_lines(built_source.read_record(pages), "src/B2_calendar.py"), ("draw()", "more()")
        )
        self.assertEqual(built_source.source_key(self.doc.src, script), "src/B2_calendar.py")

    def test_a_script_reached_through_a_link_inside_the_folder_is_kept_under_where_it_lies(self):
        """src/ is a link to code/ in the same folder: the record names the script code/B2_calendar.py, the name a
        pick resolves it to."""
        script = self.script("code/B2_calendar.py")
        (self.figs / "src").symlink_to(self.figs / "code")
        self.producer.render()
        self.imported()
        self.assertEqual(list(self.record()), ["code/B2_calendar.py"])
        self.assertEqual(
            built_source.source_key(self.doc.src, self.figs / "src" / "B2_calendar.py"), "code/B2_calendar.py"
        )
        self.assertEqual(script.read_text(encoding="utf-8").splitlines(), self.record()["code/B2_calendar.py"])

    def test_a_script_a_pick_would_not_read_is_left_out_of_the_record(self):
        """A script that is missing, leads out of the figure folder through a link, lies in the state folder or under
        a dot-named part, or is not UTF-8: the import still lands, and its record holds none of them."""
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "B2_calendar.py").write_text("secret = 1\n", encoding="utf-8")
        cases: list[Callable[[], object]] = [
            lambda: None,
            lambda: (self.figs / "src").symlink_to(outside),  # the map's src/B2_calendar.py is a real file out there
            lambda: self.script("src/B2_calendar.py").write_bytes(b"\xff\xfe not text\n"),
        ]
        for n, arrange in enumerate(cases):
            with self.subTest(case=n):
                self.use_tree(self.root / ("tree%d" % n))
                arrange()
                self.producer.render()
                self.assertIsInstance(self.imported(), BuildOk)
                self.assertEqual(self.record(), {})
        self.assertEqual(figure.map_scripts(self.doc, self.cfg.state, self.parsed("src/../.git/config")), [])

    def parsed(self, script: str) -> FigureMap:
        """A one-element map whose element is drawn by the file `script`, as the import parses it - or, for a path the
        parser refuses, a FigureMap stand-in naming it all the same (map_scripts must not trust the parser alone)."""
        ref = figmap.SourceRef(script, 1, 1)
        root = figmap.MapElement("F", None, (0.0, 0.0, 1.0, 1.0), ref, None, None, None)
        return FigureMap("figures.pdf", "0" * 64, (figmap.MapPage(1, "F", None, (root,)),))

    def test_only_scripts_inside_the_folder_and_outside_dot_names_and_the_state_folder_are_named(self):
        """map_scripts names a script by where it lies below the folder; nothing under a dot-named part, in a state
        folder placed inside the figure folder, or outside the folder is named, whatever path the map spells."""
        self.script("src/a.py")
        self.script(".hidden/b.py")
        self.script("state/c.py")
        named = lambda rel, state=self.cfg.state: figure.map_scripts(self.doc, state, self.parsed(rel))  # noqa: E731
        self.assertEqual(named("src/a.py"), ["src/a.py"])
        self.assertEqual(named("src/../src/a.py"), ["src/a.py"])
        self.assertEqual(named(".hidden/b.py"), [])
        self.assertEqual(named("../../outside.py"), [])
        self.assertEqual(named("state/c.py"), ["state/c.py"])
        self.assertEqual(named("state/c.py", self.figs / "state"), [])

    def test_an_unchanged_pair_is_imported_again_only_at_startup_without_pages(self):
        """After an import the watch finds nothing to do, and so does startup - until the page images are gone."""
        self.producer.render()
        self.imported()
        self.assertIsNone(self.pending())
        self.assertIsNone(self.pending(first=True))
        for page in document_store.cur_pages(self.doc).glob("page-*.png"):
            page.unlink()
        self.assertIsNone(self.pending())
        self.assertIsInstance(self.pending(first=True), figure.FigureImport)

    def test_a_failed_render_is_settled_and_not_retried_until_a_file_changes(self):
        """pdftoppm failing is BuildFailed render with no latexmk output; no page directory is kept, the same files
        are not tried again, and the next render of the files is."""
        self.producer.render()
        ready = self.pending(first=True)
        with mock.patch.dict(os.environ, {"LIMN_TEST_PDFTOPPM": "fail"}):
            res = figure.render_figure_doc(self.doc, self.cfg, ready)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual((res.kind, res.output), ("render", None))
        self.assertEqual(list(self.doc.dir.glob("pages-*")), [])
        self.assertIsNone(self.pending())
        self.producer.render()
        self.assertIsInstance(self.pending(), figure.FigureImport)

    def test_a_map_with_more_pages_than_the_pdf_still_imports(self):
        """The PDF has one page and the map describes two: the one page is imported with the whole map; the map's
        page 2 has no page image to be picked on."""
        m = figure_map(MINI_PDF)
        m["pages"].append({"page": 2, "figure": "C1", "elements": [{"id": "C1", "frac": [0, 0, 1, 1]}]})
        self.producer.write(self.pdf, MINI_PDF)
        self.producer.write(self.map, map_bytes(m))
        res = self.imported()
        self.assertEqual(res.pages, 1)
        self.assertEqual([p.page for p in published_maps.load_build_map(self.doc, res.build).pages], [1, 2])

    def test_the_fingerprint_follows_either_file_and_their_boundary(self):
        """32 hex digits that change with the PDF bytes, the map bytes, and a byte moved from one to the other."""
        a = figure.figure_src_hash(b"pdf", b"map")
        self.assertEqual(len(a), 32)
        for other in (("pdf2", "map"), ("pdf", "map2"), ("pdfm", "ap")):
            self.assertNotEqual(a, figure.figure_src_hash(other[0].encode(), other[1].encode()), other)

    def test_the_fingerprint_is_the_digest_of_the_pdf_digest_then_the_map_digest(self):
        """A golden value for fixed bytes: SHA-256 over the raw SHA-256 digest of the PDF bytes followed by that of the
        map bytes, cut to 32 hex digits. Swapping the two digests, or hashing their hex text instead, gives another
        value, so either slip fails here."""
        self.assertEqual(figure.figure_src_hash(b"pdf bytes", b"map bytes"), "55f525c2f7fdff784c31e00fe04c29dc")

    @given(st.binary(), st.binary())
    def test_a_registered_fingerprint_distinguishes_the_root_map_and_pair(self, pdf: bytes, raw: bytes):
        """For any file contents, changing either path or either input changes the 32-digit source fingerprint."""
        digest = figure.figure_src_hash(pdf, raw)
        bound = figure.registered_figure_hash(self.doc, digest)
        self.assertEqual(len(bound), 32)
        self.assertNotEqual(bound, digest)
        for folder, path in ((self.map.parent, self.map), (self.figs, self.figs / self.map.name)):
            other = Doc("fig", "Figure", "figure", folder, path, paths=self.doc.paths)
            self.assertNotEqual(bound, figure.registered_figure_hash(other, digest))
        for changed in (figure.figure_src_hash(pdf + b"a", raw), figure.figure_src_hash(pdf, raw + b"a")):
            self.assertNotEqual(bound, figure.registered_figure_hash(self.doc, changed))

    def test_a_tracked_step_without_a_verified_pair_checks_the_files_itself(self):
        """import_now with no pair reads and checks the files: a pair that does not agree is BuildAborted
        figure_unready naming the reason, logged with its Korean text, and nothing is settled; a pair that agrees is
        imported."""
        self.producer.render(described=b"a pdf not written yet")
        res = figure.import_now(self.doc, self.cfg, None)
        self.assertEqual(res.kind, "figure_unready")
        self.assertTrue(res.detail.startswith("pdf_mismatch: "), res.detail)
        self.assertTrue(build_failure_log(res).startswith("그림 PDF 와 지도를 가져오지 못했습니다: pdf_mismatch"))
        self.assertIsNone(figure.settled_signature(self.doc))
        self.producer.render()
        self.assertIsInstance(figure.import_now(self.doc, self.cfg, None), BuildOk)


class FigureShownHook(FigureTree):
    """BuildRequests.figure_shown: the composition root is told, once, right after an import put a new build of a figure
    document on screen - and never for a build that did not land or for a document that is not a figure."""

    def setUp(self):
        """A build service over the tree's state folder whose hook records the page directory on screen when it runs."""
        super().setUp()
        self.calls: list[str] = []
        settings = SimpleNamespace(state=self.cfg.state, dpi=72, timeout=5, git_pull=False)
        self.requests = BuildRequests(
            lambda: settings, lambda: {}, lambda: [self.doc], lambda: "T", lambda r: "", figure_shown=self.shown
        )

    def shown(self) -> None:
        """The hook: note which page directory pages.cur names at the moment it is called."""
        self.calls.append(document_store.cur_pages(self.doc).name)

    def test_a_landed_import_calls_the_hook_once_after_pages_cur_moved(self):
        """build_all imports the agreeing pair: BuildOk, and the hook ran once, when pages.cur already named the new
        directory."""
        self.producer.render()
        res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(self.calls, [res.build])

    def test_startup_import_calls_the_hook_too(self):
        """init_doc's import (startup, --no-build not applying to a figure) is a tracked build like any other: one
        call."""
        self.producer.render()
        self.assertIsInstance(self.requests.init_doc(self.doc, no_build=True, wait=True), BuildOk)
        self.assertEqual(len(self.calls), 1)

    def test_a_render_that_fails_does_not_call_the_hook(self):
        """pdftoppm failing commits no page directory: BuildFailed, and nothing is on screen to tell of."""
        self.producer.render()
        with mock.patch.dict(os.environ, {"LIMN_TEST_PDFTOPPM": "fail"}):
            res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(self.calls, [])

    def test_files_that_do_not_agree_do_not_call_the_hook(self):
        """A map describing a PDF not written yet is BuildAborted figure_unready: no call."""
        self.producer.render(described=b"a pdf not written yet")
        self.assertIsInstance(self.requests.build_all(self.doc), BuildAborted)
        self.assertEqual(self.calls, [])

    def test_a_hook_that_raises_is_printed_and_the_import_still_lands(self):
        """The hook refreshes a file for readers; when it cannot, the import is still a good build - BuildOk, pages.cur
        moved, the build state ok - and the error goes to stderr."""

        def broken() -> None:
            """A hook that fails."""
            raise RuntimeError("hook broke")

        self.requests.figure_shown = broken
        self.producer.render()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = self.requests.build_all(self.doc)
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(document_store.cur_pages(self.doc).name, res.build)
        self.assertEqual(document_store.state_snapshot(self.doc)["state"], "ok")
        self.assertIn("hook broke", err.getvalue())

    def test_a_latex_or_view_only_build_does_not_call_the_hook(self):
        """The hook belongs to the figure import: a LaTeX document's build and a view-only PDF's render never call
        it."""
        ok = BuildOk("", 0.1, None, None, "h" * 32, "-", "pages-20260926120000", 1)
        tex = Doc("ms", "본문", "tex", self.ms, self.ms / "main.tex", paths=self.doc.paths)
        pdf = Doc("rv", "리뷰", "pdf", self.ms, self.ms / "review.pdf", paths=self.doc.paths)
        with (
            mock.patch.object(self.requests, "compile", return_value=ok),
            mock.patch.object(pdf_document_service, "render_pdf_doc", return_value=ok),
        ):
            for doc in (tex, pdf):
                with self.subTest(kind=doc.kind):
                    self.assertEqual(self.requests.build_step(doc), ok)
        self.assertEqual(self.calls, [])


class NoServerState(unittest.TestCase):
    """The import reads no server global and imports neither the server nor the web layer (coding rule R5)."""

    def test_the_import_module_names_no_server_state(self):
        """No C., cur_doc() or document list, and no import of server.py or limn.web."""
        source = Path(figure.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertEqual(names & {"C", "cur_doc", "DOCS", "LEGACY_DOC", "BUILD_STATE", "BUILD_LOCK"}, set())
        self.assertNotIn("C.", source)
        modules = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        modules |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse({m for m in modules if "server" in m or m.startswith("limn.web")})


class BuildsNeverImportPins(unittest.TestCase):
    """The pins.md refresh reaches the build capability only as the callback the composition root injects
    (BuildRequests.figure_shown): builds -> pins is not an allowed direction (pins -> builds is)."""

    def test_no_builds_module_imports_pins_code(self):
        """No production module of limn.builds (its tests/ aside) imports limn.pins or anything under it, by an absolute
        or a relative import; service.py, which calls the hook, is among the modules read."""
        package = Path(figure.__file__).parent
        offenders, read = [], set()
        for path in sorted(package.rglob("*.py")):
            rel = path.relative_to(package)
            if "tests" in rel.parts or path.name.startswith("test_"):
                continue
            read.add(rel.as_posix())
            here = ["limn", "builds", *rel.parent.parts]
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom):
                    base = here[: len(here) - n.level + 1] if n.level else []
                    names.add(".".join([*base, *filter(None, (n.module or "").split("."))]))
            offenders += [(rel.as_posix(), m) for m in names if m == "limn.pins" or m.startswith("limn.pins.")]
        self.assertIn("service.py", read)
        self.assertEqual(offenders, [])


class FigureDocumentThroughTheServer(Base):
    """A figure document served beside a LaTeX body, driven through server.py's build service and routes: startup
    import, the watch tick, and the answers a figure document shares with a view-only PDF."""

    def setUp(self):
        """figs/out/figures.pdf with its map under the fixture manuscript, documents ms and fig (folder figs/), and the
        fake pdftoppm on PATH."""
        super().setUp()
        self.figs = self.src / "figs"
        (self.figs / "out").mkdir(parents=True)
        self.pdf = self.figs / "out" / "figures.pdf"
        self.map = self.figs / "out" / "figures.limnmap.json"
        self.producer = Producer(self.pdf, self.map)
        self.producer.render()
        docs = startup_documents.make_docs(
            ["ms=본문:main.tex", "fig=그림:figs::out/figures.limnmap.json"], self.src, ps.APP.C.paths
        )
        ps.APP.set_docs(docs)
        self.fig = docs[1]
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        fake_pdftoppm(self, Path(self.bin.name))

    def tearDown(self):
        """Back to the single document before the fixture removes the manuscript."""
        ps.APP.set_docs(None)
        super().tearDown()

    def restart(self, source: str, *, no_build: bool = True):
        """Recreate the registration and its runtime state, retaining only the document key's files."""
        docs = startup_documents.make_docs(["ms=Body:main.tex", f"fig=Figure:{source}"], self.src, ps.APP.C.paths)
        ps.APP.set_docs(docs)
        self.fig = docs[1]
        return ps.APP.build_requests.init_doc(self.fig, no_build=no_build, wait=True)

    def get(self, path: str, *, named: str = ""):
        """Read the figure's current resources or a publication requested explicitly by name."""
        query = "?doc=fig" + ("&build=" + named if named else "")
        code, _, body = split_resp(self.talk(req("GET", path + query)))
        return code, body

    def assert_withheld(self, previous: str):
        """The old PDF is still available by name, but neither it nor its images are current."""
        self.assertEqual(self.get("/pdf")[0], 404)
        self.assertEqual(self.get("/pages/page-1.png")[0], 404)
        self.assertEqual(json.loads(self.get("/api/meta")[1])["pages"], [])
        self.assertEqual(self.get("/pdf", named=previous), (200, MINI_PDF))
        self.assertEqual(ps.APP.build_requests.refresh_for_close(self.fig, 10), "pending")

    def test_a_pdf_key_reassigned_to_a_pending_figure_recovers_on_restart(self):
        """A matching PDF filename is no proof of a figure import, even after a second start."""
        first = self.restart("figs/out/figures.pdf")
        self.assertIsInstance(first, BuildOk)
        self.producer.write(self.pdf, OTHER_PDF)
        source = "figs::out/figures.limnmap.json"
        for no_build in (False, True):
            self.assertIsInstance(self.restart(source, no_build=no_build), BuildSkipped)
            self.assert_withheld(first.build)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        self.assertIsInstance(self.restart(source), BuildOk)
        self.assertEqual(self.get("/pdf"), (200, OTHER_PDF))
        self.assertEqual(self.get("/pdf", named=first.build), (200, MINI_PDF))

    def test_a_figure_key_reassigned_to_another_map_recovers_in_the_watch(self):
        """Even identical map bytes at a different path must not authorize the old PDF for the new figure."""
        first = self.restart("figs::out/figures.limnmap.json")
        self.assertIsInstance(first, BuildOk)
        other = self.figs / "other"
        other.mkdir()
        producer = Producer(other / self.pdf.name, other / self.map.name)
        producer.render(OTHER_PDF, described=MINI_PDF)
        source = "figs::other/figures.limnmap.json"
        for no_build in (True, False):
            self.assertIsInstance(self.restart(source, no_build=no_build), BuildSkipped)
            self.assert_withheld(first.build)
        producer.write(producer.map, map_bytes(figure_map(OTHER_PDF)))
        self.assertEqual(ps.APP.build_requests.refresh_for_close(self.fig, 10), "current")
        self.assertEqual(self.get("/pdf"), (200, OTHER_PDF))
        self.assertEqual(self.get("/pdf", named=first.build), (200, MINI_PDF))
        self.assertIsInstance(self.restart(source), BuildSkipped)
        self.assertEqual(self.get("/pdf"), (200, OTHER_PDF))

    def test_only_the_registered_figure_root_keeps_the_last_good_pair(self):
        """An incomplete export keeps the proven publication across a restart, even after another root tried it."""
        source = "figs::out/figures.limnmap.json"
        first = self.restart(source)
        self.assertIsInstance(first, BuildOk)
        self.producer.write(self.pdf, OTHER_PDF)
        self.assertEqual(ps.APP.build_requests.refresh_for_close(self.fig, 10), "pending")
        self.assertEqual(self.get("/pdf"), (200, MINI_PDF))
        self.assertIsInstance(self.restart("figs/out/figures.limnmap.json"), BuildSkipped)
        self.assert_withheld(first.build)
        self.assertIsInstance(self.restart(source), BuildSkipped)
        self.assertEqual(self.get("/pdf"), (200, MINI_PDF))
        self.assertEqual(len(json.loads(self.get("/api/meta")[1])["pages"]), 1)

    def test_a_legacy_pair_needs_both_live_files_to_match(self):
        """A pathless fingerprint can reuse matching copies but cannot establish ownership during an export."""
        source = "figs::out/figures.limnmap.json"
        first = self.restart(source)
        self.assertIsInstance(first, BuildOk)
        path = self.fig.dir / build_history_store.HISTORY_FILE
        history = json.loads(path.read_bytes())
        history["builds"][0]["src_hash"] = figure.figure_src_hash(MINI_PDF, self.map.read_bytes())
        path.write_text(json.dumps(history), encoding="utf-8")
        self.assertIsInstance(self.restart(source), BuildSkipped)
        self.assertEqual(self.get("/pdf"), (200, MINI_PDF))
        self.producer.write(self.pdf, OTHER_PDF)
        self.assertIsInstance(self.restart(source), BuildSkipped)
        self.assert_withheld(first.build)

    def test_a_seeded_fingerprint_is_no_evidence_even_for_the_same_registration(self):
        """A fingerprint inferred on startup cannot vouch for a publication when the source pair is incomplete."""
        source = "figs::out/figures.limnmap.json"
        first = self.restart(source)
        self.assertIsInstance(first, BuildOk)
        path = self.fig.dir / build_history_store.HISTORY_FILE
        history = json.loads(path.read_bytes())
        history["builds"][0]["seeded"] = True
        path.write_text(json.dumps(history), encoding="utf-8")
        self.producer.write(self.pdf, OTHER_PDF)
        self.assertIsInstance(self.restart(source), BuildSkipped)
        self.assert_withheld(first.build)

    def test_startup_imports_a_figure_document_whose_files_agree(self):
        """init_doc imports the pair even under --no-build; /pdf serves the checked PDF bytes, and /api/docs and
        /api/meta report kind figure, view_only false, never stale, the map as main."""
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        code, hdrs, body = split_resp(self.talk(req("GET", "/pdf?doc=fig")))
        self.assertEqual((code, hdrs["content-type"], body), (200, "application/pdf", MINI_PDF))
        code, _, body = split_resp(self.talk(req("GET", "/api/docs")))
        brief = json.loads(body)["docs"][1]
        self.assertEqual(
            (brief["key"], brief["kind"], brief["view_only"], brief["stale_build"], brief["n_pages"]),
            ("fig", "figure", False, False, 1),
        )
        code, _, body = split_resp(self.talk(req("GET", "/api/meta?doc=fig")))
        m = json.loads(body)
        self.assertEqual(
            (m["kind"], m["view_only"], m["stale_build"], m["main"], m["build_seq"]),
            ("figure", False, False, "figures.limnmap.json", 1),
        )

    def test_startup_leaves_a_figure_whose_files_disagree_unbuilt(self):
        """A map describing a PDF not yet written: startup skips the document - no build state, no history."""
        self.producer.write(self.map, map_bytes(figure_map(b"a pdf not written yet")))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True), BuildSkipped())
        self.assertEqual(document_store.state_snapshot(self.fig)["state"], "idle")
        self.assertEqual(build_history_store.load_builds(self.fig)["seq"], 0)

    def test_startup_imports_settled_files_again_when_their_page_images_are_gone(self):
        """The pair on disk is the one already settled, but the page images on screen are gone: startup imports it
        again. The import's check under the lock (figure.still_pending) compares the settled signature with the one
        read with the files - here the files' own signature - so the import is not mistaken for one already done."""
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        for image in document_store.cur_pages(self.fig).glob("*.png"):
            image.unlink()
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 2)

    def test_the_watch_imports_a_figure_once_its_map_catches_up(self):
        """A new PDF alone starts nothing and leaves build_seq; once its map lands, the tick starts a background
        import that publishes the new PDF as the next build."""
        ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True)
        self.producer.write(self.pdf, OTHER_PDF)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(ps.APP.build_requests.refresh_watched(self.fig))
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 1)
        self.producer.write(self.map, map_bytes(figure_map(OTHER_PDF)))
        self.assertTrue(ps.APP.build_requests.refresh_watched(self.fig))
        self.assertTrue(self.fig.lock.acquire(timeout=10))  # the background import holds the lock until it is done
        self.fig.lock.release()
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 2)
        self.assertEqual((document_store.cur_pages(self.fig) / "figures.pdf").read_bytes(), OTHER_PDF)

    def test_a_tick_while_the_figure_is_building_reads_nothing_and_starts_nothing(self):
        """While fig's build lock is held (an import is running), a tick with a new agreeing pair on disk opens no
        file, starts nothing, and moves neither build_seq nor the settled signature. Once the lock is free, the next
        tick starts the import of the new pair."""
        ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True)
        settled = figure.settled_signature(self.fig)
        self.producer.render(OTHER_PDF)
        with self.fig.lock:
            with mock.patch.object(figure, "_read_file", wraps=figure._read_file) as reads:
                self.assertFalse(ps.APP.build_requests.refresh_watched(self.fig))
            self.assertEqual(reads.call_count, 0)
            self.assertEqual(
                (document_store.state_snapshot(self.fig)["seq"], figure.settled_signature(self.fig)), (1, settled)
            )
        self.assertTrue(ps.APP.build_requests.refresh_watched(self.fig))
        self.assertTrue(self.fig.lock.acquire(timeout=10))  # the background import holds the lock until it is done
        self.fig.lock.release()
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 2)
        self.assertEqual((document_store.cur_pages(self.fig) / "figures.pdf").read_bytes(), OTHER_PDF)

    def test_a_latex_document_is_not_refreshed_by_the_watch(self):
        """refresh_watched answers False for a document built from source and starts nothing."""
        self.assertFalse(ps.APP.build_requests.refresh_watched(ps.APP.docs[0]))
        self.assertEqual(document_store.state_snapshot(ps.APP.docs[0])["state"], "idle")

    def test_a_refresh_now_imports_a_changed_pair_before_it_returns(self):
        """refresh_watched_now starts the watch's import and waits for it: when it returns True the new PDF is on screen
        and counted (seq 2)."""
        ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True)
        self.producer.render(OTHER_PDF)
        self.assertTrue(ps.APP.build_requests.refresh_watched_now(self.fig, 10))
        self.assertEqual((document_store.cur_pages(self.fig) / "figures.pdf").read_bytes(), OTHER_PDF)
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 2)

    def test_a_refresh_now_waits_for_an_import_already_running(self):
        """While another thread holds the figure's build lock (the watch's own import) refresh_watched_now waits for it,
        then imports the files as they are; when the lock outlasts its wait it returns False and starts nothing."""
        ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True)
        self.producer.render(OTHER_PDF)
        self.fig.lock.acquire()
        released = threading.Timer(0.3, self.fig.lock.release)
        released.start()
        self.addCleanup(released.cancel)
        self.assertTrue(ps.APP.build_requests.refresh_watched_now(self.fig, 10))
        self.assertEqual((document_store.cur_pages(self.fig) / "figures.pdf").read_bytes(), OTHER_PDF)
        self.producer.render(MINI_PDF)
        with self.fig.lock:
            self.assertFalse(ps.APP.build_requests.refresh_watched_now(self.fig, 0.05))
        self.assertEqual(document_store.state_snapshot(self.fig)["seq"], 2)

    def test_a_refresh_now_returns_at_its_wait_while_a_slow_import_goes_on(self):
        """An import whose render outlasts the wait: refresh_watched_now returns False when the wait is over, and the
        import it started still finishes on its own and puts the new PDF on screen."""
        ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True)
        self.producer.render(OTHER_PDF)
        rendering = Path(self.tmp.name) / "rendering"
        rendering.touch()

        def refresh():
            """The first of these starts the import, any other finds it at work."""
            self.assertFalse(ps.APP.build_requests.refresh_watched_now(self.fig, 0.3))
            self.assertTrue(self.fig.lock.locked(), "the refresh waited for the import to end")
            return True

        with mock.patch.dict(os.environ, {"LIMN_TEST_PDFTOPPM_WAITS": str(rendering)}):
            self.assertLess(least_seconds(refresh, 0.3 + 0.5), 0.3 + 0.5)
            rendering.unlink()
            self.assertTrue(self.fig.lock.acquire(timeout=30))  # the import runs on until it is done
        self.fig.lock.release()
        self.assertEqual((document_store.cur_pages(self.fig) / "figures.pdf").read_bytes(), OTHER_PDF)

    def test_a_refresh_now_of_unchanged_or_unwatched_files_does_nothing(self):
        """Nothing changed since the import, or a document built from source: False, and no build is counted."""
        ps.APP.build_requests.init_doc(self.fig, no_build=False, wait=True)
        for doc in (self.fig, ps.APP.docs[0]):
            with self.subTest(doc=doc.key):
                self.assertFalse(ps.APP.build_requests.refresh_watched_now(doc, 10))
        self.assertEqual(
            (document_store.state_snapshot(self.fig)["seq"], document_store.state_snapshot(ps.APP.docs[0])["state"]),
            (1, "idle"),
        )

    def test_rebuild_refuses_a_figure_document_and_its_changes_answer_carries_the_overlay(self):
        """POST /api/rebuild is 400 view_only_no_rebuild (its pages follow its files, whatever pins it takes). The
        changes answer of this figure folder outside Git has no history but carries the overlay of its builds (see
        revisions/tests/test_figure_revisions.py). A snippet is no longer refused: a figure document takes line pins
        (see pins/editing/tests/test_figure_pins.py)."""
        code, _, body = split_resp(self.talk(req("POST", "/api/rebuild?doc=fig")))
        self.assertEqual((code, json.loads(body)["reason"]), (400, "view_only_no_rebuild"))
        self.assertNotIn("보기 전용", json.loads(body)["error"])  # the sentence holds for a figure document too
        code, _, body = split_resp(self.talk(req("GET", "/api/revisions?doc=fig")))
        self.assertEqual((code, json.loads(body)["available"]), (200, False))
        self.assertIn("overlay", json.loads(body))
