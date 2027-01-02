"""Warm LaTeX and the no-change skip (docs/handbook/build-sync.md §따뜻한 LaTeX와 변경 없는 재빌드).

The build copy keeps latexmk's byproducts of the main file between builds, so latexmk runs only what changed; a rebuild
whose copy has the fingerprint and recipe of the build on screen ends as BuildUnchanged without latexmk or a render.
The fast cases drive compile_tex and run_tracked with stand-ins on PATH; the `tex` cases run the real latexmk.

Run: uv run pytest -q src/limn/builds/tests/test_warm.py
"""

import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from unittest import mock

import pytest

from limn.builds import (
    build_history_parse,
    build_history_store,
    cold_recipe,
    document_store,
    engine_ask_parse,
    file_identity_queries,
    freshness_queries,
    good_byproducts_service,
    latex_build,
    latexmk_service,
    manuscript_copy_service,
    page_folder_store,
    page_publication_service,
    run as build_run,
    warm,
)
from limn.builds.answer import build_failure_log, finished_build_body, rebuild_answer
from limn.builds.pdf_page_parse import page_digests
from limn.builds.values import BuildFailed, BuildOk, BuildOkWithErrors, BuildUnchanged
from limn.documents.outline import toc_labels
from limn.platform.process import run_logged
from limn.runtime.documents import NO_APART, ApartPaths, DrawnMemo, FreshnessMemo, GoodMemo, InputSetCache, MemoClock

from helpers import Base, needs_tex, req, split_resp
from helpers_cpu import within_cpu


def NO_FILES(_name: str) -> bool:
    """No file of any name is in the folder latexmk runs in (vouched's is_file)."""
    return False


def read_back(made: object) -> warm.Recipe | None:
    """What the next build reads of a recipe that was stored as JSON."""
    return warm.parsed_recipe(json.dumps(made).encode())


@dataclass
class WarmDoc:
    """A LaTeX document as the build sees it (the BuildDoc protocol), every path given: the main .tex sits in a
    sub-folder of the build root, as a --doc document's does, so the copy keeps its byproducts one level down."""

    src: Path
    main: Path
    dir: Path
    lock: threading.Lock = field(default_factory=threading.Lock)
    bstate: dict = field(default_factory=lambda: {"state": "idle", "seq": 0})
    bstate_lock: threading.Lock = field(default_factory=threading.Lock)
    builds_lock: threading.Lock = field(default_factory=threading.Lock)
    holds_lock: threading.Lock = field(default_factory=threading.Lock)
    mcache: list = field(default_factory=lambda: [None, 0.0, 0.0])
    mcache_lock: threading.Lock = field(default_factory=threading.Lock)
    mcache_epoch: int = 0
    mcache_clock: MemoClock = field(default_factory=MemoClock)
    mcache_asked: float = float("-inf")
    mcache_watched: float = float("-inf")
    mcache_measuring: threading.Lock = field(default_factory=threading.Lock)
    builds_from_source: bool = True
    has_line_map: bool = False
    uses_typst: bool = False
    numbers_paragraphs: bool = False
    watches_files: bool = False
    apart: ApartPaths = NO_APART
    input_sets: InputSetCache = field(default_factory=InputSetCache)
    freshness: FreshnessMemo = field(default_factory=FreshnessMemo)
    drawn: DrawnMemo = field(default_factory=DrawnMemo)
    good: GoodMemo = field(default_factory=GoodMemo)
    withheld_pages: tuple[str, Path] | None = None

    @property
    def build(self) -> Path:
        """This document's build copy, inside its own state folder."""
        return self.dir / "build"

    @property
    def main_rel(self) -> Path:
        """The main .tex relative to the build root."""
        return self.main.relative_to(self.src)

    @property
    def out(self) -> Path:
        """latexmk runs next to the main .tex inside the copy."""
        return self.build / self.main_rel.parent

    @property
    def pdf_name(self) -> str:
        """The PDF copy's name in a page directory."""
        return self.main.stem + ".pdf"


# latexmk stand-in: appends "warm" or "cold" to $LIMN_TEST_CALLS (was main.aux there when it started?), then writes
# the PDF (the .tex), SyncTeX, log, aux, fdb_latexmk and a recorder file listing the main file and $LIMN_TEST_INPUTS
# (none when LIMN_TEST_RECORDER=off), and $LIMN_TEST_FDB as its .fdb_latexmk and $LIMN_TEST_BLG as a .blg when set;
# LIMN_TEST_LATEXMK=nopdf writes the aux alone and fails, =errors logs a TeX error and goes on,
# =old logs one while there is an .aux of a run before and leaves no PDF, $LIMN_TEST_ERROR by its text. What a latexmkrc may do: with $LIMN_TEST_FOLDER the folder it ran in
# is a link to that one afterwards, and with $LIMN_TEST_LINKED that output is a link into $LIMN_TEST_FOLDER_OF_LINKED.
# With $LIMN_TEST_IDLE a warm run without -g compiles nothing and prints that.
FAKE_LATEXMK = """#!/bin/sh
for a; do [ "$a" = -g ] && forced=1; main=$a; done
stem=${main%.tex}
if [ -f "$stem.aux" ]; then echo warm >> "$LIMN_TEST_CALLS"; else echo cold >> "$LIMN_TEST_CALLS"; fi
if [ "$LIMN_TEST_LATEXMK" = old ] && [ -f "$stem.aux" ]; then echo "$LIMN_TEST_ERROR" > "$stem.log"; exit 12; fi
[ "$LIMN_TEST_LATEXMK" = nopdf ] && { echo broken > "$stem.aux"; exit 12; }
if [ -n "$LIMN_TEST_IDLE" ] && [ -z "$forced" ] && [ -f "$stem.aux" ]; then echo "$LIMN_TEST_IDLE"; exit 0; fi
cp "$main" "$stem.pdf"
printf 'synctex' > "$stem.synctex.gz"
: > "$stem.log"
[ "$LIMN_TEST_LATEXMK" = errors ] && printf '! Undefined control sequence.\nl.1 \\x\n' > "$stem.log"
echo 'relax' > "$stem.aux"
case "$LIMN_TEST_RECORDER" in
  off) rm -f "$stem.fls" ;;
  *) { printf 'PWD %s\\nINPUT %s\\n' "$PWD" "$main"; printf '%b' "$LIMN_TEST_INPUTS"; } > "$stem.fls" ;;
esac
if [ -n "$LIMN_TEST_FDB" ]; then printf '%b' "$LIMN_TEST_FDB"; else echo fdb; fi > "$stem.fdb_latexmk"
[ -n "$LIMN_TEST_BLG" ] && printf '%b' "$LIMN_TEST_BLG" > "$stem.blg"
if [ -n "$LIMN_TEST_FOLDER" ]; then mv "$PWD" "$PWD.made"; ln -s "$LIMN_TEST_FOLDER" "$PWD"; fi
if [ -n "$LIMN_TEST_LINKED" ]; then ln -sf "$LIMN_TEST_FOLDER_OF_LINKED/$LIMN_TEST_LINKED" "$LIMN_TEST_LINKED"; fi
exit 0
"""


class LatexmkSeeing:
    """run_logged itself, which first notes in `seen` what the file aux holds."""

    def __init__(self, aux: Path) -> None:
        """Nothing is seen yet."""
        self.aux = aux
        self.seen: list[str] = []

    def __call__(self, *args, **options):
        """Note aux, then run what was asked for."""
        self.seen.append(self.aux.read_text())
        return run_logged(*args, **options)


FAKE_PDFTOPPM = """#!/bin/sh
printf 'P6\\n2 1\\n255\\n\\377\\377\\377\\0\\0\\0'
"""
FAKE_PDFINFO = """#!/bin/sh
echo "Pages:          1"
"""
BYPRODUCTS = ("main.aux", "main.fdb_latexmk", "main.fls", "main.log", "main.pdf", "main.synctex.gz")


def stand_ins(case: unittest.TestCase, root: Path) -> Path:
    """Put the latexmk, pdftoppm and pdfinfo stand-ins first on PATH for the rest of case; returns the calls file."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name, text in (("latexmk", FAKE_LATEXMK), ("pdftoppm", FAKE_PDFTOPPM), ("pdfinfo", FAKE_PDFINFO)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    calls = root / "calls.txt"
    env = mock.patch.dict(
        os.environ,
        {
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "LIMN_TEST_CALLS": str(calls),
            "LIMN_TEST_LATEXMK": "ok",
            "LIMN_TEST_RECORDER": "on",
            "LIMN_TEST_INPUTS": "",
            "LIMN_TEST_FDB": "",
            "LIMN_TEST_BLG": "",
            "LIMN_TEST_FOLDER": "",
            "LIMN_TEST_LINKED": "",
            "LIMN_TEST_IDLE": "",
            "LIMN_TEST_ERROR": "",
        },
    )
    env.start()
    case.addCleanup(env.stop)
    return calls


class KeptPaths(unittest.TestCase):
    """warm.kept_paths: what the copy leaves alone in the build copy."""

    def test_the_main_files_byproducts_and_pdf_are_kept_where_latexmk_runs(self):
        """For main.tex in 1st/ the kept paths are 1st/main.<byproduct> and 1st/main.pdf, anchored there."""
        kept = warm.kept_paths(PurePosixPath("1st"), "main", ["main.tex", "references.bib", "main.pdf"])
        self.assertIn("1st/main.aux", kept)
        self.assertIn("1st/main.fdb_latexmk", kept)
        self.assertIn("1st/main.fls", kept)
        self.assertIn("1st/main.bbl", kept)
        self.assertIn("1st/main.pdf", kept)
        self.assertTrue(all(p.startswith("1st/main.") for p in kept), kept)
        self.assertEqual(warm.kept_paths(PurePosixPath("."), "main", [])[0].count("/"), 0)

    def test_a_source_that_ships_a_byproduct_builds_cold(self):
        """A manuscript that ships main.bbl (or any byproduct name but the PDF) keeps nothing - every build is cold,
        as before - so its own file is copied and used, never a cached one."""
        for shipped in ("main.bbl", "main.aux", "main.fdb_latexmk", "main.log"):
            with self.subTest(shipped=shipped):
                self.assertEqual(warm.kept_paths(PurePosixPath("."), "main", ["main.tex", shipped]), ())
        self.assertNotEqual(warm.kept_paths(PurePosixPath("."), "main", ["main.tex", "other.bbl", "main.pdf"]), ())

    def test_the_last_up_to_date_line_names_the_target(self):
        """up_to_date_target is the target of the last 'Latexmk: All targets (X) are up-to-date' line; a line that is not
        latexmk's own, or none, is None."""
        self.assertEqual(warm.up_to_date_target("Latexmk: All targets (main.pdf) are up-to-date\n"), "main.pdf")
        two = "Latexmk: All targets (a.pdf) are up-to-date\nLatexmk: All targets (build/main.pdf) are up-to-date\n"
        self.assertEqual(warm.up_to_date_target(two), "build/main.pdf")
        self.assertIsNone(warm.up_to_date_target("% All targets (main.pdf) are up-to-date in a comment\n"))
        self.assertIsNone(warm.up_to_date_target("Latexmk: Run number 1 of rule 'pdflatex'\n"))

    def test_latexmk_vouches_only_for_an_untouched_pdf_of_its_own_target_in_a_warm_copy(self):
        """vouched needs every condition: a warm copy, exit 0, no timeout, a PDF that was there and that this run did
        not write, and the last target exactly <stem>.pdf. Dropping any one of them refuses."""
        line, sig = "Latexmk: All targets (main.pdf) are up-to-date\n", (1, 2, 3)
        self.assertTrue(warm.vouched(line, "main", True, 0, False, sig, sig, NO_FILES))
        for name, args in (
            ("cold copy", (line, "main", False, 0, False, sig, sig)),
            ("exit 12", (line, "main", True, 12, False, sig, sig)),
            ("timed out", (line, "main", True, 0, True, sig, sig)),
            ("no PDF before", (line, "main", True, 0, False, None, sig)),
            ("PDF written", (line, "main", True, 0, False, sig, (4, 2, 3))),
            ("out_dir", ("Latexmk: All targets (build/main.pdf) are up-to-date\n", "main", True, 0, False, sig, sig)),
            ("jobname", ("Latexmk: All targets (other.pdf) are up-to-date\n", "main", True, 0, False, sig, sig)),
            ("no line", ("", "main", True, 0, False, sig, sig)),
            ("no PDF target", ("Latexmk: All targets (main.xdv) are up-to-date\n", "main", True, 0, False, sig, sig)),
        ):
            with self.subTest(name):
                self.assertFalse(warm.vouched(*args, NO_FILES))
        xe = "Latexmk: All targets (main.xdv main.pdf) are up-to-date\n"
        self.assertTrue(warm.vouched(xe, "main", True, 0, False, sig, sig, {"main.xdv"}.__contains__))

    def test_the_targets_are_the_pdf_and_the_steps_to_it(self):
        """main_targets takes exactly the target list of one way to <stem>.pdf - alone, or after the .xdv (XeLaTeX), the
        .dvi, or the .dvi and .ps (DVI modes) latexmk makes on the way - when those files are there, a stem with a space
        too; any other list refuses: another folder or stem, another order, a name twice, a step file that is not there,
        and a line that also reads as the one file a -jobname named."""
        steps = {"main.xdv", "main.dvi", "main.ps", "my paper.xdv"}.__contains__
        for found in ("main.pdf", "main.xdv main.pdf", "main.dvi main.ps main.pdf", "main.dvi main.pdf"):
            with self.subTest(found):
                self.assertTrue(warm.main_targets(found, "main", steps))
        self.assertTrue(warm.main_targets("my paper.xdv my paper.pdf", "my paper", steps))
        for found in (
            "",
            "main.xdv",
            "build/main.pdf",
            "main.pdf other.pdf",
            "main.pdfx",
            "main.pdf main.xdv",
            "main.ps main.dvi main.pdf",
            "main.xdv main.xdv main.xdv main.pdf",
            "main.pdf main.pdf",
        ):
            with self.subTest(found):
                self.assertFalse(warm.main_targets(found, "main", steps))
        self.assertTrue(warm.main_targets("main.pdf", "main", NO_FILES))
        self.assertTrue(warm.main_targets("main.pdf, main.synctex.gz", "main", NO_FILES), "latexmk 4.90")
        self.assertFalse(warm.main_targets("build/main.pdf, build/main.synctex.gz", "main", NO_FILES))
        self.assertFalse(warm.main_targets("main.xdv main.pdf", "main", NO_FILES), "no main.xdv: not a step")
        jobname = {"main.xdv", "main.xdv main.pdf"}.__contains__
        self.assertFalse(warm.main_targets("main.xdv main.pdf", "main", jobname), "one file of that whole name")


FDB = """# Fdb version 4
["bibtex main"] 1790888405.96743 "main.aux" "main.bbl" "main" 1790888406.54166 0
  "./refs.bib" 1790888404.90003 57 3449d4b2a80210a3e0b0e19846068304 ""
  "/usr/local/texlive/2025/texmf-dist/bibtex/bst/base/plain.bst" 1292289607 20613 bd3fbfa9f64872b81ac57a0dd2ed855f ""
  "main.aux" 1790888406.30505 92 b70a13514d2aff8d7f882c43a4a14612 "pdflatex"
  (generated)
  "main.bbl"
  "main.blg"
  (rewritten before read)
["pdflatex"] 1790888406.07911 "main.tex" "main.pdf" "main" 1790888406.54181 0
  "/usr/local/texlive/2025/texmf-dist/tex/latex/base/article.cls" 1748806692 20144 b966087dda3b194755eb460d32e2ef75 ""
  "data.csv" 1790888404.90003 4 3ecfad755fa825f7a17c5526ec44e651 ""
  "main.bbl" 1790888406.07504 104 16d5715921c0dd775ad1f63b83c5f64c "bibtex main"
  "main.tex" 1790888404.90003 127 dddfe0fd01b2e6b83e66a8c5a0bbd1a0 ""
  (generated)
  "main.aux"
  "main.pdf"
"""


class ReadsDigest(unittest.TestCase):
    """warm.fls_reads, warm.fdb_sources and warm.reads_digest: what a build read beyond its fingerprint."""

    def test_the_files_read_and_not_written_split_by_the_copy_whatever_their_suffix(self):
        """INPUT lines inside the copy count by name relative to it, any suffix; a file also written (OUTPUT, the .aux)
        and a name with a NUL do not; files outside the copy (TeX Live, a sibling folder) are the outside set."""
        text = (
            "PWD /state/build/1st\n"
            "INPUT ./data.csv\nINPUT /state/build/1st/main.tex\nINPUT ../shared/defs.def\n"
            "INPUT main.aux\nOUTPUT main.aux\nOUTPUT main.pdf\n"
            "INPUT /usr/share/texlive/article.cls\nINPUT bad\x00.csv\nINPUT /state/other.csv\n"
        )
        got = warm.fls_reads(text, "/state/build/1st", ["/state/build"])
        self.assertEqual(got.inside, {"1st/data.csv", "1st/main.tex", "shared/defs.def"})
        self.assertEqual(got.outside, {"/usr/share/texlive/article.cls", "/state/other.csv"})

    def test_the_database_adds_what_bibtex_read(self):
        """.fdb_latexmk's primary sources of every rule count - refs.bib and plain.bst that only bibtex read - and its
        generated files (main.aux, main.bbl, the generated lists) do not."""
        got = warm.fdb_sources(FDB, "/state/build", ["/state/build"])
        self.assertEqual(got.inside, {"refs.bib", "data.csv", "main.tex"})
        self.assertEqual(
            got.outside,
            {
                "/usr/local/texlive/2025/texmf-dist/bibtex/bst/base/plain.bst",
                "/usr/local/texlive/2025/texmf-dist/tex/latex/base/article.cls",
            },
        )

    def test_a_changed_missing_or_moved_file_changes_the_digest(self):
        """The digest follows each name and token: a changed byte, a file gone, a file renamed, an outside file whose
        stat moved all differ."""
        base = warm.reads_digest([("a.csv", b"1" * 32)], [("/t/a.sty", b"1:2")])
        self.assertEqual(base, warm.reads_digest([("a.csv", b"1" * 32)], [("/t/a.sty", b"1:2")]))
        for other in (
            warm.reads_digest([("a.csv", b"2" * 32)], [("/t/a.sty", b"1:2")]),
            warm.reads_digest([("a.csv", None)], [("/t/a.sty", b"1:2")]),
            warm.reads_digest([("b.csv", b"1" * 32)], [("/t/a.sty", b"1:2")]),
            warm.reads_digest([("a.csv", b"1" * 32)], [("/t/a.sty", b"9:2")]),
        ):
            self.assertNotEqual(base, other)

    def test_the_cold_digest_follows_rc_files_tools_and_styles(self):
        """cold_digest changes with an rc file's bytes or its appearance, a tool's real path or stat, and a side tool's
        style file; the same inputs give the same digest."""
        rc, tools, styles = [("/p/latexmkrc", None)], [("pdflatex=/tl/2025/pdflatex", b"1:2")], [("/c/s.ist", b"a")]
        base = warm.cold_digest(rc, tools, styles)
        self.assertEqual(base, warm.cold_digest(rc, tools, styles))
        for other in (
            warm.cold_digest([("/p/latexmkrc", b"x")], tools, styles),
            warm.cold_digest(rc, [("pdflatex=/tl/2026/pdflatex", b"1:2")], styles),
            warm.cold_digest(rc, [("pdflatex=/tl/2025/pdflatex", b"3:2")], styles),
            warm.cold_digest(rc, tools, [("/c/s.ist", b"b")]),
            warm.cold_digest(rc, tools, []),
        ):
            self.assertNotEqual(base, other)

    def test_the_tools_an_rc_names_and_the_styles_a_log_names(self):
        """tool_names reads the first word of a simple quoted assignment, a later rc winning; log_styles reads the style
        file makeindex's .ilg and bibtex's .blg name."""
        self.assertEqual(
            warm.tool_names(
                ["$pdflatex = 'lualatex %O %S';\n", "$pdflatex = \"xelatex %O %S\";\n$makeindex='mendex';\n"]
            ),
            {"pdflatex": "xelatex", "bibtex": "bibtex", "biber": "biber", "makeindex": "mendex"},
        )
        self.assertEqual(
            warm.tool_names(["$xelatex = 'xelatex-dev %O %S';\n"], warm.ENGINE_TOOL_VARS),
            {**{v: v for v in (*warm.TOOL_VARS, *warm.ENGINE_TOOL_VARS)}, "xelatex": "xelatex-dev"},
        )
        self.assertEqual(warm.tool_names([]), {v: v for v in warm.TOOL_VARS})
        ilg = "This is makeindex, version 2.17\nScanning style file ./out/style.ist...done (3 attributes redefined).\n"
        blg = "This is BibTeX, Version 0.99d\nThe top-level auxiliary file: main.aux\nThe style file: plain.bst\n"
        self.assertEqual(warm.log_styles(ilg, blg), ["./out/style.ist", "plain.bst"])
        one_dot = "Scanning style file ./style.ist.done (1 attributes redefined, 0 ignored).\n"  # a short style file
        self.assertEqual(warm.log_styles(one_dot, None), ["./style.ist"])
        self.assertEqual(warm.log_styles(None, None), [])

    def test_a_stored_recipe_matches_only_itself_and_an_unknown_one_goes_cold(self):
        """recipe_matches holds for the recipe as stored with the same dpi, main, switches, digest and cold digest;
        another value of any, another format or a damaged recipe refuses, and goes_cold for all of those."""
        reads = warm.Reads(frozenset({"a.csv"}), frozenset({"/t/a.sty"}))
        made = warm.recipe(150, PurePosixPath("1st/m.tex"), ("-pdf",), reads, "d", ["/c/s.ist"], "c")
        stored = read_back(made)
        assert stored is not None
        self.assertEqual((stored.reads, stored.styles), (reads, ("/c/s.ist",)))
        self.assertTrue(warm.recipe_matches(stored, 150, PurePosixPath("1st/m.tex"), ("-pdf",), "d", "c"))
        self.assertFalse(warm.goes_cold(stored, "c"))
        self.assertTrue(warm.goes_cold(stored, "other"))
        for args in (
            (100, PurePosixPath("1st/m.tex"), ("-pdf",), "d", "c"),
            (150, PurePosixPath("m.tex"), ("-pdf",), "d", "c"),
            (150, PurePosixPath("1st/m.tex"), ("-pdf", "-g"), "d", "c"),
            (150, PurePosixPath("1st/m.tex"), ("-pdf",), "e", "c"),
            (150, PurePosixPath("1st/m.tex"), ("-pdf",), "d", "x"),
        ):
            self.assertFalse(warm.recipe_matches(stored, *args))
        for damaged in (None, [], dict(made, format=2), dict(made, styles=None), dict(made, cold=3)):
            bad = read_back(damaged)
            self.assertIsNone(bad)
            self.assertTrue(warm.goes_cold(bad, "c"))
            self.assertFalse(warm.recipe_matches(bad, 150, PurePosixPath("1st/m.tex"), ("-pdf",), "d", "c"))
        for unread in (dict(made, inside="a.csv"), dict(made, outside=[1]), dict(made, digest=None)):
            no_reads = read_back(unread)
            assert no_reads is not None
            self.assertIsNone(no_reads.reads)  # never skipped ...
            self.assertFalse(warm.recipe_matches(no_reads, 150, PurePosixPath("1st/m.tex"), ("-pdf",), "d", "c"))
            self.assertFalse(warm.goes_cold(no_reads, "c"))  # ... but its cold digest still keeps the copy warm

    def test_hostile_logs_and_rc_files_are_read_in_linear_time(self):
        """A .blg line of 60,000 spaces, an .ilg line of 60,000 dots without 'done' and an rc of 60,000 blank or space
        lines each parse in well under a second (they are read line by line, with no regular expression)."""
        cases = (
            (warm.log_styles, (None, "The style file: " + " " * 60_000 + "x\n"), ["x"]),
            (warm.log_styles, ("Scanning style file " + "." * 60_000 + "\n", None), []),
            (warm.tool_names, (["\n" * 60_000],), {v: v for v in warm.TOOL_VARS}),
            (warm.tool_names, ([(" " * 50 + "\n") * 1_200],), {v: v for v in warm.TOOL_VARS}),
            (warm.up_to_date_target, ("Latexmk: All targets (" + "(" * 60_000 + "\n",), None),
        )
        for fn, args, want in cases:
            with self.subTest(fn=fn.__name__), within_cpu(0.3):
                self.assertEqual(fn(*args), want)

    def test_a_recipe_without_a_recorder_file_keeps_its_cold_digest(self):
        """A build that published no .fls records no reads (no skip) but its styles and cold digest."""
        made = json.loads(json.dumps(warm.recipe(150, PurePosixPath("m.tex"), ("-pdf",), None, None, ["/s.ist"], "c")))
        self.assertEqual((made["inside"], made["outside"], made["digest"]), ([], [], None))
        stored = read_back(made)
        assert stored is not None
        self.assertEqual((stored.reads, stored.styles), (None, ("/s.ist",)))
        self.assertFalse(warm.goes_cold(stored, "c"))
        self.assertTrue(warm.goes_cold(stored, "d"))


class RcFiles(unittest.TestCase):
    """latexmk_service.rc_paths: the latexmkrc files latexmk 4.87 reads, as it picks them."""

    def test_the_system_list_is_latexmks_own(self):
        """For LatexMk then latexmkrc: /etc, /opt/local/share/latexmk, /usr/local/share/latexmk, /usr/local/lib/latexmk
        (latexmk.pl's UNIX branch), in that order."""
        dirs = ("/etc", "/opt/local/share/latexmk", "/usr/local/share/latexmk", "/usr/local/lib/latexmk")
        want = tuple("%s/%s" % (d, n) for n in ("LatexMk", "latexmkrc") for d in dirs)
        self.assertEqual(latexmk_service.SYSTEM_RC_FILES, want)

    def test_only_the_first_existing_file_of_each_list_is_read(self):
        """The first system file that exists (or $LATEXMKRCSYS alone when set), the XDG user rc before ~/.latexmkrc, and
        .latexmkrc before latexmkrc in the run folder and in the build root."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_a, sys_b = root / "a" / "LatexMk", root / "b" / "latexmkrc"
            home, xdg = root / "home", root / "xdg"
            for f in (sys_b, home / ".latexmkrc", xdg / "latexmk" / "latexmkrc"):
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("", encoding="utf-8")
            D = WarmDoc(src=root / "ms", main=root / "ms" / "1st" / "main.tex", dir=root / "state")
            (D.out).mkdir(parents=True)
            (D.out / "latexmkrc").write_text("", encoding="utf-8")
            (D.out / ".latexmkrc").write_text("", encoding="utf-8")
            (D.build / "latexmkrc").write_text("", encoding="utf-8")
            env = {"XDG_CONFIG_HOME": str(xdg), "HOME": str(home)}
            with (
                mock.patch.object(latexmk_service, "SYSTEM_RC_FILES", (str(sys_a), str(sys_b))),
                mock.patch.dict(os.environ, env),
            ):
                os.environ.pop("LATEXMKRCSYS", None)
                chosen = dict(latexmk_service.rc_paths(D))
                self.assertEqual(chosen["system"], sys_b)
                self.assertEqual(chosen["user"], xdg / "latexmk" / "latexmkrc")
                self.assertEqual(chosen["project"], D.out / ".latexmkrc")
                self.assertEqual(chosen["root"], D.build / "latexmkrc")
                with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(root / "missing")}):
                    self.assertIsNone(dict(latexmk_service.rc_paths(D))["system"])  # set but missing: none at all

    @unittest.skipUnless(shutil.which("perl"), "needs perl")
    def test_limns_rc_stops_a_latexmk_without_its_routines(self):
        """Without latexmk's rc reading routines Limn's system rc reads no rc file and stops the build."""
        run = subprocess.run(
            ["perl", "-e", "do $ARGV[0]; print $@", str(latexmk_service.ENGINE_RC_FILE)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertIn("lacks the routines", run.stdout)

    def test_the_names_come_from_the_environment_as_latexmk_takes_them(self):
        """A relative $LATEXMKRCSYS names a file in the folder latexmk runs in; an empty $XDG_CONFIG_HOME leaves only
        ~/.latexmkrc, as does an unset one without a ~/.config folder; with no $HOME (nor $USERPROFILE) no user rc."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            for f in (home / ".latexmkrc", home / ".config" / "latexmk" / "latexmkrc"):
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("", encoding="utf-8")
            D = WarmDoc(src=root / "ms", main=root / "ms" / "main.tex", dir=root / "state")
            D.out.mkdir(parents=True)
            (D.out / "sys.rc").write_text("", encoding="utf-8")

            def chosen(env: dict[str, str]) -> dict[str, Path | None]:
                with mock.patch.dict(os.environ, env, clear=True):
                    return dict(latexmk_service.rc_paths(D))

            self.assertEqual(chosen({"LATEXMKRCSYS": "sys.rc"})["system"], D.out / "sys.rc")
            self.assertEqual(chosen({"HOME": str(home), "XDG_CONFIG_HOME": ""})["user"], home / ".latexmkrc")
            self.assertEqual(chosen({"HOME": str(home)})["user"], home / ".config" / "latexmk" / "latexmkrc")
            self.assertEqual(chosen({"USERPROFILE": str(home), "XDG_CONFIG_HOME": ""})["user"], home / ".latexmkrc")
            (home / ".config" / "latexmk" / "latexmkrc").unlink()
            (home / ".config" / "latexmk").rmdir()
            (home / ".config").rmdir()
            self.assertEqual(chosen({"HOME": str(home)})["user"], home / ".latexmkrc")
            self.assertIsNone(chosen({})["user"])
            xdg = root / "xdg"
            (xdg / "latexmk").mkdir(parents=True)
            (xdg / "latexmk" / "latexmkrc").write_text("", encoding="utf-8")
            self.assertIsNone(chosen({"XDG_CONFIG_HOME": str(xdg)})["user"])  # no home: no user rc, XDG or not
            (D.out / "0" / "latexmk").mkdir(parents=True)
            (D.out / "0" / "latexmk" / "latexmkrc").write_text("", encoding="utf-8")
            self.assertEqual(chosen({"HOME": str(home), "XDG_CONFIG_HOME": "0"})["user"], home / ".latexmkrc")


class EngineLine(unittest.TestCase):
    """engine_ask_parse.magic_pdf_mode and latexmk_service.latexmk_args: an editor's engine line in the main file
    chooses the engine when no latexmkrc does."""

    def test_the_engine_line_spellings_editors_write(self):
        """TeXShop, TeXworks, TeXstudio and LaTeX Workshop spellings, in any case and spacing, after a BOM; only the
        first engine line among the first MAGIC_LINES lines counts, by its whole name up to a comment, and an engine Limn
        does not build with is none."""
        cases = (
            ("% !TEX program = xelatex\n", 5),
            ("%!TeX TS-program=LuaLaTeX\n", 4),
            ("  % ! TEX program = pdflatex\n", 1),
            ("\ufeff% !TEX program = xelatex\n", 5),
            ("% !TEX root = paper.tex\n% !TEX program = lualatex\n", 4),
            ("% !TEX program = latexmk\n", None),
            ("% !TEX program = xelatex-dev\n% !TEX program = xelatex\n", None),
            ("% !TEX program = lualatex2\n", None),
            ("% !TEX program = XeLaTeX   % for fontspec\n", 5),
            ("% !TEX program = xelatex\n% !TEX program = lualatex\n", 5),
            ("% !TEX encoding = UTF-8\n", None),
            ("\\documentclass{article} % !TEX program = xelatex\n", None),
            ("\n" * engine_ask_parse.MAGIC_LINES + "% !TEX program = xelatex\n", None),
        )
        for text, mode in cases:
            with self.subTest(text=text):
                self.assertEqual(engine_ask_parse.magic_pdf_mode(text), mode)

    def test_the_switches_follow_the_engine_line(self):
        """No latexmkrc: -pdfxe or -pdflua for an XeLaTeX or LuaLaTeX line, -pdf otherwise. With a project rc, the -e
        code fills an unset mode from the line and puts every output back in the run folder under the main name."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            D = WarmDoc(src=root / "ms", main=root / "ms" / "main.tex", dir=root / "state")
            D.out.mkdir(parents=True)
            with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(root / "none")}):
                for line, switches in (
                    ("xelatex", ("-pdfxe", "-e", "$xdv_mode = 0;")),
                    ("lualatex", ("-pdflua",)),
                    ("pdflatex", ("-pdf",)),
                    (None, ("-pdf",)),
                ):
                    with self.subTest(line=line):
                        text = ("%% !TEX program = %s\n" % line if line else "") + "\\documentclass{article}\n"
                        (D.out / "main.tex").write_text(text, encoding="utf-8")
                        args = latexmk_service.latexmk_args(D, latexmk_service.magic_mode(D))
                        self.assertEqual(args, (*switches, *latexmk_service.LATEXMK_SWITCHES))
                (D.out / ".latexmkrc").write_text("", encoding="utf-8")
                (D.out / "main.tex").write_text("% !TEX program = xelatex\n", encoding="utf-8")
                args = latexmk_service.latexmk_args(D, latexmk_service.magic_mode(D))
                self.assertEqual(args[0], "-e")
                self.assertIn("$pdf_mode = 5;", args[1])
                self.assertIn(latexmk_service.OUTPUT_HERE, args[1])

    def test_an_engine_line_off_pdflatex_is_part_of_the_recipe(self):
        """The cold digest changes when an engine line moves the build to XeLaTeX or LuaLaTeX, and not for a pdflatex
        line, so a manuscript that names pdflatex keeps its warm copy."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            D = WarmDoc(src=root / "ms", main=root / "ms" / "main.tex", dir=root / "state")
            D.out.mkdir(parents=True)
            with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(root / "none")}):
                plain = cold_recipe.cold_digest(D, [], None)
                self.assertEqual(cold_recipe.cold_digest(D, [], 1), plain)
                xe = cold_recipe.cold_digest(D, [], 5)
                self.assertEqual(len({plain, xe, cold_recipe.cold_digest(D, [], 4)}), 3)

    def test_the_engine_line_of_a_large_main_file_is_read(self):
        """Only the head of the main file is read, so a main file of any size names its engine; a folder, a FIFO or a
        missing file names none."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            D = WarmDoc(src=root / "ms", main=root / "ms" / "main.tex", dir=root / "state")
            D.out.mkdir(parents=True)
            main = D.out / "main.tex"
            self.assertIsNone(latexmk_service.magic_mode(D))
            main.write_text("% !TEX program = xelatex\n" + "x" * (2 * 1024 * 1024) + "\n", encoding="utf-8")
            self.assertEqual(latexmk_service.magic_mode(D), 5)
            line = "% !TEX program = xelatex"
            pad = "%" + "x" * (latexmk_service.MAGIC_HEAD - len(line) - 2) + "\n"
            for tail, mode in (("-dev\n", None), ("\n", 5)):  # a name the limit cuts is none; one it ends is whole
                with self.subTest(tail=tail):
                    main.write_text(pad + line + tail, encoding="utf-8")
                    self.assertEqual(latexmk_service.magic_mode(D), mode)
            main.unlink()
            os.mkfifo(main)
            self.assertIsNone(latexmk_service.magic_mode(D))
            main.unlink()
            main.mkdir()
            self.assertIsNone(latexmk_service.magic_mode(D))

    def test_switches_other_than_plain_pdf_are_part_of_the_recipe(self):
        """The -e code of a project rc is part of the cold digest, so another Limn's code goes cold; so is every other
        switch latexmk runs with."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            D = WarmDoc(src=root / "ms", main=root / "ms" / "main.tex", dir=root / "state")
            D.out.mkdir(parents=True)
            with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(root / "none")}):
                plain = cold_recipe.cold_digest(D, [], None)
                with mock.patch.object(latexmk_service, "LATEXMK_SWITCHES", ("-synctex=1", "-file-line-error")):
                    self.assertNotEqual(cold_recipe.cold_digest(D, [], None), plain)
                (D.out / ".latexmkrc").write_text("", encoding="utf-8")
                now = cold_recipe.cold_digest(D, [], None)
                with mock.patch.object(latexmk_service, "OUTPUT_HERE", ""):
                    self.assertNotEqual(cold_recipe.cold_digest(D, [], None), now)


class Included(unittest.TestCase):
    """warm.included: the chapters a main file's .aux names."""

    def test_the_chapters_are_told_once_each_in_order_and_only_inside_the_folder(self):
        """One name per \\include line, as TeX names the file; a line that only holds the word, a path out of the folder,
        an absolute one and a dot-named one are no chapter; the number is bounded."""
        aux = (
            "\\relax \n\\@input{ch 1.aux}\n\\@input{part/ch2.aux}\n\\@input{ch 1.aux}\n"
            "\\@writefile{toc}{\\@input{not.aux}}\n\\@input{../up.aux}\n\\@input{/etc/x.aux}\n\\@input{.git/x.aux}\n"
        )
        self.assertEqual(warm.included(aux), ("ch 1", "part/ch2"))
        many = "".join("\\@input{c%d.aux}\n" % n for n in range(warm.INCLUDED_MAX + 5))
        self.assertEqual(len(warm.included(many)), warm.INCLUDED_MAX)

    def test_the_contents_take_each_chapters_lines_in_its_place(self):
        """A heading of the main file before, between and after the chapters stays there; a chapter without an .aux adds
        nothing; other lines of an .aux are left out; the whole ends with the last line that fits."""
        line = "\\@writefile{toc}{\\contentsline {section}{%s}{1}{}}"
        main = "\n".join(
            [line % "Preface", "\\@input{a.aux}", line % "Part", "\\@input{b.aux}", "\\@input{gone.aux}", "x"]
        )
        texts = {"a": "\\newlabel{q}{1}\n" + line % "A1" + "\n" + line % "A2", "b": line % "B"}
        got = warm.contents(main, texts.get)
        self.assertEqual(got.split("\n"), [line % name for name in ("Preface", "A1", "A2", "Part", "B")] + [""])
        with mock.patch.object(warm, "CONTENTS_MAX", 2 * len(line % "Preface") + 2):
            self.assertEqual(warm.contents(main, texts.get).count("\n"), 2)


class CopyKeeps(unittest.TestCase):
    """copy_manuscript with kept paths, with rsync and with the copytree fallback."""

    def setUp(self):
        """A source with main.tex and a committed main.pdf in 1st/, and a build copy holding the last build's
        byproducts, its own PDF and a stale chapter aux."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.src, self.dest, self.state = root / "ms", root / "state" / "build", root / "state"
        (self.src / "1st").mkdir(parents=True)
        (self.src / "1st" / "main.tex").write_text("A", encoding="utf-8")
        (self.src / "1st" / "main.pdf").write_bytes(b"COMMITTED")
        (self.dest / "1st").mkdir(parents=True)
        for name in ("main.aux", "main.fdb_latexmk", "main.fls"):
            (self.dest / "1st" / name).write_text("kept " + name, encoding="utf-8")
        (self.dest / "1st" / "main.pdf").write_bytes(b"BUILT")
        (self.dest / "1st" / "chap.aux").write_text("stale", encoding="utf-8")
        (self.dest / "1st" / "gone.tex").write_text("removed from the source", encoding="utf-8")
        self.keep = warm.kept_paths(PurePosixPath("1st"), "main", os.listdir(self.src / "1st"))

    def each_copier(self):
        """Yield once with rsync and once with the copytree fallback (rsync hidden)."""
        modes = ["rsync"] if shutil.which("rsync") else []
        modes.append("copytree")
        for mode in modes:
            with self.subTest(copier=mode):
                if mode == "copytree":
                    with mock.patch.object(shutil, "which", return_value=None):
                        yield
                else:
                    yield

    def test_byproducts_and_the_built_pdf_survive_the_copy_and_the_committed_pdf_never_lands(self):
        """The kept files keep their bytes; the committed main.pdf does not overwrite the build's; a file the source
        no longer has and a generated file not kept are removed; the source files arrive."""
        for _ in self.each_copier():
            manuscript_copy_service.copy_manuscript(self.src, self.dest, self.state, self.keep)
            out = self.dest / "1st"
            self.assertEqual((out / "main.pdf").read_bytes(), b"BUILT")
            self.assertEqual((out / "main.aux").read_text(), "kept main.aux")
            self.assertEqual((out / "main.fdb_latexmk").read_text(), "kept main.fdb_latexmk")
            self.assertEqual((out / "main.tex").read_text(), "A")
            self.assertFalse((out / "gone.tex").exists())
            self.assertFalse((out / "chap.aux").exists())
            (out / "gone.tex").write_text("again", encoding="utf-8")
            (out / "chap.aux").write_text("again", encoding="utf-8")

    def test_a_same_size_edit_in_the_same_second_reaches_the_copy(self):
        """An edit that keeps the file's size and its mtime second (a one-letter change right after the last copy)
        still reaches the copy: the copy compares content, not size and mtime."""
        for _ in self.each_copier():
            manuscript_copy_service.copy_manuscript(self.src, self.dest, self.state, self.keep)
            tex = self.src / "1st" / "main.tex"
            st = (self.dest / "1st" / "main.tex").stat()
            tex.write_text("B" if tex.read_text() == "A" else "A", encoding="utf-8")
            os.utime(tex, ns=(st.st_atime_ns, st.st_mtime_ns))
            manuscript_copy_service.copy_manuscript(self.src, self.dest, self.state, self.keep)
            self.assertEqual((self.dest / "1st" / "main.tex").read_text(), tex.read_text())

    def test_without_kept_paths_the_copy_mirrors_the_source_as_before(self):
        """No kept paths (a cold build): byproducts go and the committed PDF is copied, as the copy always did."""
        for _ in self.each_copier():
            manuscript_copy_service.copy_manuscript(self.src, self.dest, self.state)
            out = self.dest / "1st"
            self.assertFalse((out / "main.aux").exists())
            self.assertEqual((out / "main.pdf").read_bytes(), b"COMMITTED")
            (out / "main.aux").write_text("kept main.aux", encoding="utf-8")
            (out / "main.pdf").write_bytes(b"BUILT")


class Warm(unittest.TestCase):
    """compile_tex through run_tracked with stand-ins: warm builds, the skip and its limits, force and recovery."""

    def setUp(self):
        """One document whose main.tex sits in 1st/ of its build root, and the stand-ins."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = root / "state"
        src = root / "ms"
        (src / "1st").mkdir(parents=True)
        main = src / "1st" / "main.tex"
        main.write_text("\\documentclass{article}\\begin{document}A\\end{document}\n", encoding="utf-8")
        self.D = WarmDoc(src=src, main=main, dir=self.state / "docs" / "ms")
        self.D.dir.mkdir(parents=True)
        self.calls = stand_ins(self, root)
        # A hang guard, not a measurement: the stand-in latexmk finishes in milliseconds (#532).
        self.cfg = document_store.BuildConfig(state=self.state, dpi=72, timeout=60)

    def tracked(self, force: bool = False, dpi: int | None = None, **env: str):
        """One tracked build of the document (run_tracked over compile_tex), the stand-ins in the given modes."""
        cfg = self.cfg if dpi is None else document_store.BuildConfig(state=self.state, dpi=dpi, timeout=60)
        with mock.patch.dict(os.environ, env):
            return build_run.run_tracked(
                self.D,
                self.state,
                lambda: latex_build.compile_tex(self.D, cfg, None, force=force),
                "t0",
                build_failure_log,
            )

    def latexmk_runs(self) -> list[str]:
        """How latexmk started each time it ran: "warm" (main.aux was there) or "cold"."""
        return self.calls.read_text().split() if self.calls.exists() else []

    def page_dirs(self) -> list[str]:
        """The page folders of the document, by name."""
        return sorted(p.name for p in self.D.dir.iterdir() if build_history_parse.valid_build_name(p.name))

    def outside_the_copy(self) -> Path:
        """A folder of the account beside the state folder that holds files of a build's names, none of them its own."""
        folder = Path(self.tmp.name).resolve() / "account"
        folder.mkdir()
        for name in BYPRODUCTS:
            (folder / name).write_text("! PRIVATE %s\nl.7 x\n" % name, encoding="utf-8")
        return folder

    def assert_nothing_taken_from(self, folder: Path, result: object) -> None:
        """The build failed for want of a PDF, shows no line of folder's files, and left every one of them there."""
        self.assertIsInstance(result, BuildFailed)
        self.assertEqual(result.kind, "no_pdf")
        self.assertNotIn("PRIVATE", repr(result) + json.dumps(document_store.state_snapshot(self.D)))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(BYPRODUCTS))
        self.assertEqual(self.page_dirs(), [])

    def test_a_run_that_compiled_nothing_ends_in_pages_with_every_latexmk(self):
        """A rebuild that only changes the dpi: latexmk 4.87 and 4.90 vouch for the PDF in the copy, each in its own words.
        4.67 (Ubuntu 20.04) names no target, and words nobody knows yet name none either: latexmk is then asked to
        compile, and the build ends well too."""
        self.assertIsInstance(self.tracked(), BuildOk)
        for dpi, targets, runs in (
            (80, "main.pdf", 1),
            (90, "main.pdf, main.synctex.gz", 1),
            (100, "", 2),
            (110, "main.pdf and more", 2),
        ):
            with self.subTest(targets):
                self.calls.unlink()
                said = f"Latexmk: All targets ({targets}) are up-to-date"
                self.assertIsInstance(self.tracked(dpi=dpi, LIMN_TEST_IDLE=said), BuildOk)
                self.assertEqual(self.latexmk_runs(), ["warm"] * runs)

    def test_a_run_folder_that_became_a_link_gives_no_output_and_loses_no_file(self):
        """What latexmk left is taken from the build copy alone: a latexmkrc that puts a link to another folder in the
        place of the one latexmk ran in gets neither that folder's files published nor any of them removed."""
        folder = self.outside_the_copy()
        self.assert_nothing_taken_from(folder, self.tracked(LIMN_TEST_FOLDER=str(folder)))

    def test_a_forced_build_after_it_starts_in_the_copy_again(self):
        """The link such a run left is gone with the next copy, and clearing for a cold start does not reach past it."""
        folder = self.outside_the_copy()
        self.tracked(LIMN_TEST_FOLDER=str(folder))
        self.assertIsInstance(self.tracked(force=True), BuildOk)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(BYPRODUCTS))

    def test_an_output_that_is_a_link_is_no_output(self):
        """Neither is a single output that is a link to a file outside the copy."""
        folder = self.outside_the_copy()
        linked = {"LIMN_TEST_FOLDER_OF_LINKED": str(folder), "LIMN_TEST_LINKED": "main.pdf"}
        self.assert_nothing_taken_from(folder, self.tracked(**linked))

    def test_a_build_leaves_no_folder_of_taken_outputs(self):
        """The outputs taken out of the copy are gone when the build ends, well or not."""
        for mode in ("ok", "nopdf"):
            self.tracked(force=True, LIMN_TEST_LATEXMK=mode)
            left = [
                p.name for p in self.D.dir.iterdir() if p.is_dir() and not build_history_parse.valid_build_name(p.name)
            ]
            self.assertEqual(left, ["build"])

    def test_a_second_build_finds_the_first_builds_byproducts(self):
        """latexmk of an edited manuscript starts warm: the first build's aux is still in the copy."""
        self.assertIsInstance(self.tracked(), BuildOk)
        self.D.main.write_text(self.D.main.read_text().replace("A", "B"), encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm"])

    def test_an_unchanged_rebuild_runs_nothing_and_counts_no_build(self):
        """A rebuild of the same manuscript, recipe and an ok build on screen is BuildUnchanged naming that build:
        latexmk does not run, no page folder is made, pages.cur, seq and the history's builds stay, and the build
        state is ok with unchanged true."""
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        before = (self.page_dirs(), build_history_store.load_builds(self.D))
        again = self.tracked()
        self.assertIsInstance(again, BuildUnchanged)
        self.assertEqual((again.build, again.pages, again.src_hash), (first.build, first.pages, first.src_hash))
        self.assertEqual(self.latexmk_runs(), ["cold"])
        self.assertEqual(self.page_dirs(), before[0])
        self.assertEqual(document_store.cur_pages(self.D).name, first.build)
        after = build_history_store.load_builds(self.D)
        self.assertEqual((after["seq"], after["last"], list(after["by"])), (1, before[1]["last"], [first.build]))
        snap = document_store.state_snapshot(self.D)
        self.assertEqual((snap["state"], snap["seq"], snap["unchanged"]), ("ok", 1, True))

    def test_the_next_build_clears_the_unchanged_mark(self):
        """A build that starts after an unchanged one reports no unchanged field, running or finished."""
        self.tracked()
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        self.D.main.write_text(self.D.main.read_text().replace("A", "C"), encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertNotIn("unchanged", document_store.state_snapshot(self.D))

    def test_a_changed_source_a_changed_dpi_or_a_failed_last_build_builds(self):
        """Each of these makes the rebuild a real one: an edited .tex, another dpi (the recipe), and a last build
        that failed even though the source is the one on screen."""
        self.tracked()
        self.D.main.write_text(self.D.main.read_text().replace("A", "D"), encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(dpi=100), BuildOk)
        self.assertIsInstance(self.tracked(dpi=100), BuildUnchanged)
        self.D.main.write_text(self.D.main.read_text().replace("D", "E"), encoding="utf-8")
        self.assertIsInstance(self.tracked(dpi=100, LIMN_TEST_LATEXMK="nopdf"), BuildFailed)
        self.D.main.write_text(self.D.main.read_text().replace("E", "D"), encoding="utf-8")
        self.assertIsInstance(self.tracked(dpi=100), BuildOk)

    def test_a_build_on_screen_without_a_recipe_is_rebuilt(self):
        """A page folder without recipe.json (made by an older Limn, before an upgrade) is never kept: the rebuild runs.
        A new build publishes recipe.json beside its .fls and adds no field to builds.json."""
        first = self.tracked()
        recipe = self.D.dir / first.build / "recipe.json"
        self.assertEqual(json.loads(recipe.read_text())["dpi"], 72)
        self.assertNotIn("recipe", build_history_store.load_builds(self.D)["by"][first.build])
        recipe.unlink()
        again = self.tracked()
        self.assertIsInstance(again, BuildOk)
        self.assertNotEqual(again.build, first.build)

    def test_force_rebuilds_cold_even_when_nothing_changed(self):
        """force=True skips the skip and clears the kept byproducts first: latexmk runs, and starts cold."""
        self.tracked()
        res = self.tracked(force=True)
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "cold"])

    def test_a_manuscript_that_prints_a_picture_of_its_own_name_starts_cold(self):
        """TeX would find the PDF of the last build in the copy before the picture, so that PDF is cleared first. A
        picture of another name keeps the byproducts."""
        for name, starts in (("main", ["cold", "cold"]), ("other", ["cold", "warm"])):
            with self.subTest(name):
                text = "\\documentclass{article}\\begin{document}\\includegraphics{%s}A\\end{document}\n" % name
                self.D.main.write_text(text, encoding="utf-8")
                self.assertIsInstance(self.tracked(force=True), BuildOk)
                self.edit("A", "B")
                self.assertIsInstance(self.tracked(), BuildOk)
                self.assertEqual(self.latexmk_runs()[-2:], starts)

    def test_the_bibliography_a_run_printed_is_published_with_its_pages(self):
        """A run that prints the .bbl of the last one starts no bibtex, so its .fls tells: listed there, the .bbl goes with
        the pages; one that lies in the copy unread does not."""
        self.tracked()
        for printed, inputs in ((True, "INPUT main.bbl\\n"), (False, "")):
            with self.subTest(printed):
                (self.D.out / "main.bbl").write_text("\\bibitem{a}", encoding="utf-8")
                self.edit("A" if printed else "B", "B" if printed else "C")
                res = self.tracked(LIMN_TEST_INPUTS=inputs)
                self.assertIsInstance(res, BuildOk)
                self.assertEqual((self.D.dir / res.build / "main.bbl").exists(), printed)

    def test_the_second_run_of_a_misled_build_makes_way_too(self):
        """A run that failed over an old byproduct is made again from nothing. When that one stands still and the manuscript
        is edited meanwhile, the build starts over with the new text, as it does for a first run."""
        self.tracked()
        self.edit("A", "B")
        runs: list[str] = []

        def latexmk(cmd, cwd, timeout, give_up, **how):
            """Fails over main.aux, then stands still while the manuscript is edited, then ends well."""
            runs.append((cwd / "main.tex").read_text(encoding="utf-8").count("C") * "new " + "text")
            if len(runs) == 1:
                (cwd / "main.log").write_text("./main.aux:1: Undefined control sequence.\nl.1 \\x\n", encoding="utf-8")
                return 12, "failed", False
            if len(runs) == 2:
                self.edit("B", "C")
                os.utime(self.D.main, (time.time() + 5, time.time() + 5))
                return None, "stood still", give_up(latex_build.STILL_S)
            for suffix in (".pdf", ".synctex.gz", ".aux", ".log"):
                (cwd / ("main" + suffix)).write_text("made", encoding="utf-8")
            return 0, "Run number 1 of rule 'pdflatex'\n", False

        with mock.patch.object(latex_build, "run_logged", side_effect=latexmk):
            self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(runs, ["text", "text", "new text"])

    def test_an_old_recorder_file_is_not_published_with_a_new_pdf(self):
        """A run that made a PDF and left the last run's .fls in the copy did not say what it read. Published, that .fls
        would stand for this build, and an edit of a file it does not name would be skipped."""
        first = self.tracked()
        self.assertTrue((self.D.dir / first.build / "main.fls").is_file())

        def without_a_recorder(cmd, cwd, timeout, **how):
            """A latexmk that writes everything but its recorder file."""
            for suffix in (".pdf", ".synctex.gz", ".aux", ".log"):
                (cwd / ("main" + suffix)).write_text("new", encoding="utf-8")
            return 0, "Run number 1 of rule 'pdflatex'\n", False

        self.edit("A", "B")
        with mock.patch.object(latex_build, "run_logged", side_effect=without_a_recorder):
            again = self.tracked()
        self.assertIsInstance(again, BuildOk)
        self.assertTrue((self.D.out / "main.fls").is_file())
        self.assertFalse((self.D.dir / again.build / "main.fls").exists())

    def edit(self, old: str, new: str) -> None:
        """Replace old with new in main.tex."""
        self.D.main.write_text(self.D.main.read_text().replace(old, new), encoding="utf-8")

    def test_a_failed_build_clears_the_byproducts_so_the_same_manuscript_starts_cold(self):
        """After a build that made no PDF the copy holds none of the main file's byproducts, and the next build of that
        manuscript starts cold and succeeds: a byproduct may have been what failed."""
        self.tracked()
        self.edit("A", "F")
        self.assertIsInstance(self.tracked(LIMN_TEST_LATEXMK="nopdf"), BuildFailed)
        self.assertEqual([n for n in BYPRODUCTS if (self.D.out / n).exists()], [])
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm", "cold"])

    def test_the_corrected_manuscript_starts_from_what_the_last_good_build_left(self):
        """Not from what the failed one left; and the next edit is as warm as ever, with nothing held any more. The same
        after a build that made a PDF with errors in it."""
        aux = self.D.out / "main.aux"
        for name, broken in (("no PDF", {"LIMN_TEST_LATEXMK": "nopdf"}), ("errors", {"LIMN_TEST_LATEXMK": "errors"})):
            with self.subTest(name):
                self.tracked(force=True)
                for kept in (aux, document_store.cur_pages(self.D) / aux.name):  # as one that wrote it leaves both
                    kept.write_text("of the good build\n", encoding="utf-8")
                self.edit("A", "BROKEN")
                self.assertIsInstance(self.tracked(**broken), BuildFailed | BuildOkWithErrors)
                self.assertFalse(aux.exists())
                self.assertNotIn("main.pdf", [Path(held).name for held in self.D.good.held.files])
                self.edit("BROKEN", "A corrected")
                with mock.patch.object(latex_build, "run_logged", side_effect=LatexmkSeeing(aux)) as latexmk:
                    self.assertIsInstance(self.tracked(), BuildOk)
                self.assertEqual(latexmk.side_effect.seen, ["of the good build\n"])
                self.edit("A corrected", "A")
                self.assertIsInstance(self.tracked(), BuildOk)
                self.assertIsNone(self.D.good.held)
                self.assertEqual(self.latexmk_runs()[-4:], ["cold", "warm", "warm", "warm"])

    def test_a_style_of_the_good_build_that_changed_since_starts_the_corrected_manuscript_cold(self):
        """The build with the mistake put pages on screen and its log names no style, so its own recipe cannot tell."""
        style = self.D.main.parent / "own.bst"
        style.write_text("one\n", encoding="utf-8")
        named = {"LIMN_TEST_BLG": "The style file: ./own.bst\n"}
        self.assertIsInstance(self.tracked(**named), BuildOk)
        for edited, start in ((False, "warm"), (True, "cold")):
            with self.subTest(edited=edited):
                self.edit("A", "BROKEN")
                broken = self.tracked(LIMN_TEST_LATEXMK="errors", LIMN_TEST_BLG="no style\n")
                self.assertIsInstance(broken, BuildOkWithErrors)
                self.edit("BROKEN", "A")
                if edited:
                    style.write_text("two\n", encoding="utf-8")
                self.assertIsInstance(self.tracked(**named), BuildOk)
                self.assertEqual(self.latexmk_runs()[-1], start)

    def test_what_a_good_build_left_comes_back_once(self):
        """A second build that fails had it, and may have failed for it: it runs once more from nothing, and the third
        starts cold. So does a build that is forced, or whose rc file is another one, whatever failed before it."""
        self.tracked()
        for text in ("F", "G"):
            self.edit("A" if text == "F" else "F", text)
            self.assertIsInstance(self.tracked(LIMN_TEST_LATEXMK="nopdf"), BuildFailed)
        self.edit("G", "H")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm", "warm", "cold", "cold"])
        for name in ("force", "rc"):
            with self.subTest(name):
                self.edit("H", "I")
                self.assertIsInstance(self.tracked(LIMN_TEST_LATEXMK="nopdf"), BuildFailed)
                self.edit("I", "H")
                if name == "rc":
                    (self.D.main.parent / ".latexmkrc").write_text("$x = 1;\n", encoding="utf-8")
                self.assertIsInstance(self.tracked(force=name == "force"), BuildOk)
                self.assertEqual(self.latexmk_runs()[-1], "cold")

    def test_a_right_manuscript_is_built_over_what_the_last_one_left(self):
        """TeX stops in the .aux of a manuscript that loaded another package, or names it: the same build runs once more
        from nothing and is ok, and nothing of the failed run is told or held."""
        for told in (
            "./main.aux:2: Undefined control sequence.",
            "! Package x Error: File 'main.aux' not created by x.",
        ):
            with self.subTest(told):
                self.tracked(force=True)
                self.edit("A", "B")
                self.assertIsInstance(self.tracked(LIMN_TEST_LATEXMK="old", LIMN_TEST_ERROR=told), BuildOk)
                self.assertEqual(self.latexmk_runs()[-3:], ["cold", "warm", "cold"])
                self.assertIsNone(self.D.good.held)
                self.edit("B", "A")

    def test_a_manuscript_right_at_last_is_built_at_its_second_build_at_the_latest(self):
        """What the last one left may stop TeX in a place of the manuscript's own, which does not tell the two apart.
        The build fails then; so would the next one from the same byproducts, and that one runs once more from nothing."""
        self.tracked()
        broken = {"LIMN_TEST_LATEXMK": "old", "LIMN_TEST_ERROR": "./main.tex:1: Undefined control sequence."}
        self.edit("A", "B")
        self.assertIsInstance(self.tracked(**broken), BuildFailed)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm"])
        self.edit("B", "C")
        self.assertIsInstance(self.tracked(**broken), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm", "warm", "cold"])

    def test_what_a_killed_server_left_of_a_build_is_not_started_from(self):
        """A server that is killed with its LaTeX leaves a .aux cut short: BibTeX, which runs first, finds no bibliography
        in it, or TeX stops at its last line. That .aux is not the one published with the pages on screen, so the next
        build starts cold; the one after it is warm again."""
        self.tracked()
        aux = self.D.out / "main.aux"
        aux.write_bytes(aux.read_bytes()[:-1])
        self.edit("A", "B")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.edit("B", "C")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "cold", "warm"])

    def test_pages_published_without_an_aux_do_not_start_the_next_build_cold(self):
        """A build on screen that kept no .aux says nothing of the one in the copy, which is used as before."""
        first = self.tracked()
        (self.D.dir / first.build / "main.aux").unlink()
        self.edit("A", "B")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm"])

    def test_too_many_byproducts_and_those_behind_a_link_are_not_held(self):
        """The build after the failed one is cold then, and reads nothing from outside the copy."""
        names = [name for name in BYPRODUCTS if not name.endswith(".pdf")]
        aux = self.D.out / "main.aux"
        folder = self.outside_the_copy()
        for name in ("large", "link"):
            with self.subTest(name):
                self.tracked(force=True)
                if name == "link":
                    aux.unlink()
                    aux.symlink_to(folder / "main.aux")
                self.edit("A", "F")
                sizes = [f.stat().st_size for f in map(self.D.out.joinpath, names) if f.is_file()]
                limit = max(sizes) if name == "large" else good_byproducts_service.HELD_MAX  # each fits, not all
                with mock.patch.object(good_byproducts_service, "HELD_MAX", limit):
                    self.assertIsInstance(self.tracked(LIMN_TEST_LATEXMK="nopdf"), BuildFailed)
                self.assertNotIn("PRIVATE", repr(self.D.good.held))
                self.edit("F", "A")
                self.assertIsInstance(self.tracked(), BuildOk)
                self.assertEqual(self.latexmk_runs()[-1], "cold")

    def test_an_unchanged_rebuild_moves_the_baseline_and_the_published_commit(self):
        """A touched but identical source turns the 'manuscript modified' badge on; the unchanged rebuild turns it
        off (the build's baseline moves to the copy's mtime) and records the commit now checked out."""
        first = self.tracked()
        later = self.D.main.stat().st_mtime + 30
        os.utime(self.D.main, (later, later))
        self.D.mcache[2] = 0.0  # past the 2-second src_mtime memo
        self.assertGreater(freshness_queries.source_newer(self.D, self.state), 2)
        with mock.patch.object(page_publication_service, "_published_head", return_value="abc1234"):
            again = self.tracked()
        self.assertIsInstance(again, BuildUnchanged)
        self.assertEqual(freshness_queries.source_newer(self.D, self.state), 0.0)
        self.assertEqual(document_store.read_head(self.D), "abc1234")
        self.assertEqual(again.head, "abc1234")
        self.assertEqual(build_history_store.load_builds(self.D)["by"][first.build]["src_mtime"], later)

    def test_a_build_names_the_commit_it_copied_when_the_checkout_moves_meanwhile(self):
        """A pull or a commit can land while latexmk runs. The pages show the text the build copied, so the commit of
        that moment is recorded, for new pages and for an unchanged rebuild alike: the later one is still to be built."""
        for kind in (BuildOk, BuildUnchanged):
            with self.subTest(kind=kind.__name__):
                heads = itertools.chain(["abc1234"], itertools.repeat("def5678"))
                with mock.patch.object(page_publication_service, "_published_head", side_effect=heads):
                    built = self.tracked()
                self.assertIsInstance(built, kind)
                self.assertEqual((built.head, document_store.read_head(self.D)), ("abc1234", "abc1234"))

    def test_an_edited_file_the_build_read_is_rebuilt_even_outside_the_fingerprint(self):
        """data.csv is no source suffix, so the fingerprint does not see it; the build's .fls lists it as read. With
        nothing changed the rebuild is skipped; once data.csv changes the rebuild runs; a file the build did not read
        changing (notes.csv) is still skipped."""
        (self.D.src / "1st" / "data.csv").write_text("1,2\n", encoding="utf-8")
        (self.D.src / "1st" / "notes.csv").write_text("x\n", encoding="utf-8")
        reads = {"LIMN_TEST_INPUTS": "INPUT ./data.csv\n"}
        first = self.tracked(**reads)
        self.assertIsInstance(first, BuildOk)
        self.assertIsInstance(self.tracked(**reads), BuildUnchanged)
        (self.D.src / "1st" / "notes.csv").write_text("y\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(**reads), BuildUnchanged)
        (self.D.src / "1st" / "data.csv").write_text("1,3\n", encoding="utf-8")
        again = self.tracked(**reads)
        self.assertIsInstance(again, BuildOk)
        self.assertNotEqual(again.build, first.build)

    def test_an_edit_of_a_file_it_does_not_read_runs_nothing(self):
        """A note beside the manuscript, new or edited, is no part of the document: latexmk does not run again and the
        pages on screen stay."""
        first = self.tracked()
        for text in ("a note\n", "another\n"):
            (self.D.src / "1st" / "notes.tex").write_text(text, encoding="utf-8")
            again = self.tracked()
            self.assertIsInstance(again, BuildUnchanged)
            self.assertEqual(again.build, first.build)
        self.assertEqual(self.latexmk_runs(), ["cold"])

    def test_a_file_the_text_asks_for_is_built_in_once_it_is_there(self):
        """The recorder file does not say that TeX looked for local.cfg in vain, and neither the fingerprint nor latexmk
        sees it come. The text names it, so the rebuild runs; the one after it answers unchanged again."""
        self.D.main.write_text("\\InputIfFileExists{local.cfg}{}{}\n", encoding="utf-8")
        reads = {"LIMN_TEST_INPUTS": "INPUT ./local.cfg\n"}
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        (self.D.src / "1st" / "local.cfg").write_text("x\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(**reads), BuildOk)
        self.assertIsInstance(self.tracked(**reads), BuildUnchanged)

    def test_an_edited_latexmkrc_is_rebuilt(self):
        """A latexmkrc beside the main file and a .latexmkrc in the build root are read by latexmk: editing either makes
        the rebuild run; leaving both alone skips it."""
        rc, root_rc = self.D.src / "1st" / "latexmkrc", self.D.src / ".latexmkrc"
        rc.write_text("$pdf_mode = 1;\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        rc.write_text("$pdf_mode = 1; # edited\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs()[-1], "cold")  # latexmk does not track rc files: the copy goes cold
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        root_rc.write_text("$bibtex_use = 2;\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs()[-1], "cold")
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        self.D.main.write_text(self.D.main.read_text().replace("A", "G"), encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs()[-1], "warm")  # a source edit alone stays warm

    def test_a_new_pdflatex_on_path_goes_cold(self):
        """Another pdflatex first on PATH (a new TeX Live year beside the old one) changes the toolchain's real path:
        the next rebuild is not skipped, and latexmk starts cold."""
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        year = Path(self.tmp.name) / "texlive-next"
        year.mkdir()
        (year / "pdflatex").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (year / "pdflatex").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(year) + os.pathsep + os.environ["PATH"]}):
            self.assertEqual(shutil.which("pdflatex"), str(year / "pdflatex"))
            res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(self.latexmk_runs()[-1], "cold")

    def test_a_name_longer_than_the_file_system_takes_does_not_crash_the_build(self):
        """A recorder file that names a 260-character file (a \\bibliography of a long name) is a name no file system
        takes: the build reads it as a file that is not there and finishes ok, and the next rebuild is skipped."""
        long = {"LIMN_TEST_INPUTS": "INPUT ./" + "b" * 260 + ".bib\n"}
        first = self.tracked(**long)
        self.assertIsInstance(first, BuildOk)
        self.assertIsInstance(self.tracked(**long), BuildUnchanged)

    def run_bounded(self, seconds: float = 30, **env: str):
        """tracked(**env) on a thread that must finish within `seconds` (a read of /dev/zero would never end)."""
        out: list = []
        worker = threading.Thread(target=lambda: out.append(self.tracked(**env)), daemon=True)
        worker.start()
        worker.join(seconds)
        self.assertFalse(worker.is_alive(), "the build hung")
        return out[0]

    def test_an_ilg_linked_to_dev_zero_is_never_read(self):
        """A main.ilg in the copy that is a symlink to /dev/zero is not a plain file: the build neither reads nor hangs
        on it, and finishes ok."""
        self.assertIsInstance(self.tracked(), BuildOk)
        (self.D.out / "main.ilg").symlink_to("/dev/zero")
        self.D.main.write_text(self.D.main.read_text().replace("A", "I"), encoding="utf-8")
        ilg = self.D.out / "main.ilg"
        with mock.patch.object(os, "open", wraps=os.open) as opened:
            self.assertIsInstance(self.run_bounded(), BuildOk)
        flags = [call.args[1] for call in opened.call_args_list if Path(call.args[0]).name == ilg.name]
        self.assertTrue(flags, "the build never looked at the .ilg")
        self.assertTrue(all(f & os.O_NOFOLLOW for f in flags), "the .ilg was opened in a way that follows the link")
        self.assertIsNone(file_identity_queries.read_text(ilg))

    def test_an_rc_linked_to_dev_zero_does_not_hang_the_build(self):
        """A latexmkrc that is a symlink to /dev/zero is compared by what stat says of it, never read: two builds finish,
        the second skipped as unchanged."""
        (self.D.src / "1st" / "latexmkrc").symlink_to("/dev/zero")
        self.assertIsInstance(self.run_bounded(), BuildOk)
        self.assertIsInstance(self.run_bounded(), BuildUnchanged)

    def test_a_recorder_off_document_stays_warm_on_a_tex_edit(self):
        """A build without a .fls still records its cold digest, so a .tex edit of a document with the recorder off
        starts latexmk warm - and, without a .fls, is never skipped."""
        self.assertIsInstance(self.tracked(LIMN_TEST_RECORDER="off"), BuildOk)
        self.D.main.write_text(self.D.main.read_text().replace("A", "J"), encoding="utf-8")
        self.assertIsInstance(self.tracked(LIMN_TEST_RECORDER="off"), BuildOk)
        self.assertEqual(self.latexmk_runs(), ["cold", "warm"])
        self.assertIsInstance(self.tracked(LIMN_TEST_RECORDER="off"), BuildOk)  # nothing changed, but no .fls: builds
        self.assertEqual(self.latexmk_runs()[-1], "warm")

    def test_an_in_tree_bst_latexmk_tracks_stays_warm(self):
        """A .bst in the manuscript that bibtex used is in the .fdb_latexmk sources, which latexmk follows: it is left
        out of the cold digest's styles, so editing it rebuilds warm, not cold."""
        bst = self.D.src / "1st" / "mystyle.bst"
        bst.write_text("ENTRY {} {} {}\n", encoding="utf-8")
        env = {
            "LIMN_TEST_FDB": '["bibtex main"] 1 "main.aux" "main.bbl" "main" 1 0\n  "mystyle.bst" 1 16 abc ""\n',
            "LIMN_TEST_BLG": "This is BibTeX, Version 0.99d\nThe style file: mystyle.bst\n",
        }
        first = self.tracked(**env)
        self.assertEqual(json.loads((self.D.dir / first.build / "recipe.json").read_text())["styles"], [])
        self.assertIsInstance(self.tracked(**env), BuildUnchanged)
        bst.write_text("ENTRY {} {} {} % edited\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(**env), BuildOk)
        self.assertEqual(self.latexmk_runs()[-1], "warm")

    def test_a_build_that_dies_clears_the_byproducts(self):
        """A build that raises (here its render) clears the kept byproducts like any build that does not end ok, so the
        next one starts cold."""
        self.assertIsInstance(self.tracked(), BuildOk)
        self.D.main.write_text(self.D.main.read_text().replace("A", "H"), encoding="utf-8")
        with mock.patch.object(latex_build, "render_pages", side_effect=RuntimeError("render died")):
            died = self.tracked()
        self.assertEqual((type(died).__name__, died.kind), ("BuildAborted", "crashed"))
        self.assertEqual([n for n in BYPRODUCTS if (self.D.out / n).exists()], [])
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertEqual(self.latexmk_runs()[-1], "cold")

    def test_a_build_on_screen_without_a_recorder_file_is_rebuilt(self):
        """When the build on screen kept no .fls (latexmk's recorder off), what it read is unknown: the rebuild runs."""
        first = self.tracked(LIMN_TEST_RECORDER="off")
        self.assertIsInstance(first, BuildOk)
        self.assertFalse((self.D.dir / first.build / "main.fls").exists())
        self.assertIsNone(json.loads((self.D.dir / first.build / "recipe.json").read_text())["digest"])  # no reads
        again = self.tracked(LIMN_TEST_RECORDER="off")
        self.assertIsInstance(again, BuildOk)
        self.assertNotEqual(again.build, first.build)

    def test_a_published_build_carries_its_recorder_file(self):
        """Every new page folder holds the main file's .fls next to its PDF, written by this build."""
        res = self.tracked()
        self.assertTrue((self.D.dir / res.build / "main.fls").is_file())


class Answers(unittest.TestCase):
    """POST /api/rebuild's body for an unchanged rebuild."""

    def test_an_unchanged_rebuild_answers_ok_with_unchanged_true_and_the_build_on_screen(self):
        """The body keeps the agent contract's key order of an ok build and adds unchanged: true last; without ?log=1
        the (empty) log is dropped as for any ok build."""
        res = BuildUnchanged(0.3, None, 12.0, "h", "abc1234", "pages-20261001120000", 25)
        body = finished_build_body(res)
        self.assertEqual(
            list(body),
            [
                "ok",
                "state",
                "errors",
                "log",
                "elapsed_s",
                "src_mtime",
                "src_hash",
                "head",
                "build",
                "pages",
                "unchanged",
            ],
        )
        self.assertEqual((body["ok"], body["state"], body["unchanged"], body["log"]), (True, "ok", True, ""))
        answer, code = rebuild_answer(res, full=False)
        self.assertEqual((code, "log" in answer, answer["build"]), (200, False, "pages-20261001120000"))


class RebuildRoute(Base):
    """POST /api/rebuild with and without ?force=1, through the handler."""

    def setUp(self):
        """The server copy's single document and the stand-ins on PATH."""
        super().setUp()
        self.calls = stand_ins(self, Path(self.tmp.name))

    def post(self, path: str) -> dict:
        """The JSON body of one POST through the handler."""
        code, _, body = split_resp(self.talk(req("POST", path)))
        self.assertEqual(code, 200, body)
        return json.loads(body)

    def test_force_one_rebuilds_what_a_plain_rebuild_skips(self):
        """A second plain rebuild answers unchanged: true with the same build; ?force=1 builds a new one."""
        first = self.post("/api/rebuild")
        self.assertNotIn("unchanged", first)
        again = self.post("/api/rebuild")
        self.assertEqual((again["state"], again["unchanged"], again["build"]), ("ok", True, first["build"]))
        forced = self.post("/api/rebuild?force=1")
        self.assertNotIn("unchanged", forced)
        self.assertNotEqual(forced["build"], first["build"])
        self.assertEqual(self.calls.read_text().split(), ["cold", "cold"])


TEX_DOC = r"""\documentclass{article}
\begin{document}
\section{One}\label{sec:a}
See section~\ref{sec:a}. WORD.
\end{document}
"""
BOOK_DOC = r"""\documentclass{article}
\begin{document}
\tableofcontents
\include{ch1}
\include{part/ch2}
\end{document}
"""
# Prints which engine typeset it: XeTeX and LuaTeX each define a primitive pdfTeX lacks.
ENGINE_DOC = r"""\documentclass{article}
\begin{document}
\ifdefined\XeTeXversion ENGINEXETEX\else\ifdefined\directlua ENGINELUATEX\else ENGINEPDFTEX\fi\fi
\end{document}
"""


# How latexmk 4.67 (Ubuntu 20.04; 4.70 of Debian 11 alike) reads its rc files: it imports no abs_path, and puts the file of
# LATEXMKRCSYS last in the list of system files. Prints $pdf_mode, and "again" when that file is read a second time.
OLD_LATEXMK = r"""
use FileHandle; use Cwd;
$My_name = 'Latexmk'; $auto_rc_use = 1; $pdf_mode = 0; $HOME = ''; $XDG_CONFIG_HOME = '';
@rc_system_files = ('/nowhere/LatexMk');
sub read_first_rc_file_in_list { foreach my $rc_file (@_) { if ( -e $rc_file ) { process_rc_file($rc_file); return; } } }
sub process_rc_file {
    my $rc_file = $_[0];
    if ( $rc_file eq $ARGV[0] && $limn_reads++ ) { print "again "; return 0; }
    my $RCH = new FileHandle; open $RCH, "<$rc_file"; { local $/; eval <$RCH>; } close $RCH;
    if ($@) { die "Initialization file gave an error: $@"; }
    return 0;
}
push @rc_system_files, $ENV{LATEXMKRCSYS};
process_rc_file( $ENV{LATEXMKRCSYS} );
print $pdf_mode;
"""


@pytest.mark.skipif(shutil.which("perl") is None, reason="needs perl")
def test_limns_rc_reads_the_manuscripts_rc_with_an_older_latexmk(tmp_path):
    """With latexmk 4.67 and 4.70 a manuscript that holds a latexmkrc builds with the engine it chooses: Limn's system rc
    needs no routine they lack, and does not read itself where the machine has no system rc."""
    (tmp_path / ".latexmkrc").write_text("$pdf_mode = 5;\n", encoding="utf-8")
    (tmp_path / "latexmk").write_text(OLD_LATEXMK, encoding="utf-8")
    rc = str(latexmk_service.ENGINE_RC_FILE)
    ran = subprocess.run(
        ["perl", "latexmk", rc],
        cwd=tmp_path,
        env=os.environ | {"LATEXMKRCSYS": rc},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (ran.stdout, ran.returncode) == ("5", 0), ran.stderr


class WarmWithLatexmk(unittest.TestCase):
    """The real latexmk on a small manuscript: one pdflatex run per edit, labels that follow a rename, a committed PDF
    that never stands in for the build's, a failure the next build recovers from, and the cases where what latexmk left
    in the copy must not stand for a build (a recorder switched off, a shipped .fls, an $out_dir)."""

    def setUp(self):
        """A manuscript with main.tex in 1st/ (and a committed main.pdf there), and its document."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = root / "state"
        src = root / "ms"
        (src / "1st").mkdir(parents=True)
        self.main = src / "1st" / "main.tex"
        self.main.write_text(TEX_DOC, encoding="utf-8")
        (src / "1st" / "main.pdf").write_bytes(b"%PDF-1.4 COMMITTED, not the build's\n")
        self.D = WarmDoc(src=src, main=self.main, dir=self.state / "docs" / "ms")
        self.D.dir.mkdir(parents=True)

    def tracked(self, dpi: int = 50):
        """One tracked real build at dpi."""
        cfg = document_store.BuildConfig(state=self.state, dpi=dpi, timeout=120)
        return build_run.run_tracked(
            self.D, self.state, lambda: latex_build.compile_tex(self.D, cfg, None), "t0", build_failure_log
        )

    def text_of(self, res) -> str:
        """The text pdftotext reads from the PDF published with build outcome res."""
        pdf = self.D.dir / res.build / "main.pdf"
        return subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True).stdout

    def pdflatex_runs(self) -> int:
        """How many times the last latexmk ran pdflatex (its build.log)."""
        return len(re.findall(r"Run number \d+ of rule 'pdflatex'", (self.D.dir / "build.log").read_text()))

    def edit(self, old: str, new: str) -> None:
        """Replace old with new in main.tex."""
        self.main.write_text(self.main.read_text().replace(old, new), encoding="utf-8")

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_one_word_edit_runs_pdflatex_once_and_publishes_a_fresh_recorder_file(self):
        """The cold first build runs pdflatex more than once; a one-word edit then runs it once, and the new page
        folder holds the .fls that run wrote."""
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertGreater(self.pdflatex_runs(), 1)
        self.edit("WORD", "TERM")
        started = time.time()
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(self.pdflatex_runs(), 1)
        fls = self.D.dir / res.build / "main.fls"
        self.assertEqual(fls.read_bytes(), (self.D.out / "main.fls").read_bytes())
        self.assertGreaterEqual(fls.stat().st_mtime, started - 1)

    def book(self) -> Path:
        """Make the manuscript a table of contents and two chapters brought in with \\include, the second in a folder of
        its own and referring to the first. Answers the folder of main.tex."""
        folder = self.main.parent
        (folder / "part").mkdir()
        self.main.write_text(BOOK_DOC, encoding="utf-8")
        (folder / "ch1.tex").write_text("\\section{One}\\label{sec:a}\nWORD.\n", encoding="utf-8")
        (folder / "part" / "ch2.tex").write_text("\\section{Two}\nSee section~\\ref{sec:a}.\n", encoding="utf-8")
        return folder

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_one_word_edit_of_a_chapter_runs_pdflatex_once(self):
        """A book split with \\include keeps its cross-references in an .aux per chapter. They are there for the next
        build as the main file's is, so a word changed in a chapter costs one run and the references stay resolved."""
        folder = self.book()
        self.assertIsInstance(self.tracked(), BuildOk)
        (folder / "ch1.tex").write_text("\\section{One}\\label{sec:a}\nTERM.\n", encoding="utf-8")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(self.pdflatex_runs(), 1)
        text = self.text_of(res)
        self.assertIn("TERM", text)
        self.assertIn("See section 1", text)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_corrected_mistake_runs_pdflatex_once_and_makes_the_pages_of_a_cold_build(self):
        """A mistake that leaves no PDF, and one that TeX goes on after: the build of the corrected book costs one run as
        an edit does, chapters and all, and each page shows what a build from nothing prints."""
        folder = self.book()
        for mistake, outcome in (("\\input{missing-file}", BuildFailed), ("\\undefinedthing", BuildOkWithErrors)):
            with self.subTest(mistake):
                (folder / "ch1.tex").write_text("\\section{One}\\label{sec:a}\nWORD.\n", encoding="utf-8")
                self.tracked()
                (folder / "ch1.tex").write_text(mistake + "\n", encoding="utf-8")
                self.assertIsInstance(self.tracked(), outcome)
                (folder / "ch1.tex").write_text("\\section{One}\\label{sec:a}\nTERM.\n", encoding="utf-8")
                res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertEqual(self.pdflatex_runs(), 1)
                shown = page_digests((self.D.dir / res.build / "main.pdf").read_bytes())
                latex_build.clear_byproducts(self.D)
                (folder / "ch1.tex").touch()
                cold = self.tracked(dpi=51)
                self.assertGreater(self.pdflatex_runs(), 1)
                self.assertEqual(page_digests((self.D.dir / cold.build / "main.pdf").read_bytes()), shown)
                self.assertNotIn(None, shown)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_manuscript_without_a_command_of_the_last_one_builds_at_once(self):
        """The table of contents, or a chapter's .aux, of the last build holds a command that this manuscript has no
        more. It is right, so its first build is ok and prints what a build from nothing prints: after a good build as
        after one with a mistake."""
        folder = self.book()
        write = "\\makeatletter\\immediate\\write\\@auxout{\\string\\mine}\\makeatother "
        start = "\\begin{document}"
        whole = BOOK_DOC.replace(start, "\\DeclareRobustCommand\\mine{}\n" + start)
        for name, chapter, mistake in (
            ("contents", "\\section{One \\mine}\nWORD.\n", ""),
            ("chapter", "\\section{One}\nWORD. " + write, "\\undefinedthing"),
        ):
            with self.subTest(name):
                self.main.write_text(whole, encoding="utf-8")
                (folder / "ch1.tex").write_text(chapter, encoding="utf-8")
                self.assertIsInstance(self.tracked(), BuildOk)
                if mistake:
                    (folder / "ch1.tex").write_text(chapter + mistake, encoding="utf-8")
                    self.assertIsInstance(self.tracked(), BuildOkWithErrors)
                self.main.write_text(BOOK_DOC, encoding="utf-8")
                (folder / "ch1.tex").write_text("\\section{One}\\label{sec:a}\nTERM.\n", encoding="utf-8")
                res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertIn("See section 1", self.text_of(res))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_the_contents_of_the_chapters_are_published_in_the_order_of_the_book(self):
        """The main file's .aux of a book split with \\include holds none of its chapters' headings, so the outline of the
        viewer had no numbers there. The build publishes the lines of all of them beside its pages."""
        self.book()
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        rows = toc_labels((self.D.dir / res.build / page_folder_store.CONTENTS_NAME).read_text(encoding="utf-8"))
        self.assertEqual([(row["number"], row["title"]) for row in rows], [("1", "One"), ("2", "Two")])
        self.main.write_text(TEX_DOC, encoding="utf-8")
        res = self.tracked()
        self.assertFalse((self.D.dir / res.build / page_folder_store.CONTENTS_NAME).exists())

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_chapter_that_left_the_book_leaves_no_aux_in_the_copy(self):
        """The .aux of a chapter whose .tex is gone goes with it, and so does one the manuscript now ships itself: the
        manuscript's own file is what the copy holds."""
        folder = self.book()
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertTrue((self.D.out / "part" / "ch2.aux").is_file())
        (folder / "part" / "ch2.tex").unlink()
        self.main.write_text(BOOK_DOC.replace("\\include{part/ch2}", ""), encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertFalse((self.D.out / "part" / "ch2.aux").exists())
        (folder / "ch1.aux").write_text("\\relax\n", encoding="utf-8")
        self.assertNotIn("1st/ch1.aux", latex_build._kept(self.D))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_clearing_the_byproducts_takes_the_chapters_too(self):
        """What a forced or failed build clears is all TeX could read back of the last run."""
        self.book()
        self.assertIsInstance(self.tracked(), BuildOk)
        latex_build.clear_byproducts(self.D)
        self.assertEqual([str(p) for p in self.D.out.rglob("*.aux")], [])

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_an_edit_of_a_file_only_another_document_reads_leaves_the_build_on_screen(self):
        """Two manuscripts share a folder. A commit that edits a section of the other one, or adds a file to it, makes
        latexmk find this one up to date: its pages stay the build on screen and nobody is told it changed. An edit of a
        section it does read, and a build after one with LaTeX errors, make new pages."""
        other, own = self.main.parent / "sec_en.tex", self.main.parent / "sec_ko.tex"
        other.write_text("English.\n", encoding="utf-8")
        own.write_text("Hangul.\n", encoding="utf-8")
        self.edit("WORD.", "\\input{sec_ko}")
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        for path in (other, self.main.parent / "sec_en_new.tex"):
            path.write_text("Another sentence.\n", encoding="utf-8")
            with mock.patch.object(page_publication_service, "_published_head", return_value="abc1234"):
                again = self.tracked()
            self.assertIsInstance(again, BuildUnchanged)
            self.assertEqual((again.build, again.pages, again.head), (first.build, first.pages, "abc1234"))
            self.assertEqual(build_history_store.load_builds(self.D)["seq"], 1)
            self.D.mcache[2] = 0.0  # past the 2-second src_mtime memo
            self.assertEqual(freshness_queries.source_newer(self.D, self.state), 0.0)
        own.write_text("Hangul \\undefinedword.\n", encoding="utf-8")
        broken = self.tracked()
        self.assertIsInstance(broken, BuildOkWithErrors)
        other.write_text("English again.\n", encoding="utf-8")
        self.assertNotIsInstance(self.tracked(), BuildUnchanged)
        own.write_text("Hangul, edited.\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_document_of_included_chapters_is_unchanged_too(self):
        """Every run writes a chapter's .aux and reads it back, and the copy drops it as no file of the manuscript. That
        is no change: a rebuild with nothing edited, or with a note edited, makes no new pages."""
        (self.main.parent / "one.tex").write_text("Chapter.\n", encoding="utf-8")
        self.edit("WORD.", "\\include{one}")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        (self.main.parent / "notes.tex").write_text("A note.\n", encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildUnchanged)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_file_tex_finds_first_once_it_is_there_is_printed(self):
        """An optional chapter appears, and a local copy of a package, both saved long before the last build: latexmk
        alone finds its PDF up to date. The rebuild prints both."""
        folder = self.main.parent
        self.edit("WORD.", "\\InputIfFileExists{extra.tex}{}{}")
        self.edit("\\begin{document}", "\\usepackage{verbatim}\\begin{document}")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        for name, text, word in (
            ("extra.tex", "OPTIONALWORD\n", "OPTIONALWORD"),
            ("verbatim.sty", "\\AtBeginDocument{PACKAGEWORD}\n", "PACKAGEWORD"),
        ):
            with self.subTest(name):
                (folder / name).write_text(text, encoding="utf-8")
                os.utime(folder / name, (1_000_000_000, 1_000_000_000))
                res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertIn(word, self.text_of(res))
                self.assertIsInstance(self.tracked(), BuildUnchanged)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex", "lualatex")
    def test_the_engine_a_latexmkrc_chooses_makes_the_pdf(self):
        """latexmk reads a latexmkrc before its switches, and the build keeps the way to a PDF that rc chose: $pdf_mode 5
        is XeTeX and 4 LuaTeX. An rc that chose none, or asked for DVI only, gets pdflatex's PDF and no DVI run, as a
        manuscript without an rc does."""
        self.main.write_text(ENGINE_DOC, encoding="utf-8")
        rc = self.main.parent / ".latexmkrc"
        for text, engine in (
            ("$pdf_mode = 5;\n", "XETEX"),
            ("$pdf_mode = 4;\n", "LUATEX"),
            ("$pdf_mode\n  = 5;\n", "XETEX"),
            ("$dvi_mode = 1;\n", "PDFTEX"),
            (None, "PDFTEX"),
        ):
            with self.subTest(rc=text):
                if text is None:
                    rc.unlink()
                else:
                    rc.write_text(text, encoding="utf-8")
                res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), [engine])
                self.assertNotIn("rule 'latex'", (self.D.dir / "build.log").read_text())

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "lualatex")
    def test_a_system_rc_alone_does_not_choose_the_engine(self):
        """The machine's system rc ($LATEXMKRCSYS here) with $pdf_mode = 4: with no rc in the manuscript, or with one
        that sets no mode (a message that merely spells '$pdf_mode = 5'), the build is pdflatex's, as before - a
        machine-wide setting never switches a manuscript to another engine. A mode the manuscript's rc sets wins, and
        the manuscript's rc sees the mode unset, as latexmk with no system rc shows it ($pdf_mode ||= 5 is XeLaTeX)."""
        self.main.write_text(ENGINE_DOC, encoding="utf-8")
        sysrc = Path(self.tmp.name) / "LatexMk"
        sysrc.write_text("$pdf_mode = 4;\n", encoding="utf-8")
        rc = self.main.parent / ".latexmkrc"
        for text, engine in (
            (None, "PDFTEX"),
            ("warn 'Set $pdf_mode = 5 to enable XeLaTeX' if 0;\n", "PDFTEX"),
            ("$pdf_mode = 5;\n", "XETEX"),
            ("$pdf_mode ||= 5;\n", "XETEX"),
        ):
            with self.subTest(rc=text):
                if text is not None:
                    rc.write_text(text, encoding="utf-8")
                with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(sysrc)}):
                    res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), [engine])

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex")
    def test_the_rc_files_are_read_as_latexmk_reads_them(self):
        """Through Limn's system rc, latexmk still reads the rc files its own way: a system rc that sets $auto_rc_use = 0
        keeps the manuscript's rc from running at all, and a manuscript rc that puts a switch in front of the command
        line (unshift @ARGV) builds as it does under a plain latexmk."""
        self.main.write_text(ENGINE_DOC, encoding="utf-8")
        rc = self.main.parent / ".latexmkrc"
        sysrc = Path(self.tmp.name) / "LatexMk"
        sysrc.write_text("$auto_rc_use = 0;\n", encoding="utf-8")
        rc.write_text("$pdf_mode = 5;\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(sysrc)}):
            res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), ["PDFTEX"])
        rc.write_text('$pdf_mode = 5;\nunshift @ARGV, "-silent";\n', encoding="utf-8")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), ["XETEX"])

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex", "lualatex")
    def test_the_machines_rc_sees_what_the_server_gave_latexmk(self):
        """The machine's system rc runs with the $LATEXMKRCSYS and the system rc list the server gave latexmk, and its
        tools see no variable of Limn's: an rc that reads a companion file beside itself builds. A $LATEXMKRCSYS that
        names no file gets latexmk's warning and no system rc. A system rc that is the manuscript's own rc
        ($LATEXMKRCSYS=./.latexmkrc) still chooses the engine, read once, and a user rc read after it does not."""
        self.main.write_text(ENGINE_DOC, encoding="utf-8")
        machine = Path(self.tmp.name) / "machine"
        machine.mkdir()
        (machine / "companion.pl").write_text("$pdf_mode = 4;\n1;\n", encoding="utf-8")
        sysrc = machine / "LatexMk"
        sysrc.write_text(
            "use File::Basename;\n"
            "die 'no machine rc' unless $ENV{LATEXMKRCSYS} eq '%s' && $rc_system_files[0] eq '%s';\n"
            "die 'a Limn variable' if exists $ENV{LIMN_LATEXMKRCSYS};\n"
            "my $companion = dirname($ENV{LATEXMKRCSYS}) . '/companion.pl';\n"
            "do $companion or die 'no companion';\n" % (sysrc, sysrc),
            encoding="utf-8",
        )
        rc = self.main.parent / ".latexmkrc"
        rc.write_text("$pdf_mode ||= 5;\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(sysrc)}):
            res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), ["XETEX"])
        rc.write_text("$pdf_mode = 4;\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LATEXMKRCSYS": str(machine / "missing")}):
            res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), ["LUATEX"])
        self.assertIn("but the file doesn't exist", (self.D.dir / "build.log").read_text())
        rc.write_text(
            "$pdf_mode ||= 5;\npush @limn_reads, 1;\ndie 'read twice' if @limn_reads > 1;\n", encoding="utf-8"
        )
        home = Path(self.tmp.name) / "home"
        home.mkdir()
        (home / ".latexmkrc").write_text("$pdf_mode = 4;\n", encoding="utf-8")
        for env in ({}, {"HOME": str(home), "XDG_CONFIG_HOME": ""}):
            with self.subTest(env=env), mock.patch.dict(os.environ, {"LATEXMKRCSYS": "./.latexmkrc", **env}):
                res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), ["XETEX"])

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex", "lualatex")
    def test_the_main_files_engine_line_chooses_the_engine_no_rc_chose(self):
        """An editor's engine line (% !TEX program = ...) builds with that engine without a latexmkrc, and with one that
        sets no mode; a mode the rc sets wins over the line."""
        rc = self.main.parent / ".latexmkrc"
        for line, text, engine in (
            ("xelatex", None, "XETEX"),
            ("lualatex", None, "LUATEX"),
            ("xelatex", "$bibtex_use = 2;\n", "XETEX"),
            ("xelatex", "$pdf_mode = 4;\n", "LUATEX"),
        ):
            with self.subTest(line=line, rc=text):
                self.main.write_text("%% !TEX program = %s\n%s" % (line, ENGINE_DOC), encoding="utf-8")
                if text is None:
                    rc.unlink(missing_ok=True)
                else:
                    rc.write_text(text, encoding="utf-8")
                res = self.tracked()
                self.assertIsInstance(res, BuildOk)
                self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), [engine])

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex")
    def test_the_switches_and_the_recipe_name_the_engine_line_read_before_latexmk(self):
        """An rc that rewrites the copied main file's engine line while latexmk runs: the build ran with the line the
        copy held before latexmk, and its recipe names that engine too, so a source edit to the rewritten engine goes
        cold."""
        self.main.write_text("% !TEX program = xelatex\n" + ENGINE_DOC, encoding="utf-8")
        (self.main.parent / ".latexmkrc").write_text(
            "open(my $in, '<', 'main.tex') or die; my $t = do { local $/; <$in> }; close $in;\n"
            "$t =~ s/program = xelatex/program = lualatex/; open(my $out, '>', 'main.tex') or die; print $out $t;\n"
            "close $out;\n",
            encoding="utf-8",
        )
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(res)), ["XETEX"])
        stored = warm.parsed_recipe((self.D.dir / res.build / warm.RECIPE_NAME).read_bytes())
        self.assertFalse(warm.goes_cold(stored, cold_recipe.cold_digest(self.D, [], 5)))
        self.assertTrue(warm.goes_cold(stored, cold_recipe.cold_digest(self.D, [], 4)))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_build_on_screen_made_with_other_switches_goes_cold(self):
        """A build on screen made with other latexmk switches - here an earlier Limn's -e code, which left an rc's
        output folders in place: the kept byproducts are cleared and latexmk compiles, instead of finding the targets
        that earlier run made up to date."""
        (self.main.parent / ".latexmkrc").write_text("$bibtex_use = 2;\n", encoding="utf-8")
        with mock.patch.object(latexmk_service, "OUTPUT_HERE", ""):
            self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIsInstance(self.tracked(), BuildOk)
        self.assertIn("Run number 1 of rule", (self.D.dir / "build.log").read_text())

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_latexmkrc_that_moves_the_outputs_builds_in_the_run_folder(self):
        """A manuscript's latexmkrc that sends the outputs elsewhere ($out_dir, $aux_dir, $out2_dir) or names them
        otherwise ($jobname) still builds: Limn's -e code puts them back in the folder latexmk runs in under the main
        file's name, where the build reads the PDF, its SyncTeX, the .aux and the recorder file, and an edit stays warm."""
        (self.main.parent / ".latexmkrc").write_text(
            "$out_dir = 'build';\n$aux_dir = 'aux';\n$out2_dir = 'out2';\n$jobname = 'paper';\n", encoding="utf-8"
        )
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        for name in ("main.pdf", "main.synctex.gz", "main.aux", "main.fls"):
            self.assertTrue((self.D.out / name).is_file(), name)
        for folder in ("build", "aux", "out2"):
            self.assertFalse((self.D.out / folder).exists(), folder)
        self.edit("WORD", "OUTDIRWORD")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("OUTDIRWORD", self.text_of(res))
        self.assertEqual(self.pdflatex_runs(), 1)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex")
    def test_a_warm_xelatex_build_keeps_its_xdv_and_latexmk_vouches_for_it(self):
        """An rc that asks for XeLaTeX and an XDV file: the build still ends in a PDF, the .xdv stays in the copy with
        the other byproducts, and a rebuild that only changes the dpi compiles nothing - latexmk's up-to-date line
        names main.xdv and main.pdf, and that vouches for the PDF it kept."""
        self.main.write_text(ENGINE_DOC, encoding="utf-8")
        (self.main.parent / ".latexmkrc").write_text("$pdf_mode = 5;\n$xdv_mode = 1;\n", encoding="utf-8")
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        self.assertEqual(re.findall(r"ENGINE(\w+)", self.text_of(first)), ["XETEX"])
        self.assertTrue((self.D.out / "main.xdv").is_file())
        res = self.tracked(dpi=60)
        self.assertIsInstance(res, BuildOk)
        idle = (self.D.dir / "build.log").read_text()
        self.assertNotIn("Run number", idle)
        self.assertEqual(warm.up_to_date_target(idle), "main.xdv main.pdf")
        self.assertNotEqual(res.build, first.build)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_jobname_that_reads_as_two_targets_does_not_vouch_for_the_old_pdf(self):
        """latexmk prints 'All targets (main.xdv main.pdf)' for XeLaTeX's two targets and for the one PDF of a -jobname
        'main.xdv main'. After an edit, a rebuild under that jobname leaves main.pdf as it was; the build must not
        publish that old PDF as the edit's (the rc reads the jobname from the environment, so its bytes stay the same
        and the copy stays warm; it puts the switch after Limn's -e code, which would put a $jobname back)."""
        rc = self.main.parent / ".latexmkrc"
        rc.write_text('push @ARGV, "-jobname=$ENV{LIMN_TEST_JOBNAME}" if $ENV{LIMN_TEST_JOBNAME};\n', encoding="utf-8")
        self.assertIsInstance(self.tracked(), BuildOk)
        self.edit("WORD", "NEWWORD")
        with mock.patch.dict(os.environ, {"LIMN_TEST_JOBNAME": "main.xdv main"}):
            res = self.tracked()
        self.assertEqual(warm.up_to_date_target((self.D.dir / "build.log").read_text()), "main.xdv main.pdf")
        self.assertNotIsInstance(res, BuildOk)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "xelatex")
    def test_a_xelatex_jobname_that_reads_as_targets_does_not_vouch_for_the_old_pdf(self):
        """The same with XeLaTeX: a -jobname 'main.xdv main' prints 'main.xdv main.xdv main.xdv main.pdf', no route's
        list, so the old PDF of an XeLaTeX build is not published as the edit's."""
        rc = self.main.parent / ".latexmkrc"
        rc.write_text(
            '$pdf_mode = 5;\npush @ARGV, "-jobname=$ENV{LIMN_TEST_JOBNAME}" if $ENV{LIMN_TEST_JOBNAME};\n',
            encoding="utf-8",
        )
        self.assertIsInstance(self.tracked(), BuildOk)
        self.edit("WORD", "NEWWORD")
        with mock.patch.dict(os.environ, {"LIMN_TEST_JOBNAME": "main.xdv main"}):
            res = self.tracked()
        self.assertNotIsInstance(res, BuildOk)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_file_of_a_step_name_the_manuscript_ships_stays_in_the_copy(self):
        """A manuscript that ships a main.dvi of its own keeps nothing between builds (warm.kept_paths), and its file
        is the manuscript's: the cold first build must not remove it from the copy before latexmk runs."""
        (self.main.parent / "main.dvi").write_bytes(b"shipped\n")
        self.edit("WORD.", "WORD. \\IfFileExists{main.dvi}{SHIPPEDFOUND}{SHIPPEDMISSING}")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("SHIPPEDFOUND", self.text_of(res))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_renamed_label_resolves_in_the_warm_build(self):
        """Renaming the label and its reference leaves no undefined reference and no stale label in the aux."""
        self.assertIsInstance(self.tracked(), BuildOk)
        self.edit("sec:a", "sec:b")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        aux = (self.D.dir / res.build / "main.aux").read_text()
        self.assertIn("\\newlabel{sec:b}", aux)
        self.assertNotIn("sec:a", aux)
        log = (self.D.out / "main.log").read_text()
        self.assertNotIn("undefined references", log)
        self.assertNotIn("Reference `sec", log)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_the_committed_pdf_never_stands_in_for_the_builds(self):
        """With a committed main.pdf beside main.tex, a rebuild that latexmk finds up to date (only the dpi changed)
        publishes the PDF the first build made, with its aux and .fls - never the committed file."""
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        built = (self.D.dir / first.build / "main.pdf").read_bytes()
        self.assertNotIn(b"COMMITTED", built)
        res = self.tracked(dpi=60)
        self.assertIsInstance(res, BuildOk)
        self.assertNotEqual(res.build, first.build)
        self.assertIn("are up-to-date", (self.D.dir / "build.log").read_text())
        self.assertEqual((self.D.dir / res.build / "main.pdf").read_bytes(), built)
        self.assertTrue((self.D.dir / res.build / "main.aux").is_file())
        self.assertTrue((self.D.dir / res.build / "main.fls").is_file())

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_build_after_a_failed_one_is_right(self):
        """A manuscript that cannot compile fails and clears the byproducts; fixed, it builds ok with its label."""
        self.assertIsInstance(self.tracked(), BuildOk)
        self.edit("\\end{document}", "\\input{missing-file}\n\\end{document}")
        self.assertIsInstance(self.tracked(), BuildFailed)
        self.assertFalse((self.D.out / "main.aux").exists())
        self.edit("\\input{missing-file}\n", "")
        self.edit("sec:a", "sec:c")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("\\newlabel{sec:c}", (self.D.dir / res.build / "main.aux").read_text())

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_an_edited_csv_the_manuscript_inputs_is_rebuilt(self):
        """A same-size CSV edit with its exact mtime preserved must appear in the rebuilt PDF, even though
        latexmk's timestamp shortcut would otherwise leave the preceding PDF untouched."""
        csv = self.main.parent / "data.csv"
        csv.write_text("12,34\n", encoding="utf-8")
        self.edit("WORD.", "WORD. \\input{data.csv}")
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        self.assertIn("12,34", self.text_of(first))
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        before = csv.stat()
        csv.write_text("56,78\n", encoding="utf-8")
        os.utime(csv, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual((csv.stat().st_size, csv.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("56,78", self.text_of(res))
        self.assertNotIn("12,34", self.text_of(res))
        self.assertIsInstance(self.tracked(), BuildUnchanged)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_recorder_switched_off_never_publishes_the_old_recorder_file(self):
        """(A) The first build reads data1.csv with the recorder on. A latexmkrc then turns the recorder off and the
        .tex switches to data2.csv: that build publishes no .fls (the copy's is the old one, naming data1.csv) and a
        recipe without reads, so a same-size, same-mtime data2.csv edit still reaches the next warm PDF."""
        folder = self.main.parent
        (folder / "data1.csv").write_text("11,11\n", encoding="utf-8")
        (folder / "data2.csv").write_text("22,22\n", encoding="utf-8")
        self.edit("WORD.", "WORD. \\input{data1.csv}")
        first = self.tracked()
        self.assertTrue((self.D.dir / first.build / "main.fls").is_file())
        (folder / "latexmkrc").write_text("$recorder = 0;\n", encoding="utf-8")
        self.edit("data1.csv", "data2.csv")
        second = self.tracked()
        self.assertIsInstance(second, BuildOk)
        self.assertFalse((self.D.dir / second.build / "main.fls").exists())
        self.assertIsNone(json.loads((self.D.dir / second.build / "recipe.json").read_text())["digest"])  # no reads
        csv = folder / "data2.csv"
        before = csv.stat()
        csv.write_text("99,99\n", encoding="utf-8")
        os.utime(csv, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual((csv.stat().st_size, csv.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))
        third = self.tracked()
        self.assertIsInstance(third, BuildOk)
        self.assertIn("99,99", self.text_of(third))
        self.assertNotIn("22,22", self.text_of(third))
        self.assertFalse((self.D.dir / third.build / "main.fls").exists())
        self.assertEqual(self.pdflatex_runs(), 1)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_shipped_recorder_file_is_never_published(self):
        """(B) The manuscript ships an old main.fls (naming data1.csv) and turns the recorder off. Neither the cold build
        that copies it nor, once it is removed from the manuscript, the warm build that finds it left in the copy
        publishes it, and a same-size, same-mtime data2.csv edit rebuilds warm with its actual new text."""
        folder = self.main.parent
        (folder / "data1.csv").write_text("11,11\n", encoding="utf-8")
        (folder / "data2.csv").write_text("22,22\n", encoding="utf-8")
        (folder / "latexmkrc").write_text("$recorder = 0;\n", encoding="utf-8")
        (folder / "main.fls").write_text("PWD /elsewhere\nINPUT ./data1.csv\nINPUT ./main.tex\n", encoding="utf-8")
        self.edit("WORD.", "WORD. \\input{data2.csv}")
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        self.assertFalse((self.D.dir / first.build / "main.fls").exists())
        (folder / "main.fls").unlink()
        second = self.tracked()
        self.assertIsInstance(second, BuildOk)
        self.assertFalse((self.D.dir / second.build / "main.fls").exists())
        csv = folder / "data2.csv"
        before = csv.stat()
        csv.write_text("77,77\n", encoding="utf-8")
        os.utime(csv, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual((csv.stat().st_size, csv.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))
        third = self.tracked()
        self.assertIsInstance(third, BuildOk)
        self.assertIn("77,77", self.text_of(third))
        self.assertNotIn("22,22", self.text_of(third))
        self.assertFalse((self.D.dir / third.build / "main.fls").exists())
        self.assertEqual(self.pdflatex_runs(), 1)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_an_out_dir_in_latexmkrc_fails_instead_of_showing_the_old_pdf(self):
        """(C) A latexmkrc that sends latexmk's PDF elsewhere past Limn's -e code (a -outdir switch it pushes after
        Limn's switches): an edit then fails as no_pdf and the screen keeps the first build, never a BuildOk that
        publishes the PDF left in the copy."""
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        (self.main.parent / "latexmkrc").write_text("push @ARGV, '-outdir=build';\n", encoding="utf-8")
        self.edit("WORD", "OUTDIRWORD")
        res = self.tracked()
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(res.kind, "no_pdf")
        self.assertEqual(document_store.cur_pages(self.D).name, first.build)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_the_output_of_a_run_that_compiled_does_not_vouch(self):
        """latexmk's output after a run that compiled ends with its up-to-date line too; with the PDF that run wrote,
        vouched refuses. The output of a run that compiled nothing (only the dpi changed), with the PDF untouched,
        vouches."""
        self.assertIsInstance(self.tracked(), BuildOk)
        pdf = self.D.out / "main.pdf"
        before = file_identity_queries.signature(pdf)
        self.edit("WORD", "TERM")
        self.assertIsInstance(self.tracked(), BuildOk)
        compiled, after = (self.D.dir / "build.log").read_text(), file_identity_queries.signature(pdf)
        self.assertIn("Run number 1 of rule 'pdflatex'", compiled)
        self.assertEqual(warm.up_to_date_target(compiled), "main.pdf")
        self.assertFalse(warm.vouched(compiled, "main", True, 0, False, before, after, NO_FILES))
        self.assertIsInstance(self.tracked(dpi=60), BuildOk)
        idle = (self.D.dir / "build.log").read_text()
        self.assertNotIn("Run number", idle)
        self.assertTrue(
            warm.vouched(idle, "main", True, 0, False, after, file_identity_queries.signature(pdf), NO_FILES)
        )

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_a_package_outside_the_tree_on_texinputs_rebuilds_when_it_changes(self):
        """A .sty found through TEXINPUTS outside the manuscript is compared by its stat: unchanged, the rebuild is
        skipped; rewritten (as a TeX update would), the rebuild runs and the PDF shows the new package."""
        texmf = Path(self.tmp.name) / "texmf"
        texmf.mkdir()
        sty = texmf / "limnpkg.sty"
        sty.write_text("\\newcommand{\\limnword}{ALPHA}\n", encoding="utf-8")
        self.edit("\\begin{document}", "\\usepackage{limnpkg}\n\\begin{document}")
        self.edit("WORD.", "WORD. \\limnword")
        with mock.patch.dict(os.environ, {"TEXINPUTS": str(texmf) + os.pathsep}):
            first = self.tracked()
            self.assertIsInstance(first, BuildOk)
            self.assertIsInstance(self.tracked(), BuildUnchanged)
            sty.write_text("\\newcommand{\\limnword}{OMEGA}\n", encoding="utf-8")
            res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("OMEGA", self.text_of(res))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "bibtex")
    def test_a_bib_file_only_bibtex_reads_rebuilds_when_it_changes(self):
        """A .bib under out/ is outside the fingerprint and absent from the .fls - only bibtex reads it. The build's
        .fdb_latexmk lists it, so an unchanged rebuild is skipped and an edited .bib rebuilds with the new entry."""
        out = self.main.parent / "out"
        out.mkdir()
        bib = out / "refs.bib"
        bib.write_text("@article{k,title={FIRSTTITLE},author={A},journal={J},year={2020}}\n", encoding="utf-8")
        self.edit("WORD.", "WORD. \\cite{k}\\bibliographystyle{plain}\\bibliography{out/refs}")
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        bib.write_text(bib.read_text().replace("FIRSTTITLE", "SECONDTITLE"), encoding="utf-8")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("secondtitle", self.text_of(res).lower())  # the plain style sets titles in sentence case

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "bibtex")
    def test_a_bib_file_that_is_gone_is_told_as_a_build_from_nothing_tells_it(self):
        """latexmk runs no BibTeX when a .bib is missing, and TeX reads the .bbl the last build left. The citation is
        an entry nobody has any more: the build says which file is missing, as one from nothing does."""
        bib = self.main.parent / "refs.bib"
        bib.write_text("@article{k,title={GONETITLE},author={A},journal={J},year={2020}}\n", encoding="utf-8")
        self.edit("WORD.", "WORD. \\cite{k}\\bibliographystyle{plain}\\bibliography{refs}")
        self.assertIsInstance(self.tracked(), BuildOk)
        bib.unlink()
        warm = self.tracked()
        self.assertIsInstance(warm, BuildOkWithErrors)
        self.assertNotIn("gonetitle", self.text_of(warm).lower())
        self.assertEqual([error["msg"] for error in warm.errors], ["I couldn't open database file refs.bib"])

    def producer_of(self, res) -> str:
        """The Producer pdfinfo reads from the PDF published with build outcome res."""
        info = subprocess.run(
            ["pdfinfo", str(self.D.dir / res.build / "main.pdf")], capture_output=True, text=True, check=True
        ).stdout
        return next((ln.split(":", 1)[1].strip() for ln in info.splitlines() if ln.startswith("Producer:")), "")

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "xelatex")
    def test_an_rc_that_switches_the_engine_goes_cold_and_builds_with_it(self):
        """(I1) A latexmkrc that appears with `$pdflatex = 'xelatex %O %S'` is nothing latexmk tracks: the build goes
        cold, so xelatex makes the published PDF (its Producer is xdvipdfmx), not the pdfTeX PDF left in the copy."""
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        self.assertIn("pdfTeX", self.producer_of(first))
        (self.main.parent / "latexmkrc").write_text("$pdflatex = 'xelatex %O %S';\n", encoding="utf-8")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertGreater(self.pdflatex_runs(), 0)
        self.assertIn("xdvipdfmx", self.producer_of(res))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext", "makeindex")
    def test_an_edited_makeindex_style_goes_cold_and_shows_the_new_index(self):
        """(I2) makeindex -s style.ist, set in the latexmkrc, reads a style latexmk does not track: an unchanged rebuild
        is skipped, and once style.ist changes the build goes cold and the index shows the new preamble."""
        folder = self.main.parent
        ist = folder / "style.ist"
        ist.write_text('preamble "\\\\begin{theindex}\\nIDXONE\\n"\n', encoding="utf-8")
        (folder / "latexmkrc").write_text("$makeindex = 'makeindex -s style.ist %O -o %D %S';\n", encoding="utf-8")
        self.edit("\\begin{document}", "\\usepackage{makeidx}\n\\makeindex\n\\begin{document}")
        self.edit("WORD.", "WORD\\index{alpha}\\index{beta}.\n\\printindex")
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        self.assertIn("IDXONE", self.text_of(first))
        self.assertIsInstance(self.tracked(), BuildUnchanged)
        ist.write_text(ist.read_text().replace("IDXONE", "IDXTWO"), encoding="utf-8")
        res = self.tracked()
        self.assertIsInstance(res, BuildOk)
        self.assertIn("IDXTWO", self.text_of(res))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_an_unchanged_rebuild_with_latexmk_runs_nothing(self):
        """The second build of the same manuscript is BuildUnchanged and never starts latexmk."""
        self.assertIsInstance(self.tracked(), BuildOk)
        with mock.patch.object(latex_build, "run_logged", side_effect=AssertionError("latexmk ran")):
            self.assertIsInstance(self.tracked(), BuildUnchanged)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_an_unchanged_manuscript_republishes_missing_build_artifacts(self):
        """A normal rebuild publishes both artifacts again if either is missing from the current pages, also when the
        warm build copy lost its SyncTeX too - latexmk does not track it and would call the copy up to date."""
        first = self.tracked()
        self.assertIsInstance(first, BuildOk)
        published = self.D.dir / first.build
        for name, warm_too in (("main.pdf", False), ("main.synctex.gz", False), ("main.synctex.gz", True)):
            with self.subTest(name=name, warm_too=warm_too):
                (published / name).unlink()
                if warm_too:
                    (self.D.out / name).unlink()
                rebuilt = self.tracked()
                self.assertIsInstance(rebuilt, BuildOk)
                self.assertNotEqual(rebuilt.build, published.name)
                published = self.D.dir / rebuilt.build
                self.assertEqual(document_store.cur_pages(self.D), published)
                self.assertTrue((published / "main.pdf").is_file())
                self.assertTrue((published / "main.synctex.gz").is_file())


if __name__ == "__main__":
    unittest.main()
