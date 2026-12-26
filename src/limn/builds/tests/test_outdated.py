"""Is the PDF on screen older than its manuscript (docs/handbook/build-sync.md §원고 변화 감지)?

The build on screen keeps what it read. page_validity.outdated makes that record again over the manuscript and compares;
the summaries (limn.builds.queries) say it as stale_build. The `tex` cases build one manuscript that reads a file in
every way with the real latexmk; the others use a latexmk stand-in that writes the recorder file it is told to. Typst,
HWP and Word documents keep no such record: the process that built them remembers what their pages were made from.

Run: uv run pytest -q src/limn/builds/tests/test_outdated.py
"""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from limn.builds import (
    assemble_builds,
    cold_recipe,
    document_store,
    file_identity_queries,
    freshness_queries,
    latex_build,
    latexmk_service,
    manuscript_copy_service,
    page_validity,
    run as build_run,
    run_reads,
    source_list_queries,
    source_mtime_store,
)
from limn.builds.answer import build_failure_log
from limn.builds.service import BuildRequests
from limn.builds.values import BuildFailed, BuildOk, BuildUnchanged
from limn.platform import tex_names
from limn.runtime.documents import Doc, RunPaths

from helpers import fs_calls, needs_tex, opened

LATEXMK = """#!/bin/sh
for a; do main=$a; done
stem=${main%.tex}
echo "$@" >> "$LIMN_TEST_CALLS"
[ -n "$LIMN_TEST_DURING" ] && sh -c "$LIMN_TEST_DURING"
[ -f fail ] && exit 12
cp "$main" "$stem.pdf"
for s in synctex.gz log aux; do echo x > "$stem.$s"; done
{ printf 'PWD %s\\nINPUT %s\\n' "$PWD" "$main"; for f in $LIMN_TEST_READS; do [ -f "$f" ] && echo "INPUT $f"; done; } > "$stem.fls"
exit 0
"""
PDFTOPPM = "#!/bin/sh\nprintf 'P6\\n2 1\\n255\\n\\377\\377\\377\\0\\0\\0'\n"
PDFINFO = "#!/bin/sh\necho 'Pages:          1'\n"
HOUR = 3600
READERS = (cold_recipe, latexmk_service, page_validity, run_reads)  # the modules that read a file's text or its digest


@contextlib.contextmanager
def read_everywhere(name: str, stand_in: Callable[..., object]) -> Iterator[None]:
    """stand_in in place of file_identity_queries.<name> in every module that reads by it."""
    readers = [module for module in READERS if hasattr(module, name)]
    assert readers, name
    with contextlib.ExitStack() as patches:
        for module in readers:
            patches.enter_context(mock.patch.object(module, name, stand_in))
        yield


class Built(unittest.TestCase):
    """One LaTeX document in a folder of its own, saved hours ago."""

    def setUp(self):
        """The folders and the document; no build yet."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.ms, self.state = self.top / "ms", self.top / "state"
        self.ms.mkdir()
        self.write("main.tex", "\\documentclass{article}\\begin{document}A\\end{document}\n")
        self.doc = self.document("ms", "main.tex")
        self.cfg = document_store.BuildConfig(state=self.state, dpi=36, timeout=120)

    def document(self, key: str, main: str) -> Doc:
        """A LaTeX document of the folder."""
        folder = self.state / key
        folder.mkdir(parents=True)
        return Doc(key, key, "tex", self.ms, self.ms / main, paths=RunPaths(self.ms, self.ms / main, folder))

    def write(self, name: str, text: str, ago: float = 5 * HOUR) -> Path:
        """Save a manuscript file so that it bears a time `ago` seconds back."""
        path = self.ms / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (time.time() - ago,) * 2)
        return path

    def rebuild(self, doc: Doc | None = None):
        """One tracked build, as a rebuild request makes it."""
        doc = doc or self.doc
        return build_run.run_tracked(
            doc, self.state, lambda: latex_build.compile_tex(doc, self.cfg, None), "t0", build_failure_log
        )

    def outdated(self, doc: Doc | None = None) -> bool | None:
        """page_validity.outdated for the pages on screen."""
        doc = doc or self.doc
        return page_validity.outdated(doc, document_store.cur_pages(doc))


class StandIn(Built):
    """The rules, with a latexmk that reads what LIMN_TEST_READS names."""

    def setUp(self):
        """The stand-ins first on PATH."""
        super().setUp()
        tools = self.top / "bin"
        tools.mkdir()
        for name, text in (("latexmk", LATEXMK), ("pdftoppm", PDFTOPPM), ("pdfinfo", PDFINFO)):
            (tools / name).write_text(text, encoding="utf-8")
            (tools / name).chmod(0o755)
        self.calls = self.top / "calls"
        env = {
            "PATH": str(tools) + os.pathsep + os.environ["PATH"],
            "LIMN_TEST_CALLS": str(self.calls),
            "LIMN_TEST_READS": "a.tex data.csv local.cfg linked.tex main.aux",
            "LIMN_TEST_DURING": "",
        }
        patched = mock.patch.dict(os.environ, env)
        patched.start()
        self.addCleanup(patched.stop)

    def test_a_file_that_came_and_would_be_read_is_built_in(self):
        """The text asks for local.cfg if it exists. Once it is there the PDF is out of date, and the rebuild runs
        latexmk with -g - latexmk itself knows of no such file - instead of answering that nothing changed."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        first = self.rebuild()
        self.assertIsInstance(first, BuildOk)
        self.assertIs(self.outdated(), False)
        self.write("local.cfg", "x\n")
        self.assertIs(self.outdated(), True)
        again = self.rebuild()
        self.assertIsInstance(again, BuildOk)
        self.assertIn("-g", self.calls.read_text().splitlines()[-1].split())
        self.assertIs(self.outdated(), False)
        self.assertIsInstance(self.rebuild(), BuildUnchanged)

    def test_a_picture_that_is_found_first_counts_whatever_it_is_called(self):
        """A figure printed as .png with its width in \\textwidth, in a folder of its own and named as the manuscript is:
        the .pdf that comes beside it is found before it. The manuscript's own PDF beside the main file is no picture."""
        os.environ["LIMN_TEST_READS"] = "figs/main.png"
        self.write("main.tex", "\\graphicspath{{figs/}}\n\\includegraphics[width=0.5\\textwidth]{main}\n")
        self.write("figs/main.png", "png")
        self.rebuild()
        self.write("main.pdf", "an older export")
        self.assertIs(self.outdated(), False)
        self.write("figs/main.pdf", "pdf")
        self.assertIs(self.outdated(), True)
        self.assertIsInstance(self.rebuild(), BuildOk)

    def test_the_last_pdf_is_not_left_where_a_picture_of_its_name_is_looked_for(self):
        """TeX looks beside the main file before it looks in the folders of \\graphicspath. The PDF a warm build copy
        keeps there would be printed in the place of figs/main.png. Any other manuscript keeps it, and builds warm."""
        os.environ["LIMN_TEST_READS"] = "figs/main.png a.tex"
        self.write("figs/main.png", "png")
        for picture, kept in (("main", False), ("other", True)):
            with self.subTest(picture=picture):
                self.write("main.tex", "\\graphicspath{{figs/}}\\includegraphics{%s}\n" % picture)
                self.write("a.tex", "AAA\n")
                self.rebuild()
                self.write("a.tex", "BBB\n")
                seen = self.top / "seen"
                with mock.patch.dict(os.environ, {"LIMN_TEST_DURING": "ls > '%s'" % seen}):
                    self.assertIsInstance(self.rebuild(), BuildOk)
                self.assertEqual("main.pdf" in seen.read_text().split(), kept)

    def test_a_file_no_build_read_makes_nothing_new(self):
        """A new note and an edited one leave the PDF up to date, and a rebuild answers so without running latexmk,
        also when a build of the folder's other document made none of it."""
        self.write("notes.tex", "a\n")
        self.rebuild()
        self.write("notes.tex", "b\n", ago=0)
        self.write("more.tex", "c\n", ago=0)
        self.assertIs(self.outdated(), False)
        self.assertIsInstance(self.rebuild(), BuildUnchanged)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_a_file_saved_through_a_link_while_the_build_reads_it_counts_as_changed(self):
        """A linked file lies outside the build copy, so the build reads it in place. Saved while latexmk runs, it is
        not known which text was printed: the PDF is out of date until a build runs undisturbed."""
        far = self.top / "far.tex"
        far.write_text("AAA\n")
        (self.ms / "linked.tex").symlink_to(far)
        with mock.patch.dict(os.environ, {"LIMN_TEST_DURING": "echo BBB > '%s'" % far}):
            self.assertIsInstance(self.rebuild(), BuildOk)
        self.assertIs(self.outdated(), True)
        self.assertIsInstance(self.rebuild(), BuildOk)
        self.assertIs(self.outdated(), False)

    def test_a_link_a_run_makes_is_not_read_through(self):
        """What the build copy holds after a run may be a link the run made. The manuscript's own links are followed;
        any other that leads out of the copy is not opened, also in the place of a manuscript file, and also under the
        name of a style file."""
        far = self.top / "far.txt"
        far.write_text("elsewhere\n")
        away = self.top / "away.tex"
        away.write_text("\\input{data}\n")
        self.write("chapter.tex", "own\n")
        near = self.top / "near.tex"
        near.write_text("own\n")
        (self.ms / "linked.tex").symlink_to(near)
        self.write("data.csv", "elsewhere\n")
        making = (
            "ln -sf '%s' made.txt; ln -sf '%s' data.csv; ln -sf '%s' chapter.tex; mkdir -p d; ln -sfn '%s' d/up"
            % (far, far, away, self.top)
        )
        reads = "made.txt data.csv chapter.tex d/up/far.txt linked.tex"
        opened_files: set[str] = set()

        def noted(read: Callable[..., object]) -> Callable[..., object]:
            """`read`, which notes the file it is given as it lies at that moment."""

            def reading(f: Path, *rest: object) -> object:
                """Read f."""
                opened_files.add(os.path.realpath(f))
                return read(f, *rest)

            return reading

        with (
            mock.patch.dict(os.environ, {"LIMN_TEST_DURING": making, "LIMN_TEST_READS": reads}),
            read_everywhere("file_digest", noted(file_identity_queries.file_digest)),
            read_everywhere("head_text", noted(file_identity_queries.head_text)),
        ):
            self.rebuild()
            styles = cold_recipe.cold_digest(self.doc, [str(self.doc.build / "made.txt")], None)
        self.assertTrue(opened_files.isdisjoint({str(far), str(away)}))
        self.assertIn(str(near), opened_files)
        self.assertEqual(len(styles), 32)
        recipe = page_validity.stored_recipe(document_store.cur_pages(self.doc))
        assert recipe is not None
        reads_now = recipe.reads
        assert reads_now is not None
        self.assertEqual(reads_now.inside, {"main.tex", "data.csv", "chapter.tex", "linked.tex"})
        self.assertIn(str(far), reads_now.outside)
        self.assertIs(self.outdated(), True)  # which data.csv was printed is not known

    def test_a_file_the_run_wrote_is_not_part_of_the_manuscript(self):
        """The .aux a run writes and reads back is in the recorder file; that the manuscript has none, or an old one,
        says nothing about the PDF."""
        self.rebuild()
        self.assertIs(self.outdated(), False)
        self.write("main.aux", "old\n")
        self.rebuild()
        self.assertIs(self.outdated(), False)

    def test_a_failed_build_leaves_the_question_to_the_pages_on_screen(self):
        """An edit that does not build, then the text as it was: the PDF on screen is right again."""
        self.write("a.tex", "AAA\n")
        self.rebuild()
        self.write("a.tex", "BBB\n", ago=0)
        self.write("fail", "")
        self.assertIsInstance(self.rebuild(), BuildFailed)
        self.assertIs(self.outdated(), True)
        self.write("a.tex", "AAA\n", ago=0)
        self.assertIs(self.outdated(), False)

    def test_a_latexmkrc_that_only_a_failed_build_had_leaves_no_mark(self):
        """A latexmkrc that breaks the build and is taken away again: the build copy still holds it, the manuscript is
        the one the pages were made from."""
        self.rebuild()
        self.write(".latexmkrc", "$pdf_mode = 4;\n")
        self.write("fail", "")
        self.assertIsInstance(self.rebuild(), BuildFailed)
        self.assertIs(self.outdated(), True)
        (self.ms / ".latexmkrc").unlink()
        self.assertIs(self.outdated(), False)

    def test_a_file_that_came_counts_though_the_server_died_building_it_in(self):
        """The build copy of a build that was killed holds the new file already, and no history says so. The pages on
        screen were made without it: they are out of date, and the next rebuild makes new ones."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        self.rebuild()
        self.write("local.cfg", "x\n")
        manuscript_copy_service.copy_manuscript(self.ms, self.doc.build, self.state)
        self.assertIs(self.outdated(), True)
        self.assertIsInstance(self.rebuild(), BuildOk)
        self.assertIs(self.outdated(), False)

    def test_a_file_that_came_is_built_in_by_the_build_that_started_over(self):
        """latexmk stands still in a new file, which is corrected meanwhile, and makes way: the build that starts over
        reads the corrected one instead of finding that nothing changed."""
        self.write("main.tex", "\\InputIfFileExists{extra.tex}{}{}\n")
        self.rebuild()
        self.write("extra.tex", "endless\n", ago=HOUR)
        during = "grep -q endless extra.tex && echo right > '%s' && exec sleep 30" % (self.ms / "extra.tex")
        with (
            mock.patch.dict(os.environ, {"LIMN_TEST_DURING": during, "LIMN_TEST_READS": "extra.tex"}),
            mock.patch.object(latex_build, "STILL_S", 0.3),
        ):
            self.assertIsInstance(self.rebuild(), BuildOk)
        self.assertIs(self.outdated(), False)

    def test_a_file_that_came_is_said_while_a_build_runs(self):
        """A round of the watch during a build, with no earlier answer to keep, tells what is so: the answer outlives
        the build when that one fails."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        self.rebuild()
        self.write("local.cfg", "x\n")
        self.doc.freshness.forget()
        with self.doc.lock:
            freshness_queries.watch_outdated(self.doc, page_validity.outdated)
        mtime = source_mtime_store.shown_src_mtime(self.doc, self.state)
        self.assertTrue(
            freshness_queries.shown_outdated(
                self.doc, document_store.cur_pages(self.doc), mtime, page_validity.outdated
            )
        )

    def test_a_link_to_an_old_file_is_a_new_file(self):
        """After a failed build too: when the file behind the link was written says nothing of when the link came."""
        far = self.top / "far.cfg"
        far.write_text("x\n")
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        self.write("a.tex", "AAA\n")
        self.rebuild()
        self.write("a.tex", "BBB\n")
        self.write("fail", "")
        self.assertIsInstance(self.rebuild(), BuildFailed)
        self.write("a.tex", "AAA\n")
        self.assertIs(self.outdated(), False)
        (self.ms / "local.cfg").symlink_to(far)
        self.assertIs(self.outdated(), True)

    def test_a_link_that_leads_nowhere_from_the_build_copy_is_no_new_file(self):
        """A relative link out of the manuscript is broken in the build copy, so no build reads it. It was there all the
        same: the PDF is current, and a rebuild finds nothing changed."""
        for name in ("local.cfg", "table.csv"):
            (self.top / name).write_text("x\n")
            (self.ms / name).symlink_to(Path("..") / name)
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\\ourtable{table.csv}\n")
        self.rebuild()
        self.assertIs(self.outdated(), False)
        self.assertIsInstance(self.rebuild(), BuildUnchanged)

    def test_a_file_the_run_made_does_not_hide_the_manuscripts_own(self):
        """A run asks for a file, finds none and writes one of that name. When the manuscript gets its own, the next
        build prints that."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        with mock.patch.dict(os.environ, {"LIMN_TEST_DURING": "echo made > local.cfg", "LIMN_TEST_READS": ""}):
            self.rebuild()
        self.assertIs(self.outdated(), False)
        self.write("local.cfg", "own\n")
        self.assertIs(self.outdated(), True)

    def test_pages_of_an_older_limn_count_what_changed_since_they_were_made(self):
        """A recipe that does not say which files were there: only what came after the pages counts, and the first
        rebuild makes new pages, whose recipe says it."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\\write18{python plot.py}\n")
        self.write("plot.py", "1\n")
        self.rebuild()
        recipe = document_store.cur_pages(self.doc) / "recipe.json"
        stored = json.loads(recipe.read_text())
        self.assertEqual(list(stored.pop("unread")), ["plot.py"])
        recipe.write_text(json.dumps(stored))
        self.assertIs(self.outdated(), False)
        came = self.write("local.cfg", "x\n")
        # The clock that stamps files moves some milliseconds at a time, and a file of the same moment did not come after.
        while came.stat().st_ctime_ns <= recipe.stat().st_ctime_ns:
            came = self.write("local.cfg", "x\n")
        self.assertIs(self.outdated(), True)
        came.unlink()
        self.assertIsInstance(self.rebuild(), BuildOk)
        self.assertIsInstance(self.rebuild(), BuildUnchanged)

    def test_a_program_the_text_names_counts_when_it_is_edited(self):
        """No recorder file shows what \\write18 starts, so an edit of the script it names counts."""
        self.write("main.tex", "\\immediate\\write18{python plot.py}\n")
        self.write("plot.py", "1\n")
        self.rebuild()
        self.assertIs(self.outdated(), False)
        self.write("plot.py", "2\n", ago=0)
        self.assertIs(self.outdated(), True)
        self.assertIsInstance(self.rebuild(), BuildOk)

    def test_a_build_that_kept_no_record_is_judged_by_times(self):
        """Without a recorder file or a recipe there is nothing to compare."""
        self.rebuild()
        pages = document_store.cur_pages(self.doc)
        (pages / "main.fls").unlink()
        self.assertIsNone(page_validity.outdated(self.doc, pages))

    def test_an_unchanged_file_is_read_once(self):
        """The digest of a file is kept while its stamp stands, so asking again opens the build's own record alone. A
        file changed a moment ago is read again: a second save could leave the same stamp."""
        self.write("a.tex", "AAA\n")
        self.rebuild()
        with mock.patch.object(page_validity, "SETTLED_S", -1.0):
            self.outdated()
        with read_everywhere("file_digest", mock.Mock(side_effect=AssertionError("read again"))):
            self.assertIs(self.outdated(), False)
        self.doc.freshness = type(self.doc.freshness)()
        with mock.patch.object(page_validity, "SETTLED_S", 60.0):
            self.outdated()
        self.assertIsNone(self.doc.freshness.file(str(self.ms / "a.tex")))

    def test_every_file_of_a_long_document_is_read_once(self):
        """4,200 chapters stay remembered together. A build that reads fewer lets the others go."""
        names = ["c/%04d.tex" % i for i in range(4200)]
        for name in names:
            self.write(name, name)
        with mock.patch.dict(os.environ, {"LIMN_TEST_READS": " ".join(names)}):
            self.rebuild()
        with mock.patch.object(page_validity, "SETTLED_S", -1.0):
            self.assertIs(self.outdated(), False)
        with read_everywhere("file_digest", mock.Mock(side_effect=AssertionError("read again"))):
            self.assertIs(self.outdated(), False)
        self.write("main.tex", "shorter\n", ago=0)
        self.rebuild()
        self.assertIs(self.outdated(), False)
        self.assertIsNone(self.doc.freshness.file(str(self.ms / names[0])))

    def test_what_to_look_for_is_found_once_for_one_text(self):
        """The paths TeX would have tried follow from the texts alone, so a round of the watch that finds the texts as
        they were does not list them again."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        self.rebuild()
        with (
            mock.patch.object(page_validity, "SETTLED_S", -1.0),
            mock.patch.object(tex_names, "sought", side_effect=tex_names.sought) as listed,
        ):
            self.assertIs(self.outdated(), False)
            self.write("local.cfg", "x\n")
            self.assertIs(self.outdated(), True)
        self.assertEqual(listed.call_count, 1)

    def test_a_text_that_asks_for_too_much_is_judged_by_times_and_always_built(self):
        """When the files that may have come are too many to look for, nothing says that the PDF is current: times
        decide what is shown, and a rebuild runs latexmk. An edit of what was read counts as ever."""
        self.write("main.tex", "\\InputIfFileExists{local.cfg}{}{}\n")
        with mock.patch.object(tex_names, "SOUGHT_MAX", 1):
            self.rebuild()
            self.assertIsNone(self.outdated())
            self.assertIsInstance(self.rebuild(), BuildOk)
            self.write("main.tex", "edited\n")
            self.assertIs(self.outdated(), True)

    def test_a_long_recipe_is_read(self):
        """The record of a build that read many files is longer than a megabyte, and counts."""
        self.rebuild()
        recipe = document_store.cur_pages(self.doc) / "recipe.json"
        recipe.write_text(recipe.read_text() + " " * (2 << 20))
        self.assertIs(self.outdated(), False)

    def test_the_run_judges_its_documents_by_what_they_read(self):
        """The queries a run is composed with say stale_build of an old-dated chapter and not of a new note."""
        self.write("a.tex", "AAA\n")
        self.rebuild()
        settings = SimpleNamespace(state=self.state, dpi=36)
        builds = assemble_builds(lambda: settings, lambda: {}, lambda: [self.doc], lambda: "T")

        def said() -> bool:
            """stale_build of the document's summary, measured now."""
            self.doc.freshness.forget()
            return builds.documents.summary(self.doc, self.state, 36).brief["stale_build"]

        self.write("notes.tex", "b\n", ago=0)
        self.assertFalse(said())
        self.write("a.tex", "BBB\n", ago=9 * HOUR)
        self.assertTrue(said())

    def test_the_watch_keeps_the_answer_for_the_summaries(self):
        """A round of the manuscript watch judges a document somebody looks at; a summary then reads no manuscript
        file, and an old-dated edit is said after the next round."""
        self.write("a.tex", "AAA\n")
        self.rebuild()
        requests = BuildRequests(
            lambda: SimpleNamespace(state=self.state), lambda: {}, lambda: [self.doc], lambda: "T", lambda result: ""
        )

        def said() -> bool:
            """What a summary says now."""
            mtime = source_mtime_store.shown_src_mtime(self.doc, self.state)
            return freshness_queries.shown_outdated(
                self.doc, document_store.cur_pages(self.doc), mtime, page_validity.outdated
            )

        self.assertFalse(said())
        requests.watch_sources_round(threading.Event())
        self.write("a.tex", "BBB\n", ago=9 * HOUR)
        paths, answer = opened(said, self.ms)
        self.assertEqual((paths, answer), ([], False))
        requests.watch_sources_round(threading.Event())
        self.assertTrue(said())


LIMN_TYPST = """#!%s
import hashlib, json, os, pathlib, sys
main, out = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
if "broken" in main.read_text():
    sys.exit("main.typ:1: broken")
pdf = b"%%PDF-1.4 " + main.read_bytes()
(out / "document.pdf").write_bytes(pdf)
told = dict(version=1, pages=1, marks=[], inputs=["main.typ", "read.json"], pdf_sha256=hashlib.sha256(pdf).hexdigest())
(out / "typst.json").write_text(json.dumps(told))
"""


class WatchedKinds(Built):
    """Typst, HWP and Word documents, which the manuscript watch builds by itself."""

    def setUp(self):
        """A Typst document that reads one of two data files, with a limn-typst stand-in, built once."""
        super().setUp()
        tools = self.top / "bin"
        tools.mkdir()
        helper = LIMN_TYPST % sys.executable
        for name, text in (("limn-typst", helper), ("pdftoppm", PDFTOPPM), ("pdfinfo", PDFINFO)):
            (tools / name).write_text(text, encoding="utf-8")
            (tools / name).chmod(0o755)
        patched = mock.patch.dict(os.environ, {"PATH": str(tools) + os.pathsep + os.environ["PATH"]})
        patched.start()
        self.addCleanup(patched.stop)
        self.write("main.typ", "= One\n")
        self.write("read.json", "1\n")
        self.write("package.json", "2\n")
        folder = self.state / "ty"
        folder.mkdir()
        main = self.ms / "main.typ"
        self.typst = Doc("ty", "Typst", "typst", self.ms, main, paths=RunPaths(self.ms, main, folder))
        settings = SimpleNamespace(state=self.state, dpi=36, timeout=60, git_pull=False)
        self.requests = BuildRequests(
            lambda: settings, lambda: {}, lambda: [self.typst], lambda: "T", build_failure_log
        )
        self.assertIsInstance(self.requests.build_all(self.typst), BuildOk)

    def round_builds(self) -> int:
        """How many builds one round of the watch starts; each is run at once."""
        with mock.patch.object(self.requests, "build_async", side_effect=self.requests.build_all) as started:
            self.requests.watch_sources_round(threading.Event())
        return started.call_count

    def test_only_a_file_its_pages_were_made_from_is_built(self):
        """A package.json, a new table and a chapter saved without an edit lie in the folder and start no build; the
        data the document reads does, whatever time it bears, and once."""
        self.assertEqual(self.round_builds(), 0)
        self.write("package.json", "3\n", ago=0)
        self.write("new.csv", "x\n", ago=0)
        self.write("main.typ", "= One\n", ago=0)
        self.assertEqual(self.round_builds(), 0)
        self.assertIs(self.outdated(self.typst), False)
        self.write("read.json", "4\n", ago=9 * HOUR)
        self.assertIs(self.outdated(self.typst), True)
        self.assertEqual((self.round_builds(), self.round_builds()), (1, 0))
        self.assertIs(self.outdated(self.typst), False)

    def test_a_round_walks_the_folder_only_when_something_may_have_to_be_built(self):
        """For as long as the server runs a round comes every second: while the files of the pages are as they were it
        lists no folder, however many files there are. An edit, and a failed build, have it look at all of them: whose
        folder stayed as it was is asked for the times of its files, and not listed again."""

        def listed() -> int:
            """The folders one round lists; no build is started."""
            with mock.patch.object(self.requests, "build_async"):
                return fs_calls(lambda: self.requests.watch_sources_round(threading.Event()))[0]["scandir"]

        self.assertEqual(listed(), 0)
        self.write("data/new.json", "x\n", ago=0)
        self.assertEqual(listed(), 0)
        self.write("main.typ", "broken\n", ago=0)
        self.assertGreater(listed(), 0)
        self.assertEqual(self.round_builds(), 1)
        self.assertTrue(document_store.last_build_failed(self.typst))
        at_rest = mock.patch.object(source_list_queries, "FOLDER_SETTLED_NS", 0)  # as if nothing came or went lately
        at_rest.start()
        self.addCleanup(at_rest.stop)
        self.assertGreater(listed(), 0)
        self.assertEqual(listed(), 0)
        self.write("data/new.json", "xy\n", ago=0)  # no name in the folder comes or goes
        self.assertEqual((listed(), self.round_builds(), self.round_builds()), (0, 1, 0))
        self.write("data/newer.json", "x\n", ago=0)
        self.assertEqual((self.round_builds(), self.round_builds()), (1, 0))

    def test_a_file_that_became_a_link_is_gone(self):
        """A build takes no file through a link, so the same bytes behind one are not the file it read."""
        (self.ms / "read.json").rename(self.top / "away.json")
        (self.ms / "read.json").symlink_to(self.top / "away.json")
        self.assertIs(self.outdated(self.typst), True)

    def test_after_a_failed_build_any_change_is_built(self):
        """What a failed build would have read is not known, and its message stands until one succeeds: the text put
        back as it was is built too."""
        self.write("main.typ", "broken\n", ago=0)
        self.assertEqual(self.round_builds(), 1)
        self.assertTrue(document_store.last_build_failed(self.typst))
        self.write("main.typ", "= One\n", ago=0)
        self.assertEqual(self.round_builds(), 1)
        self.assertFalse(document_store.last_build_failed(self.typst))

    def test_pages_of_another_process_are_judged_by_times(self):
        """What the pages were made from is remembered by the process that made them, and for those pages alone."""
        self.assertIsNone(page_validity.outdated(self.typst, self.typst.dir / "pages-20200101000000"))

    def test_a_word_document_counts_its_file_and_its_fonts(self):
        """A Word document is made from its file and the fonts beside it: an edit, a changed font and a font that came
        or went count, and nothing else does."""
        main = self.write("a.docx", "AAA")
        font = self.write("fonts/f.ttf", "font")
        folder = self.state / "wo"
        folder.mkdir()
        doc = Doc("wo", "Word", "word", self.ms, main, paths=RunPaths(self.ms, main, folder))
        pages = folder / "pages-20260101000000"
        files = {name: file_identity_queries.file_digest(self.ms / name) or b"" for name in ("a.docx", "fonts/f.ttf")}
        doc.freshness.keep_made_from(pages.name, files)
        self.write("notes.txt", "x", ago=0)
        self.write("a.docx", "AAA", ago=0)
        self.assertIs(page_validity.outdated(doc, pages), False)
        came = self.write("fonts/g.ttf", "other", ago=9 * HOUR)
        self.assertIs(page_validity.outdated(doc, pages), True)
        came.unlink()
        self.assertIs(page_validity.outdated(doc, pages), False)
        font.write_text("FONT")
        self.assertIs(page_validity.outdated(doc, pages), True)


MAIN = r"""\documentclass{house}
\usepackage{graphicx,verbatim,local}
\graphicspath{{fig/new/}{fig/}}
\InputIfFileExists{extra.tex}{}{}
\begin{document}
\include{ch/one}
\input{table.csv} \verbatiminput{run.dat} \input{linked.tex} \includegraphics{pic} \cite{k}
\bibliographystyle{own} \bibliography{refs}
\end{document}
"""


STYLE = r"""ENTRY{title}{}{}
FUNCTION{begin}{"\begin{thebibliography}{9}" write$ newline$}
FUNCTION{misc}{"\bibitem{" cite$ * "}" * write$ newline$ title write$ newline$}
FUNCTION{end}{"\end{thebibliography}" write$ newline$}
READ
EXECUTE{begin}
ITERATE{call.type$}
EXECUTE{end}
"""


class RealTex(Built):
    """What the real latexmk's record tells of each way a manuscript reads a file."""

    def setUp(self):
        """A manuscript with a class, a package, a chapter, data, a link out of the folder, a picture and a
        bibliography, built once."""
        super().setUp()
        self.write("main.tex", MAIN)
        self.write("house.cls", "\\ProvidesClass{house}\n\\LoadClass{article}\n")
        self.write("local.sty", "\\ProvidesPackage{local}\n")
        self.write("ch/one.tex", "Chapter AAA.\n")
        self.write("table.csv", "Table AAA\n")
        self.write("run.dat", "Data AAA\n")
        self.write("refs.bib", "@misc{k, title={Entry AAA}}\n")
        self.write("own.bst", STYLE)
        self.write("notes.tex", "No part of it.\n")
        self.far = self.top / "far.tex"
        self.far.write_text("Far AAA\n")
        (self.ms / "linked.tex").symlink_to(self.far)
        self.picture("fig/pic.pdf", 40)
        self.picture("fig/other.pdf", 60)

    def picture(self, name: str, side: int) -> None:
        """A one-page PDF picture of the given side."""
        objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
                "<</Type/Page/Parent 2 0 R/MediaBox[0 0 %d %d]>>" % (side, side)]  # fmt: skip
        out, at = "%PDF-1.4\n", []
        for number, body in enumerate(objs, 1):
            at.append(len(out))
            out += "%d 0 obj%s endobj\n" % (number, body)
        table = "".join("%010d 00000 n \n" % a for a in at)
        self.write(name, "%sxref\n0 4\n0000000000 65535 f \n%strailer<</Size 4/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (out, table, len(out)))  # fmt: skip

    def swap(self, name: str) -> Callable[[], object]:
        """AAA becomes BBB in a file, which keeps its size and its time."""

        def change() -> None:
            """Make the edit."""
            path = self.ms / name
            st = path.stat()
            path.write_text(path.read_text().replace("AAA", "BBB"))
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))

        return change

    @needs_tex("latexmk", "bibtex", "pdftoppm", "pdfinfo")
    def test_every_change_of_what_was_read_is_said_and_no_other(self):
        """One build, then each change on its own, taken back after it. What the PDF is made from counts whatever time
        it bears and however it was read; what it is not made from does not count however new it is."""
        self.assertIsInstance(self.rebuild(), BuildOk)
        self.assertIs(self.outdated(), False)
        ms = self.ms
        changes: list[tuple[str, bool, Callable[[], object]]] = [
            ("a chapter keeps its size and time", True, self.swap("ch/one.tex")),
            ("data read by \\input", True, self.swap("table.csv")),
            ("data read by \\verbatiminput", True, self.swap("run.dat")),
            ("the bibliography", True, self.swap("refs.bib")),
            ("the bibliography style", True, lambda: self.write("own.bst", "READ\n")),
            ("a file a link leads to", True, lambda: self.far.write_text("Far BBB\n")),
            ("the class", True, lambda: self.write("house.cls", "\\LoadClass{report}\n")),
            ("a picture replaced by an older one", True, lambda: os.replace(ms / "fig/other.pdf", ms / "fig/pic.pdf")),
            ("a chapter deleted", True, lambda: (ms / "ch/one.tex").unlink()),
            ("a chapter renamed", True, lambda: (ms / "ch/one.tex").rename(ms / "ch/uno.tex")),
            ("an optional file appears", True, lambda: self.write("extra.tex", "x\n")),
            ("a picture in a folder searched first", True, lambda: self.picture("fig/new/pic.pdf", 50)),
            ("a local copy of a package", True, lambda: self.write("verbatim.sty", "x\n")),
            ("a latexmkrc", True, lambda: self.write("latexmkrc", "$max_repeat = 7;\n")),
            ("a chapter saved as it was", False, lambda: self.write("ch/one.tex", "Chapter AAA.\n", ago=0)),
            ("a note", False, lambda: self.write("notes.tex", "Another.\n", ago=0)),
            ("a picture nobody prints", False, lambda: self.picture("fig/other.pdf", 70)),
            ("a new chapter nobody reads", False, lambda: self.write("ch/two.tex", "x\n", ago=0)),
            ("a picture searched for later", False, lambda: self.picture("fig/pic.png", 50)),
        ]
        keep = self.top / "keep"
        shutil.copytree(ms, keep, symlinks=True)
        for what, counts, change in changes:
            with self.subTest(what):
                change()
                self.assertIs(self.outdated(), counts)
            shutil.rmtree(ms)
            shutil.copytree(keep, ms, symlinks=True)
            self.far.write_text("Far AAA\n")
            os.utime(self.far, ns=(0, 0))


if __name__ == "__main__":
    unittest.main()
