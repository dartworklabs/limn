"""The offline Typst boundary, publication lifecycle and HTTP pin contract."""

import errno
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from xml.etree import ElementTree

import pytest
from hypothesis import given, strategies as st

from limn.builds import (
    build_history_store,
    build_inputs_queries,
    document_store,
    mapped_build,
    source_mtime_store,
    source_parse,
    source_scan_queries,
    typst_parse,
)
from limn.builds.queries import LineMapGeometry
from limn.builds.values import BuildBusy, BuildFailed, BuildOk, BuildSkipped
from limn.runtime.documents import Doc

from helpers import Base, jreq, pick, ps, req, set_config, split_resp


def stray_file(path: bytes) -> bool:
    """Write a small file at `path`; False when the file system refuses the name, as the one of macOS does for bytes
    that are not UTF-8."""
    try:
        with open(path, "wb") as stray:
            stray.write(b"x")
    except OSError as error:
        if error.errno == errno.EILSEQ:
            return False
        raise
    return True


@given(st.binary(min_size=16, max_size=16), st.sampled_from(["ok", "fail", "ok_errors", None]))
def test_publication_identity_belongs_to_the_named_build_independently_of_the_last_attempt(digest, state):
    """Only the named publication's own recorded fingerprint can identify the Typst entry point."""
    fingerprint = digest.hex()
    other = bytes(byte ^ 1 for byte in digest).hex()
    by = {"pages": {"src_hash": fingerprint}, "pages-20260101000000": {"src_hash": other}}
    history = {"by": by, "last": {"state": state, "build": "pages-20260101000000"}}
    assert source_parse.publication_matches(history, "pages", fingerprint)
    assert not source_parse.publication_matches(history, "pages", other)
    assert not source_parse.publication_matches(history, "pages-20260101000001", fingerprint)
    by["pages"]["seeded"] = True
    assert not source_parse.publication_matches(history, "pages", fingerprint)


@pytest.mark.parametrize(
    "fragment",
    [
        ["../other.typ", 1, 1, 0, 0, 1, 1],
        [".private/test.typ", 1, 1, 0, 0, 1, 1],
        ["a.typ", True, 1, 0, 0, 1, 1],
        ["a.typ", 2, 1, 0, 0, 1, 1],
        ["a.typ", 1, 2, 0, 0, 1, 1],
        ["a.typ", 1, 1, 0, 0, 1, float("nan")],
        ["a.typ", 1, 1, 0.5, 0, 1, 1],
        ["a.typ", 1, 1, 0, 0, 0, 1],
    ],
)
def test_invalid_fragment_rejects_publication(fragment):
    """A corrupt map cannot supply a partial match."""
    with pytest.raises(ValueError):
        typst_parse.parse({"version": 1, "pages": 1, "marks": [fragment]}, {"a.typ": ["text"]})


def test_typst_lines_become_the_lines_of_every_reader():
    """Typst ends a line at a form feed, U+2028 and three more characters that stand inside a line for every reader of
    the file: its line 3 of 'x', 'a FF b', 'c' is the file's line 2, its 4 the file's 3. A file without such a character,
    a line past the end and a row that is no mark keep what the helper said."""
    box = [1, 0.1, 0.1, 0.2, 0.1]
    files = {"odd.typ": ["x", "a\x0cb", "c\x0b\x85\u2028\u2029d", "e"], "plain.typ": ["x", "y"]}
    given = [["odd.typ", n, *box] for n in (1, 2, 3, 4, 8, 9, 10)] + [["plain.typ", 2, *box], ["odd.typ"]]
    got = typst_parse.in_source_lines({"version": 1, "pages": 1, "marks": given}, files)["marks"]
    assert [row[1] for row in got[:-1]] == [1, 2, 2, 3, 3, 4, 10, 2]
    assert got[-1] == ["odd.typ"]
    plain = {"version": 1, "pages": 1, "marks": given[-2:]}
    assert typst_parse.in_source_lines(plain, {"plain.typ": ["x", "y"]}) is plain


class Typst(Base):
    """Serve a Typst section next to a LaTeX manuscript using real build locks and HTTP parsing."""

    def setUp(self):
        super().setUp()
        main = self.src / "paper.typ"
        main.write_text('#include "section.typ"\n')
        self.section = self.src / "section.typ"
        self.section.write_text("First paragraph.\n\nSecond paragraph.\n")
        self.doc = Doc("paper", "Typst", "typst", self.src, main, paths=ps.APP.C.paths)
        ps.APP.set_docs([ps.APP.docs[0], self.doc])
        self.builds = ps.APP.build_requests

    def test_missing_tool_preserves_source_and_requires_no_download(self):
        """Failure is actionable and the original manuscript has no build output."""
        with patch("limn.builds.mapped_build.shutil.which", return_value=None):
            result = self.builds.build_all(self.doc)
        self.assertIsInstance(result, BuildFailed)
        self.assertIn("cargo install", result.detail)
        self.assertEqual(result.src_hash, source_scan_queries.doc_fingerprint(self.doc, ps.APP.C.state))
        self.assertFalse((self.src / "paper.pdf").exists())

    def test_the_copy_a_killed_build_left_goes_with_the_next_build(self):
        """The copy may be hundreds of MB, and a server that was killed cannot remove it itself."""
        paths = ps.APP.C.paths
        code = (
            "import os, signal, sys\nfrom pathlib import Path\nfrom limn.builds import document_store, mapped_build\n"
            "from limn.runtime.documents import Doc, RunPaths\nsrc, main, state = map(Path, sys.argv[1:])\n"
            "doc = Doc('paper', 'Typst', 'typst', src, src / 'paper.typ', paths=RunPaths(src, main, state))\n"
            "mapped_build.shutil.which = lambda name: '/bin/limn-typst'\n"
            "mapped_build.run_logged = lambda *args, **kwargs: os.kill(os.getpid(), signal.SIGKILL)\n"
            "mapped_build.compile_typst(doc, document_store.BuildConfig(state, 150, 5), None, lambda signature: None)\n"
        )
        killed = subprocess.run(
            [sys.executable, "-c", code, str(paths.src), str(paths.main), str(paths.state)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(killed.returncode, -signal.SIGKILL, killed.stderr)
        self.assertEqual(len([p for p in self.doc.dir.iterdir() if p.is_dir()]), 1)
        with patch("limn.builds.mapped_build.shutil.which", return_value=None):
            self.assertIsInstance(self.builds.build_all(self.doc), BuildFailed)
        self.assertEqual([p for p in self.doc.dir.iterdir() if p.is_dir()], [])

    def test_same_typst_files_in_different_roots_have_distinct_fingerprints(self):
        """The input names and file bytes alone cannot tell the two registered trees apart."""
        hashes = set()
        for name in ("first", "second"):
            root = self.src / name
            root.mkdir()
            main = root / "paper.typ"
            main.write_text("Same text.")
            doc = Doc("paper", "Paper", "typst", root, main, paths=ps.APP.C.paths)
            hashes.add(source_scan_queries.doc_fingerprint(doc, ps.APP.C.state))
        self.assertEqual(len(hashes), 2)

    def test_timeout_and_protocol_mismatch_keep_the_screen(self):
        """A timed-out helper and a mismatched installation fail without publishing any pages."""
        with patch("limn.builds.mapped_build.shutil.which", return_value="/bin/limn-typst"):
            for response, kind in [((None, "too slow", True), "timeout"), ((1, "usage: limn-typst", False), "typst")]:
                with patch("limn.builds.mapped_build.run_logged", return_value=response):
                    result = self.builds.build_all(self.doc)
                self.assertIsInstance(result, BuildFailed)
                self.assertEqual(result.kind, kind)
                self.assertFalse((self.doc.dir / "pages.cur").exists())
                if kind == "typst":
                    self.assertIn("cargo install", result.detail)

    def test_the_errors_of_a_failed_build_are_told_with_their_lines(self):
        """What the helper prints of an error is an error of the build: its line, and its file when that is not the main
        one. A warning is none, and an error that names a file outside the manuscript, or none, has no line."""
        printed = (
            "paper.typ:2: warning: unknown font family: nosuch\n"
            "paper.typ:3: unknown variable: undefnd\n"
            "section.typ:1: unclosed delimiter\n"
            "lib/src/draw.typ:9: assertion failed\n"
            "error: too deep\n"
            'Error: "Typst compilation failed"\n'
        )
        with (
            patch("limn.builds.mapped_build.shutil.which", return_value="/bin/limn-typst"),
            patch("limn.builds.mapped_build.run_logged", return_value=(1, printed, False)),
        ):
            result = self.builds.build_all(self.doc)
        self.assertIsInstance(result, BuildFailed)
        self.assertEqual(
            result.errors,
            [
                {"line": 3, "msg": "unknown variable: undefnd"},
                {"line": 1, "msg": "section.typ: unclosed delimiter"},
                {"line": None, "msg": "draw.typ: assertion failed"},
                {"line": None, "msg": "too deep"},
            ],
        )

    def test_watch_does_not_rebuild_the_revision_just_pulled(self):
        """A pull updates the tree before the snapshot. Even a failed compile waits for another edit."""
        set_config(git_pull=True)

        @contextmanager
        def checkout():
            self.section.write_text("Pulled a different revision.")
            yield {}

        with (
            patch.object(self.builds, "pull", checkout),
            patch("limn.builds.mapped_build.shutil.which", return_value=None),
        ):
            self.assertIsInstance(self.builds.compile(self.doc), BuildFailed)
        with patch.object(self.builds, "build_async") as start:
            self.builds.watch_sources_round(threading.Event())
            start.assert_not_called()
            self.section.write_text("Edited locally.")
            self.builds.watch_sources_round(threading.Event())
            start.assert_called_once_with(self.doc)

    def test_multi_file_drag_does_not_guess_a_file(self):
        """Single taps and multi-line drags can resolve. A drag spanning two files cannot."""
        out = self.src.parent
        marks = [
            ["paper.typ", 1, 1, 0.1, 0.1, 0.4, 0.1],
            ["section.typ", 1, 1, 0.1, 0.3, 0.4, 0.1],
            ["section.typ", 3, 1, 0.1, 0.5, 0.4, 0.1],
        ]
        (out / "typst.json").write_text(json.dumps(dict(version=1, pages=1, marks=marks)))
        geometry = LineMapGeometry(self.src, out)
        self.assertIsNone(geometry.hit(1, (0.1, 0.1, 0.4, 0.5)))
        self.assertEqual(geometry.hit(1, (0.25, 0.35, 0, 0)), (self.section, 1, 1))
        self.assertEqual(geometry.hit(1, (0.1, 0.3, 0.4, 0.3)), (self.section, 1, 3))

    def test_snapshot_omits_hidden_state_and_links(self):
        """The snapshot is a file allowlist and never follows a link."""
        (self.src / ".hidden.typ").write_text("private")
        (self.src / "linked.typ").symlink_to(self.section)
        (self.src / "other").mkdir()
        (self.src / "other" / "data.json").write_text("{}")
        dest = self.src.parent / "copy"
        scan = mapped_build._mapped_snapshot(self.doc, self.src / "other", dest)
        self.assertEqual(set(scan), {"paper.typ", "section.typ"})
        self.assertEqual(set(scan), {p.name for p in dest.iterdir()})

    def test_snapshot_holds_every_kind_of_file_a_typst_function_loads(self):
        """A journal's citation style, the plugin of a package kept in the manuscript folder, binary data, a raw block's
        theme and its syntax are files a source names; left out, the document that names one does not build."""
        kinds = {"journal.csl", "plugin.wasm", "data.cbor", "raw.tmTheme", "raw.sublime-syntax"}
        for name in kinds:
            (self.src / name).write_text("x")
        scan = mapped_build._mapped_snapshot(self.doc, ps.APP.C.state, self.src.parent / "copy")
        self.assertEqual(set(scan), {"paper.typ", "section.typ"} | kinds)

    def test_snapshot_omits_a_file_whose_name_is_not_utf8(self):
        """A figure unpacked from an archive with EUC-KR names is one no Typst source can name. The helper stops on such a
        name, so it is left out and the document still builds."""
        if not stray_file(os.fsencode(self.src) + b"/\xb1\xd7\xb8\xb2.png"):
            self.skipTest("this file system refuses a name that is not UTF-8")
        dest = self.src.parent / "copy"
        scan = mapped_build._mapped_snapshot(self.doc, ps.APP.C.state, dest)
        self.assertEqual(set(scan), {"paper.typ", "section.typ"})
        self.assertEqual(set(scan), {p.name for p in dest.iterdir()})

    def test_a_file_no_typst_source_can_name_never_makes_the_manuscript_look_modified(self):
        """No build reads such a file, so one saved later is no edit: it neither marks the PDF on screen as older than the
        manuscript, which no rebuild could clear, nor has the watch build again."""
        saved = max(f.stat().st_mtime for f in (self.doc.main, self.section))
        watched = mapped_build.mapped_signature(self.doc, ps.APP.C.state)
        folder = os.fsencode(self.src)
        os.mkdir(folder + b"/a\\b")
        made = [name for name in (b"/\xb1\xd7\xb8\xb2.png", b"/a\\c.png", b"/a\\b/d.typ") if stray_file(folder + name)]
        self.assertEqual(made[-2:], [b"/a\\c.png", b"/a\\b/d.typ"])  # the first is a name some file systems refuse
        for name in made:
            os.utime(folder + name, (saved + 3600, saved + 3600))
        self.assertEqual(source_mtime_store.src_mtime(self.doc, ps.APP.C.state, force=True), saved)
        self.assertEqual(mapped_build.mapped_signature(self.doc, ps.APP.C.state), watched)

    def test_the_file_word_keeps_beside_an_open_one_is_no_change_of_the_manuscript(self):
        """Opening the text a Typst manuscript reads in Word writes `~$notes.txt` beside it. Nothing was edited."""
        (self.src / "notes.txt").write_text("n")
        saved = source_mtime_store.src_mtime(self.doc, ps.APP.C.state, force=True)
        watched = mapped_build.mapped_signature(self.doc, ps.APP.C.state)
        lock = self.src / "~$notes.txt"
        lock.write_text("alice")
        os.utime(lock, (saved + 3600, saved + 3600))
        self.assertEqual(source_mtime_store.src_mtime(self.doc, ps.APP.C.state, force=True), saved)
        self.assertEqual(mapped_build.mapped_signature(self.doc, ps.APP.C.state), watched)

    def test_pdf_digest_and_input_list_are_bound_to_snapshot(self):
        """Do not render a helper's map for another PDF."""
        out = self.src.parent
        (out / "document.pdf").write_bytes(b"%PDF-1.4")
        (out / "typst.json").write_text('{"pdf_sha256":"different"}')
        with self.assertRaisesRegex(ValueError, "do not match"):
            mapped_build._typst_companions(out, self.src, {}, "paper.typ")

    def test_a_published_map_is_in_the_files_own_lines(self):
        """A build of a source with a form feed publishes the map, the record and the page count of one numbering: the
        helper's line 3 is the file's line 2, where a pick must land."""
        self.section.write_bytes(b"First.\nSecond\x0cstill second.\n")
        out = self.src.parent / "out"
        out.mkdir()
        (out / "document.pdf").write_bytes(b"%PDF-1.4")
        made = {
            "version": 1,
            "pages": 1,
            "pdf_sha256": hashlib.sha256(b"%PDF-1.4").hexdigest(),
            "inputs": ["paper.typ", "section.typ"],
            "marks": [["section.typ", 3, 1, 0.1, 0.1, 0.2, 0.1]],
        }
        (out / "typst.json").write_text(json.dumps(made))
        scan = {name: source_scan_queries.ScannedSource(b"", 0.0) for name in made["inputs"]}
        got = mapped_build._typst_companions(out, self.src, scan, "paper.typ")
        self.assertEqual(json.loads(got.lines)["marks"], [["section.typ", 2, 1, 0.1, 0.1, 0.2, 0.1]])
        self.assertEqual(got.sources["section.typ"], ["First.", "Second\x0cstill second."])

    def post(self, route, body):
        """Use a real request so document inference and the suggestion checks both run."""
        code, _, out = split_resp(self.talk(jreq("POST", route, body)))
        return code, json.loads(out)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_same_key_and_filename_do_not_reuse_a_different_typst_manuscript(self):
        """The saved inputs name main.typ in either folder. Their published sources still differ."""
        first, second = self.src / "first", self.src / "second"
        for folder in (first, second):
            folder.mkdir()
            (folder / "main.typ").write_text(folder.name)
        for folder in (first, second):
            doc = Doc("paper", "Paper", "typst", folder, folder / "main.typ", paths=ps.APP.C.paths)
            self.assertIsInstance(self.builds.init_doc(doc, no_build=True, wait=True), BuildOk)
            self.assertIsInstance(self.builds.init_doc(doc, no_build=True, wait=True), BuildSkipped)
            pdf = document_store.cur_pages(doc) / doc.pdf_name
            self.assertIn(folder.name, subprocess.check_output(["pdftotext", pdf, "-"], text=True))

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_no_build_restores_the_published_typst_manuscript_after_a_later_failure(self):
        """A timeout on the same inputs or a failed remap leaves the original PDF available to its registration."""
        other = self.src / "other"
        other.mkdir()
        (other / self.doc.main.name).write_text("Other manuscript.")
        first = self.builds.build_all(self.doc)
        self.assertIsInstance(first, BuildOk)
        original = (self.doc.dir / first.build / self.doc.pdf_name).read_bytes()
        set_config(timeout=0)
        for root in (self.src, other):
            with self.subTest(root=root):
                attempt = Doc("paper", "Paper", "typst", root, root / self.doc.main.name, paths=ps.APP.C.paths)
                ps.APP.set_docs([attempt])
                failed = self.builds.init_doc(attempt, no_build=False, wait=True)
                self.assertIsInstance(failed, BuildFailed)
                self.assertEqual(failed.kind, "timeout")
                if root == self.src:
                    self.assertEqual(failed.src_hash, first.src_hash)
                else:
                    self.assertEqual(split_resp(self.talk(req("GET", "/pdf?doc=paper")))[0], 404)
                restart = Doc("paper", "Paper", "typst", self.src, self.doc.main, paths=ps.APP.C.paths)
                ps.APP.set_docs([restart])
                result = self.builds.init_doc(restart, no_build=True, wait=True)
                code, _, body = split_resp(self.talk(req("GET", "/pdf?doc=paper")))
                self.assertEqual(code, 200)
                self.assertEqual(body, original)
                self.assertIsInstance(result, BuildSkipped)
                self.assertEqual(document_store.state_snapshot(restart)["state"], "fail")

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_an_edited_typst_manuscript_keeps_its_pages_over_a_restart(self):
        """A saved edit that does not compile yet is the same document: the pages stay, with --no-build and through a
        failed build. The same edit under another path is another document, and the pages from there are withheld."""

        def start(root, no_build):
            """Register the document at root as a restart does; the result, its state and the PDF a reader gets."""
            doc = Doc("paper", "Paper", "typst", root, root / self.doc.main.name, paths=ps.APP.C.paths)
            ps.APP.set_docs([doc])
            result = self.builds.init_doc(doc, no_build=no_build, wait=True)
            code, _, body = split_resp(self.talk(req("GET", "/pdf?doc=paper")))
            return result, document_store.state_snapshot(doc)["state"], body if code == 200 else None

        other = self.src.parent / "elsewhere"
        shutil.copytree(self.src, other)
        original = start(self.src, False)[2]
        self.assertTrue(original)
        for root in (self.src, other):
            (root / "section.typ").write_text("#let half-written = (\n")
            (root / "added.bib").write_text("% a file the build never read\n")
        for no_build in (True, False, True):
            with self.subTest(no_build=no_build):
                result, state, shown = start(self.src, no_build)
                self.assertIsInstance(result, BuildFailed)
                self.assertEqual((state, shown), ("fail", original))
        for no_build in (False, True):
            result, _state, shown = start(other, no_build)
            self.assertIsInstance(result, BuildFailed)
            self.assertIsNone(shown)
        self.assertEqual(start(self.src, True)[2], original)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_a_typst_edit_made_while_the_server_was_down_is_built_at_startup(self):
        """The watch only sees edits from its first look on, so startup builds an earlier one, with --no-build too,
        and shows the last pages until that build is done. A file whose name no build takes is no edit."""
        (self.src / "odd\\name.csv").write_text("1\n")
        self.assertIsInstance(self.builds.build_all(self.doc), BuildOk)
        self.assertIsInstance(self.builds.init_doc(self.doc, no_build=True, wait=True), BuildSkipped)
        before = split_resp(self.talk(req("GET", "/pdf?doc=paper")))[2]
        self.section.write_text("Another section, written while nothing was watching.\n")
        with patch.object(self.builds, "build_all", return_value=BuildBusy()):
            self.assertIsInstance(self.builds.init_doc(self.doc, no_build=True, wait=True), BuildBusy)
            self.assertEqual(split_resp(self.talk(req("GET", "/pdf?doc=paper")))[2], before)
        self.assertIsInstance(self.builds.init_doc(self.doc, no_build=True, wait=True), BuildOk)
        self.assertNotEqual(split_resp(self.talk(req("GET", "/pdf?doc=paper")))[2], before)
        self.assertIsInstance(self.builds.init_doc(self.doc, no_build=True, wait=True), BuildSkipped)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_an_edit_during_the_startup_check_is_not_recorded_as_built(self):
        """An older fingerprint is replaced by that of the very text it was matched on: text saved a moment later must
        not pass for what the pages show."""
        self.assertIsInstance(self.builds.build_all(self.doc), BuildOk)
        state = ps.APP.C.state
        built = source_scan_queries.doc_fingerprint(self.doc, state)
        path = self.doc.dir / "builds.json"
        history = json.loads(path.read_text())
        history["builds"][-1]["src_hash"] = self.mixed()
        path.write_text(json.dumps(history))
        real = source_scan_queries.scan_sources

        def scan_then_save(*args, **kwargs):
            """Scan the manuscript, then save an edit as an editor would right after."""
            found = real(*args, **kwargs)
            self.section.write_text("Saved during the check.\n")
            return found

        with patch.object(source_scan_queries, "scan_sources", scan_then_save):
            self.builds.init_doc(self.doc, no_build=True, wait=True)
        self.assertEqual(build_history_store.load_builds(self.doc)["builds"][0]["src_hash"], built)
        self.assertNotEqual(source_scan_queries.doc_fingerprint(self.doc, state), built)

    def mixed(self):
        """The fingerprint a release before the binding would have recorded for the manuscript as it is now."""
        scan = source_scan_queries.scan_sources(
            self.doc, self.src, ps.APP.C.state, build_inputs_queries.build_inputs(self.doc)
        )
        return source_scan_queries.mixed_typst_fingerprint(self.doc, scan)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_a_typst_fingerprint_from_before_the_binding_is_matched_whole(self):
        """A restart after an upgrade alone keeps the pages, their marks exact, and an edit from then on does not lose
        them; when the text differed by that restart, the old fingerprint proves nothing."""
        self.assertIsInstance(self.builds.build_all(self.doc), BuildOk)
        self.assertIsInstance(self.builds.build_all(self.doc), BuildOk)
        path = self.doc.dir / "builds.json"
        history = json.loads(path.read_text())
        self.assertEqual(len(history["builds"]), 2)
        for entry in history["builds"]:
            entry["src_hash"] = self.mixed()
        old = json.dumps(history)
        path.write_text(old)
        written = self.section.read_text()

        def restart():
            """What the restart did and the status of /pdf after it."""
            result = self.builds.init_doc(self.doc, no_build=True, wait=True)
            return type(result), split_resp(self.talk(req("GET", "/pdf?doc=paper")))[0]

        self.assertEqual(restart(), (BuildSkipped, 200))
        restated = {entry["src_hash"] for entry in build_history_store.load_builds(self.doc)["builds"]}
        self.assertEqual(restated, {source_scan_queries.doc_fingerprint(self.doc, ps.APP.C.state)})
        self.section.write_text("#let half-written = (\n")
        self.assertEqual(restart(), (BuildFailed, 200))
        self.section.write_text(written)
        path.write_text(old)
        self.section.write_text("#let half-written = (\n")
        self.assertEqual(restart(), (BuildFailed, 404))

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_included_file_becomes_the_main_in_the_same_tree(self):
        """The PDF name and source files stay the same, but the wrapper must disappear."""
        first = self.src / "first" / "main.typ"
        second = self.src / "second" / "main.typ"
        first.parent.mkdir()
        second.parent.mkdir()
        first.write_text('Wrapper\n\n#include "../second/main.typ"\n')
        second.write_text('#include "../section.typ"\n')

        def start(main):
            doc = Doc("paper", "Paper", "typst", self.src, main, paths=ps.APP.C.paths)
            ps.APP.set_docs([doc])
            result = self.builds.init_doc(doc, no_build=True, wait=True)
            pdf = document_store.cur_pages(doc) / doc.pdf_name
            return result, subprocess.check_output(["pdftotext", pdf, "-"], text=True)

        original, text = start(first)
        self.assertIsInstance(original, BuildOk)
        self.assertIn("Wrapper", text)
        self.assertIn("First paragraph.", text)
        self.assertIsInstance(start(first)[0], BuildSkipped)
        replacement, text = start(second)
        self.assertNotIn("Wrapper", text)
        self.assertIn("First paragraph.", text)
        self.assertIsInstance(replacement, BuildOk)
        self.assertNotEqual(original.src_hash, replacement.src_hash)
        self.assertIsInstance(start(second)[0], BuildSkipped)

    def printed(self) -> list[str]:
        """Build the manuscript and return the words of each page of its PDF, a page's words joined by one space."""
        self.assertIsInstance(built := self.builds.build_all(self.doc), BuildOk, built)
        text = subprocess.check_output(["pdftotext", document_store.cur_pages(self.doc) / "paper.pdf", "-"], text=True)
        return [" ".join(page.split()) for page in text.split("\f")[:-1]]

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_a_byte_order_mark_is_no_text_of_the_manuscript(self):
        """Some editors begin a UTF-8 file with a byte-order mark. Typst's own compiler reads past it; read as text, it
        turned the first heading into a plain line and gave a file that begins with a page rule an empty first page."""
        mark = b"\xef\xbb\xbf"
        self.section.write_bytes(mark + b"= Section\n")
        self.doc.main.write_bytes(mark + b'#set page(width: 200pt)\n= Opening\n#include "section.typ"\n')
        self.assertEqual(self.printed(), ["Opening Section"])

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_a_manuscript_that_prints_the_date_is_built(self):
        """A title block with datetime.today() prints this machine's date, or the date at the offset it names."""
        self.section.write_text(
            "#datetime.today().display() #datetime.today(offset: 14).display() #datetime.today(offset: -12).display()\n"
        )

        def dates() -> str:
            """The three dates now: local, UTC+14 and UTC-12."""
            now = datetime.now(timezone.utc)
            return " ".join(
                (now.astimezone(zone)).strftime("%Y-%m-%d")
                for zone in (None, timezone(timedelta(hours=14)), timezone(timedelta(hours=-12)))
            )

        before = dates()
        page = self.printed()[0]
        self.assertTrue(before in page or dates() in page, page)

    @unittest.skipUnless(shutil.which("limn-typst"), "needs limn-typst")
    def test_the_error_says_why_a_file_was_not_read(self):
        """A name with a typing error is the usual reason for a build to fail. The author reads which file was looked for,
        that a file is not UTF-8, or that packages are not downloaded - not that access was denied, as for all of them."""
        (self.src / "legacy.typ").write_bytes(b"\xb0\xa1")
        (self.src / "notes.txt").write_text("x")
        for source, reason in (
            ('#include "chapter/none.typ"', "file not found (searched at chapter/none.typ)"),
            ('#image("gone.png")', "file not found (searched at gone.png)"),
            ('#include "legacy.typ"', "file is not valid UTF-8"),
            ('#include "notes.txt"', "not a Typst source file"),
            ('#import "@preview/cetz:0.2.0"', "failed to load file (Limn downloads no packages)"),
        ):
            with self.subTest(source=source):
                self.section.write_text("\n" + source + "\n")
                failed = self.builds.build_all(self.doc)
                self.assertIsInstance(failed, BuildFailed)
                self.assertIn("section.typ:2: " + reason + "\n", failed.output)

    @unittest.skipUnless(shutil.which("limn-typst"), "needs limn-typst")
    def test_the_error_names_the_line_of_a_data_file(self):
        """The author goes to the broken entry of a bibliography or a table, which can be hundreds of lines down."""
        files = {
            "refs.bib": (
                '#bibliography("/refs.bib")',
                "@article{a,\n title={가},\n}\n\n@article{b\n title={U}\n}\n\n@article{c,\n title={V},\n}\n",
                6,
            ),
            "d.json": ('#json("/d.json")', '{\n "a": 1,\n "b": oops\n}\n', 3),
            "d.csv": ('#csv("/d.csv")', "a,b\r\n1,2\r\n1,2,3\r\n", 3),
        }
        for name, (call, broken, line) in files.items():
            with self.subTest(name=name):
                (self.src / name).write_bytes(broken.encode())
                self.section.write_text(call + "\n")
                failed = self.builds.build_all(self.doc)
                self.assertIsInstance(failed, BuildFailed)
                self.assertRegex(failed.output, r"(?m)^%s:%d: " % (name, line))

    @unittest.skipUnless(shutil.which("limn-typst"), "needs limn-typst")
    def test_a_warning_names_its_file_and_line_and_is_told_from_the_error(self):
        """A failed build's report lists the warnings above the errors. The author finds the place of each, and which of
        them stopped the build."""
        (self.src / "look.typ").write_text('\n\n#set text(font: "No Such Font")\nWords.\n')
        self.section.write_text('#include "look.typ"\n#unknown-name\n')
        failed = self.builds.build_all(self.doc)
        self.assertIsInstance(failed, BuildFailed)
        self.assertIn("look.typ:3: warning: unknown font family: no such font\n", failed.output)
        self.assertIn("section.typ:2: unknown variable: unknown-name", failed.output)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_repeated_table_entries_keep_their_own_source_lines(self):
        """Equal printed words on separate rows are independent source spans, even after a Unicode prefix."""
        self.section.write_text("#table(columns: 2,\n  [café], [Equal],\n  [beta], [Equal],\n)\n")
        self.assertIsInstance(self.builds.build_all(self.doc), BuildOk)
        pdf = document_store.cur_pages(self.doc) / "paper.pdf"
        xml = subprocess.check_output(["pdftotext", "-bbox", pdf, "-"])
        rows = []
        for word in ElementTree.fromstring(xml).iter():
            if word.text == "Equal":
                x, y, r, b = [float(word.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]
                selected = pick(dict(page=1, x0=x, y0=y, x1=r, y1=b), doc=self.doc)
                rows.append((selected["lo"], selected["hi"]))
        self.assertEqual(rows, [(2, 2), (3, 3)])

    def dragged(self, words: str) -> dict:
        """The answer to a drag over the first place where the PDF prints these words in a row."""
        pdf = document_store.cur_pages(self.doc) / "paper.pdf"
        xml = subprocess.check_output(["pdftotext", "-bbox", pdf, "-"])
        found = [w for w in ElementTree.fromstring(xml).iter() if w.tag.endswith("word")]
        want = words.split()
        at = next(i for i in range(len(found)) if [w.text for w in found[i : i + len(want)]] == want)
        ends = [[float(w.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")] for w in found[at : at + len(want)]]
        x, y, r, b = (
            pick_of(axis) for pick_of, axis in zip((min, min, max, max), zip(*ends, strict=True), strict=True)
        )
        return pick(dict(page=1, x0=x, y0=y, x1=r, y1=b), doc=self.doc)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_text_handed_to_a_template_is_picked_where_the_manuscript_writes_it(self):
        """A title, an author and a heading that a template sets were refused, or answered with the template's line. A name
        in a sentence, long or not, leaves the sentence one answer. A drag over two files answers the longer part and
        says so. The pin's boxes are found again after an edit above it and a rebuild."""
        (self.src / "template.typ").write_text(
            "#let conf(title: none, by: (), doc) = {\n  strong(title)\n  [ by #by.join([ and ]) \\ ]\n  doc\n}\n"
            '#let plant = "Riverside combined heat"\n#let foot = [Set by the office.]\n'
        )
        self.doc.main.write_text(
            '#import "template.typ": *\n#show: conf.with(\n  title: "Heat pumps in old houses",\n'
            '  by: ("Ada",\n    "Grace"),\n)\nThe #plant plant runs.\n\n#foot \\\nA longer closing row stands here.\n'
        )
        self.assertIsInstance(built := self.builds.build_all(self.doc), BuildOk, built)
        for words, line in [("pumps in old", 3), ("Ada", 4), ("Grace", 5), ("combined heat plant runs.", 7)]:
            got = self.dragged(words)
            self.assertEqual(
                (got["file"], got["lo"], got["hi"], got["warn"]), (str(self.doc.main), line, line, ""), words
            )
            self.assertTrue(got["levels"][0]["boxes"])
        both = self.dragged("Set by the office. A longer closing row stands here.")
        self.assertEqual((both["file"], both["lo"], both["hi"]), (str(self.doc.main), 10, 10))
        self.assertIn("66%", both["warn"])
        self.doc.main.write_text("// Draft\n" + self.doc.main.read_text())
        self.assertEqual(self.dragged("Grace")["lo"], 6)
        self.assertIsInstance(self.builds.build_all(self.doc), BuildOk)
        self.assertEqual((again := self.dragged("Grace"))["lo"], 6)
        self.assertTrue(again["levels"][0]["boxes"])

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("limn-typst", "pdftotext", "pdftoppm", "pdfinfo")),
        "needs limn-typst and Poppler",
    )
    def test_publish_select_move_fail_and_recover(self):
        """Derive the drag independently from the PDF, then exercise old builds and the watch."""
        first = self.builds.build_all(self.doc)
        self.assertIsInstance(first, BuildOk)
        pages = document_store.cur_pages(self.doc)
        self.assertEqual(build_inputs_queries.build_reads(self.doc), {"paper.typ", "section.typ"})
        xml = subprocess.check_output(["pdftotext", "-bbox", pages / "paper.pdf", "-"])
        word = next(e for e in ElementTree.fromstring(xml).iter() if e.text == "Second")
        x, y, r, b = [float(word.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]
        drag = dict(page=1, x0=x, y0=y, x1=r, y1=b, pdf_build=pages.name)
        result = pick(drag, doc=self.doc)
        self.assertEqual((result["file"], result["lo"], result["via"]), (str(self.section), 3, "typst"))
        self.assertTrue(result["levels"][0]["boxes"])
        self.assertEqual(pick(dict(drag, x0=1, y0=1, x1=9, y1=9), doc=self.doc)["kind"], "region")
        pin = dict(
            file="section.typ", lo=3, hi=3, note="Check", suggest={"base": "Second paragraph.", "text": "Revised."}
        )
        code, created = self.post("/api/pin", pin)
        self.assertEqual(code, 200, created)
        self.assertEqual(self.pin(created["id"])["doc"], "paper")
        self.section.write_text("#pagebreak()\n" + self.section.read_text())
        self.assertEqual(pick(drag, doc=self.doc)["lo"], 4)
        code, conflict = self.post("/api/pin", pin)
        self.assertEqual((code, conflict["reason"]), (409, "suggest_base_changed"))
        with patch.object(self.builds, "build_async", side_effect=self.builds.build_all) as watched:
            self.builds.watch_sources_round(threading.Event())
            watched.assert_called_once_with(self.doc)
            moved = document_store.cur_pages(self.doc)
            self.assertNotEqual(pages, moved)
            ps.APP.assembly.pins.startup.maintain()
            self.assertEqual(pick(drag, doc=self.doc)["lo"], 4)
            code, _, body = split_resp(self.talk(req("GET", "/api/pins?doc=paper")))
            self.assertEqual(code, 200)
            adjusted = next(pin for pin in json.loads(body) if pin["id"] == created["id"])
            self.assertEqual((adjusted["lo"], adjusted["boxes"][0]["page"], adjusted["suggest_state"]), (4, 2, "ready"))
            self.section.write_text("#let broken = (")
            self.builds.watch_sources_round(threading.Event())
            self.builds.watch_sources_round(threading.Event())
            self.assertEqual(watched.call_count, 2)
            self.assertEqual(document_store.cur_pages(self.doc), moved)
            self.assertEqual(pick(drag, doc=self.doc)["kind"], "region")
            self.section.write_text("Recovered.")
            self.builds.watch_sources_round(threading.Event())
            self.assertNotEqual(document_store.cur_pages(self.doc), moved)
