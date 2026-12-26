"""The manuscript build of limn.builds, driven by the document and settings it is given (coding rule R5).

The server-level build behaviour is pinned through server.py: the tracked build and the legacy page folder at the end
of this file (AsyncBuild, Legacy), build history in test_locate.py (Estimate), the "manuscript modified" badge in
test_meta.py (LightMeta), --git-pull in test_gitsync.py and the copy step in test_build_copy.py. The classes above
call the module directly, with no server, no run arguments and no "current document": it must not read them, and two
documents must be able to build at the same time, each into its own folders. latexmk and pdftoppm are small fakes on PATH, so no TeX installation is needed.

Run: uv run pytest -q src/limn/builds/tests/test_build.py
"""

import ast
import contextlib
import itertools
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import unicodedata
import unittest
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from unittest import mock

from hypothesis import example, given, strategies as st

from limn.builds import (
    assemble_builds,
    build_history_parse,
    build_history_store,
    build_inputs_queries,
    cold_recipe,
    document_store,
    figure as build_figure,
    figure_map as figmap,
    file_identity_queries,
    freshness_queries,
    latex_build,
    latex_errors_queries,
    latexmk_service,
    manuscript_copy_service,
    mapped_build,
    mark_store,
    mistake_parse,
    page_drawing_service,
    page_folder_store,
    page_publication_service,
    page_validity,
    pdf_document_service,
    published_maps,
    run as build_run,
    run_reads,
    source_list_queries,
    source_mtime_store,
    source_scan_queries,
    tex_log_parse,
)
from limn.builds.answer import (
    BUILD_FAILURES,
    build_failure_log,
    finished_build_body,
    rebuild_answer,
    rebuild_started_answer,
)
from limn.builds.contracts import PinBuildQueries
from limn.builds.figure_map import FigureMap, MapRejected
from limn.builds.published_maps import FIGMAP_NAME, MAP_CACHE_MAX, BuildMapCache
from limn.builds.queries import BuildQueries, document_build_queries, history_pdf
from limn.builds.values import (
    BuildAborted,
    BuildBusy,
    BuildFailed,
    BuildOk,
    BuildOkWithErrors,
    BuildSkipped,
    BuildStarted,
    CopyFailed,
    PagesNotRendered,
    ViewOnlyNoRebuild,
)
from limn.documents import reads as limn_meta
from limn.platform import files
from limn.platform.process import run_logged
from limn.runtime.documents import (
    NO_APART,
    ApartPaths,
    Doc,
    DrawnMemo,
    FreshnessMemo,
    GoodMemo,
    InputSetCache,
    MemoClock,
    RunPaths,
)
from limn.web.errors import HTTPError

from helpers import MINI_PDF, Base, GatedBuild, blank_png, figure_map, map_bytes, needs_tex, ps, req, set_config
from helpers_figure import BUILD1, b2_map, figure_doc, write_build
from helpers_folder_names import another_name
from helpers_odd_names import odd_names
from helpers_process import process_gone
from helpers_time import longer_limits

BUILD_PYS = tuple(
    Path(module.__file__)
    for module in (
        build_history_parse,
        build_history_store,
        build_inputs_queries,
        document_store,
        freshness_queries,
        mark_store,
        page_folder_store,
        published_maps,
        source_list_queries,
        source_mtime_store,
        source_scan_queries,
        cold_recipe,
        file_identity_queries,
        latex_build,
        latex_errors_queries,
        latexmk_service,
        manuscript_copy_service,
        mapped_build,
        page_drawing_service,
        page_publication_service,
        page_validity,
        pdf_document_service,
        run_reads,
        build_run,
    )
)
FILES_PY = Path(files.__file__)
SERVER_GLOBALS = {"C", "cur_doc", "using_doc", "DOCS", "LEGACY_DOC", "BUILD_STATE", "BUILD_LOCK"}

# latexmk stand-in: marks its document as started, waits until the other document's latexmk has started too
# (so the two compiles provably overlap), then writes the PDF (the .tex content, so each document's PDF differs),
# the SyncTeX file and an empty log. If the other build never shows up, it exits without a PDF - the build fails.
FAKE_LATEXMK = """#!/bin/sh
for a; do main=$a; done
stem=${main%.tex}
touch "$LIMN_TEST_RENDEZVOUS/$stem"
i=0
while [ "$(ls "$LIMN_TEST_RENDEZVOUS" | wc -l)" -lt 2 ]; do
  i=$((i + 1))
  [ "$i" -gt 200 ] && exit 1
  sleep 0.05
done
cp "$main" "$stem.pdf"
printf 'synctex' > "$stem.synctex.gz"
: > "$stem.log"
"""

# pdftoppm stand-in (pdftoppm -r DPI -f N -l N -singlefile PDF): a 2x1 PPM of the page on stdout.
FAKE_PDFTOPPM = """#!/bin/sh
printf 'P6\\n2 1\\n255\\n\\377\\377\\377\\0\\0\\0'
"""
# pdfinfo stand-in: every PDF has one page.
FAKE_PDFINFO = """#!/bin/sh
echo "Pages:          1"
"""


@dataclass
class PlainDoc:
    """A document as the build sees it (the BuildDoc protocol), with every path given - nothing global. LaTeX by
    default; a view-only PDF sets builds_from_source=False and watches_files=True, as limn.runtime.documents.Doc answers for
    kind "pdf"; a Markdown document sets builds_from_source=False and renders_in_browser=True, as it answers for kind
    "markdown"."""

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
    renders_in_browser: bool = False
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
    def rebuildable(self) -> bool:
        """Rebuilt on request: here exactly a document built from source (no figure document has a build command)."""
        return self.builds_from_source

    @property
    def main_rel(self) -> Path:
        """The main .tex relative to the build root."""
        return self.main.relative_to(self.src)

    @property
    def registered_main(self) -> Path:
        """main as it was given."""
        return self.main

    @property
    def registered_manuscript(self) -> Path:
        """The build root stands for the whole manuscript here."""
        return self.src

    @property
    def out(self) -> Path:
        """latexmk runs next to the main .tex inside the copy."""
        return self.build / self.main_rel.parent

    @property
    def pdf_name(self) -> str:
        """The PDF copy's name in a page directory."""
        return self.main.stem + ".pdf"


class NoServerState(unittest.TestCase):
    """The build modules must not reach the server's run arguments or a "current document" (coding rule R5)."""

    def test_reads_no_server_global(self):
        """No name the server keeps as hidden state (C, cur_doc(), the document list, the legacy lock/state) appears."""
        for path in (*BUILD_PYS, FILES_PY):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            self.assertEqual(names & SERVER_GLOBALS, set(), path.name)

    def test_never_imports_the_server(self):
        """The server is the composition root; the build depends on nothing above it."""
        for path in (*BUILD_PYS, FILES_PY):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            self.assertFalse({m for m in modules if m == "limn.server" or m.startswith("server")}, path.name)

    def test_source_has_no_config_or_current_document_reference(self):
        """The plain-text proof of rule R5 (docs/handbook/code-style-roadmap.md §R5): no `C.` and no `cur_doc(`."""
        for path in BUILD_PYS:
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("C.", source, path.name)
            self.assertNotIn("cur_doc(", source, path.name)

    def test_importing_build_view_does_not_load_http_adapters(self):
        """The cross-capability read contract must not initialize route or HTTP modules."""
        code = (
            "import sys; from limn.builds.contracts import PinBuildQueries; "
            "print(sorted(n for n in sys.modules if n in {'limn.builds.http', 'limn.builds.routes'}))"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "[]"), result.stderr)

    def test_assembler_returns_the_public_build_subsystem(self):
        """Composition receives reads, commands, routes, and the startup operation as one subsystem."""
        subsystem = assemble_builds(lambda: None, lambda: {}, lambda: [], lambda: "now")

        self.assertIsInstance(subsystem.pins, PinBuildQueries)
        self.assertIs(subsystem.startup.__self__, subsystem.commands)
        self.assertEqual(subsystem.routes.post_documents[0].path, "/api/rebuild")


class DocumentMemoOwnership(unittest.TestCase):
    """A document owns its source-mtime memo and lock even when seeded with a caller's list."""

    def test_seeded_memo_is_not_shared_between_documents(self):
        """Changing one document's injected memo cannot change another document or the caller's seed."""
        paths = RunPaths(Path("manuscript"), Path("manuscript/main.tex"), Path("state"))
        seed = ["manuscript", 1.0, 2.0]
        a = Doc("a", "A", mcache=seed, paths=paths)
        b = Doc("b", "B", mcache=seed, paths=paths)
        a.mcache[1] = 3.0
        self.assertEqual((b.mcache, seed), (["manuscript", 1.0, 2.0], ["manuscript", 1.0, 2.0]))
        self.assertIsNot(a.mcache_lock, b.mcache_lock)


def latex_errors(lines):
    """The errors in a TeX log's lines, in a build that knows no manuscript file and no file TeX read."""
    return mistake_parse.mistakes(tex_log_parse.tex_errors(lines, lambda name: False), mistake_parse.Manuscript({}))


class LatexErrors(unittest.TestCase):
    """The lines of a TeX log become the error list the viewer's error panel shows."""

    def test_error_line_and_its_line_number(self):
        """Each '! ' line is an error; the first following 'l.<n>' is its line, and what stands there names an unknown command."""
        log = "noise\n! Undefined control sequence.\nl.12 \\foo\n! Missing $ inserted.\nnothing here"
        self.assertEqual(
            latex_errors(log.splitlines()),
            [{"line": 12, "msg": "Undefined control sequence. \\foo"}, {"line": None, "msg": "Missing $ inserted."}],
        )

    def test_at_most_five_errors(self):
        """A runaway log is cut to five errors."""
        self.assertEqual(len(latex_errors(["! e"] * 9)), 5)

    def test_the_fifth_error_has_its_line_number_and_ends_the_reading(self):
        """The fifth error's own line is read, and nothing after it: a runaway log goes on for GB."""
        log = iter(["! e", "l.3 x"] * 5 + ["never read", "not even asked for"])
        self.assertEqual(latex_errors(log), [{"line": 3, "msg": "e"}] * 5)
        self.assertEqual(next(log), "not even asked for")

    def test_the_line_number_belongs_to_the_error_right_before_it(self):
        """TeX prints 'l.<n>' within a few lines of its error; one much further on is ordinary text."""
        for between, line in ((38, 5), (39, None)):
            log = ["! e", *[""] * between, "l.5 x"]
            self.assertEqual(latex_errors(log), [{"line": line, "msg": "e"}])

    def test_ordinary_lines_of_a_log_are_not_handed_over_one_by_one(self):
        """A manuscript stuck in a printing loop leaves tens of millions of lines without an error, which the build has to
        get past after its time limit: only an error's lines are decoded and looked at."""
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "main.log"
            log.write_text("printed\n" * 5000 + "! e\nl.5 x\n" + "printed\n" * 5000, encoding="utf-8")
            self.assertEqual(list(latex_errors_queries.error_lines(log)), ["! e\n", "l.5 x\n"] + ["printed\n"] * 39)

    @given(
        st.lists(st.sampled_from([["! e"], ["l.7 x"], [""] * 25, [" ! no"], ["x! no"], ["é"], ["z" * 1024 + "! no"]])),
        st.integers(1, 9),
        st.booleans(),
    )
    @example([["! e"], [""] * 25, ["! e"], [""] * 25, ["l.7 x"]], 9, True)
    def test_no_error_of_a_log_is_passed_over(self, parts, block, ended):
        """The errors found in a log's file are those of all its lines, wherever a block of the search ends."""
        lines = [line for part in parts for line in part]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(latex_errors_queries, "LOG_BLOCK", block):
            log = Path(tmp) / "main.log"
            log.write_text("\n".join(lines) + "\n" * ended, encoding="utf-8")
            self.assertEqual(
                latex_errors(latex_errors_queries.error_lines(log)),
                latex_errors(lines),
            )


class CompileTimeout(unittest.TestCase):
    """run_logged's timeout: the group is killed and the build ends, whatever outlives it."""

    @staticmethod
    def stop(pidfile: Path) -> None:
        """Kill the grandchild named in pidfile if it is still there (test cleanup)."""
        with contextlib.suppress(OSError, ValueError):
            os.kill(int(pidfile.read_text()), 9)

    def test_a_process_that_left_the_group_does_not_hold_a_timed_out_build(self):
        """A grandchild in its own session keeps the output pipe open after the group is killed: the build still ends
        soon after its timeout, as a timeout."""
        with tempfile.TemporaryDirectory() as folder:
            pidfile = Path(folder) / "pid"
            code = (
                "import subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)\n"
                "open(%r, 'w').write(str(c.pid)); time.sleep(30)\n" % str(pidfile)
            )
            started = time.monotonic()
            try:
                rc, out, timed_out = run_logged([sys.executable, "-c", code], Path(folder), 1)
            finally:
                self.stop(pidfile)  # while the folder, and the pid in it, still exist
            self.assertLess(time.monotonic() - started, 15)
            self.assertEqual((rc, timed_out), (None, True))
            self.assertIn("시간 초과", out)

    def test_a_command_out_of_time_can_say_where_it_stood(self):
        """TeX names the line it is at, and writes the errors it still held, when it is interrupted and not when it is
        killed: the interrupt comes first, and what the command says to it is in the output, above the limit's line."""
        code = (
            "import time\ntry:\n    print('started', flush=True)\n    time.sleep(600)\n"
            "except KeyboardInterrupt:\n    print('stood at line 11')\n"
        )
        for limit in longer_limits(1):
            # Its answer is waited for as long as a machine that stands still needs; the answer ends the wait.
            with mock.patch("limn.platform.process.INTERRUPT_S", 30):
                rc, out, timed_out = run_logged([sys.executable, "-c", code], Path.cwd(), limit)
            self.assertEqual((rc, timed_out), (None, True))
            if out.startswith("started\n"):
                break
        self.assertEqual(out.splitlines()[:2], ["started", "stood at line 11"])
        self.assertIn("시간 초과 %d초" % limit, out.splitlines()[-1])

    def test_a_command_that_does_not_heed_the_interrupt_is_killed(self):
        """The interrupt is a courtesy: whatever ignores it ends soon after its time all the same."""
        code = "import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\ntime.sleep(60)\n"
        started = time.monotonic()
        rc, _out, timed_out = run_logged([sys.executable, "-c", code], Path.cwd(), 1)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual((rc, timed_out), (None, True))


class LeftBehind(unittest.TestCase):
    """run_logged's end of a command that started something and did not wait for it: the command's own end counts."""

    def run_leaving(self, how: str) -> tuple[tuple[int | None, str, bool], float, int]:
        """Run a program that prints, starts a sleeper with the Popen arguments `how` and ends with 3: run_logged's
        answer, the seconds it took and the sleeper's pid (killed when the test ends)."""
        with tempfile.TemporaryDirectory() as folder, mock.patch("limn.platform.process.DRAIN_S", 0.5):
            pidfile = Path(folder) / "pid"
            code = (
                "import subprocess, sys\nprint('drawn', flush=True)\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']%s)\n"
                "open(%r, 'w').write(str(c.pid)); sys.exit(3)\n" % (how, str(pidfile))
            )
            started = time.monotonic()
            got = run_logged([sys.executable, "-c", code], Path(folder), 8)
            took = time.monotonic() - started
            pid = int(pidfile.read_text())
        self.addCleanup(self.kill, pid)
        return got, took, pid

    @staticmethod
    def kill(pid: int) -> None:
        """Kill pid if it is still there."""
        with contextlib.suppress(OSError):
            os.kill(pid, 9)

    @staticmethod
    def ended(pid: int) -> bool:
        """Whether pid ends within five seconds; a zombie that waits for its new parent counts as ended."""
        for _ in range(50):
            asked = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
            )  # ps fails when there is no such process
            state = asked.stdout
            if not state.strip() or state.strip().startswith("Z"):
                return True
            time.sleep(0.1)
        return False

    def test_a_process_left_with_the_output_open_does_not_make_a_finished_command_time_out(self):
        """A preview server started for the drawing and forgotten keeps the pipe open: the command still ends with its
        own exit status, soon after it ended, and the forgotten process ends too."""
        (rc, out, timed_out), took, pid = self.run_leaving("")
        self.assertEqual((rc, timed_out), (3, False))
        self.assertTrue(out.startswith("drawn\n"))
        self.assertLess(took, 7)
        self.assertTrue(self.ended(pid))

    def test_a_silent_process_left_behind_ends_with_the_command(self):
        """One that let go of the output holds nothing up, but one more of them would stay after every build."""
        (rc, out, timed_out), _took, pid = self.run_leaving(", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL")
        self.assertEqual((rc, out, timed_out), (3, "drawn\n", False))
        self.assertTrue(self.ended(pid))

    def test_a_process_in_a_session_of_its_own_does_not_hold_the_answer(self):
        """It is out of the group's reach and goes on, but the command's answer does not wait for it."""
        (rc, _out, timed_out), took, _pid = self.run_leaving(", start_new_session=True")
        self.assertEqual((rc, timed_out), (3, False))
        self.assertLess(took, 7)

    def test_a_command_that_ended_just_before_its_time_did_end(self):
        """The time limit falls into the seconds in which the rest of the output is read: the command was in time."""
        with mock.patch("limn.platform.process.DRAIN_S", 30):
            started = time.monotonic()
            code = "import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)'])\n"
            rc, _out, timed_out = run_logged([sys.executable, "-c", code], Path.cwd(), 2)
        self.assertEqual((rc, timed_out), (0, False))
        self.assertLess(time.monotonic() - started, 10)


def peak_mb(work) -> tuple[object, float]:
    """What work() returns and the most memory, in MiB, this process's Python objects took while it ran."""
    tracemalloc.start()
    try:
        return work(), tracemalloc.get_traced_memory()[1] / 2**20
    finally:
        tracemalloc.stop()


class RunawayOutput(unittest.TestCase):
    """A manuscript stuck in a printing loop writes many MB a second until the build's time runs out, to latexmk's output
    and to TeX's log alike. The server, which serves every document, must not hold all of it."""

    def setUp(self):
        """A folder for the commands."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def run_code(self, code: str, timeout: int) -> tuple[tuple[int | None, str, bool], float]:
        """run_logged's answer for a Python program, and the memory it took."""
        return peak_mb(lambda: run_logged([sys.executable, "-c", code], self.folder, timeout))

    def test_the_two_ends_of_a_long_output_are_kept(self):
        """Of 64 MB the first lines (the first errors) and the last lines (latexmk's own words) are kept, a line between
        them says that the middle is gone, and the exit status stands."""
        code = (
            "import sys\nprint('! first error')\nfor _ in range(1024): sys.stdout.write(('x' * 63 + '\\n') * 1024)\n"
            "print('last words')\nsys.exit(12)\n"
        )
        (rc, out, timed_out), peak = self.run_code(code, 60)
        self.assertEqual((rc, timed_out), (12, False))
        self.assertTrue(out.startswith("! first error\nxxx"))
        self.assertTrue(out.endswith("xxx\nlast words\n"))
        self.assertIn("줄였습니다", out)
        self.assertLess(peak, 64)

    def test_an_endless_output_ends_with_the_time_limit(self):
        """A command that never stops printing is stopped at the time limit, its first lines kept."""
        code = "print('! first error', flush=True)\nwhile True: print('x' * 63)\n"
        (rc, out, timed_out), peak = self.run_code(code, 2)
        self.assertEqual((rc, timed_out), (None, True))
        self.assertTrue(out.startswith("! first error\n"))
        self.assertIn("시간 초과 2초", out.splitlines()[-1])
        self.assertLess(peak, 64)

    def test_output_up_to_the_limit_is_kept_whole(self):
        """The output of an ordinary build, line ends of other systems read as line feeds, has nothing cut."""
        code = "import sys\nsys.stdout.buffer.write(('가나다' * 9 + '\\r\\n').encode() * 20000)\n"
        (rc, out, _), _ = self.run_code(code, 60)
        self.assertEqual((rc, out), (0, ("가나다" * 9 + "\n") * 20000))

    def test_no_character_of_an_output_kept_whole_is_broken(self):
        """Where the first half of what is kept ends in the middle of a character, nothing is dropped, so it reads whole."""
        for lead in range(3):
            code = "import sys\nsys.stdout.buffer.write(b'x' * %d + '가'.encode() * 1500000)\n" % lead
            (_, out, _), _ = self.run_code(code, 60)
            self.assertTrue(out == "x" * lead + "가" * 1500000, lead)

    def build_with_log(self, script: str) -> tuple[object, float]:
        """compile_tex's outcome when latexmk fails after the shell script `script` has written main.log, and the memory
        it took."""
        main = self.folder / "ms" / "main.tex"
        main.parent.mkdir()
        main.write_text("x", encoding="utf-8")
        fake = self.folder / "bin" / "latexmk"
        fake.parent.mkdir()
        fake.write_text("#!/bin/sh\n" + script + "\nexit 12\n", encoding="utf-8")
        fake.chmod(0o755)
        D = PlainDoc(src=main.parent, main=main, dir=self.folder / "state" / "docs" / "a")
        cfg = document_store.BuildConfig(state=self.folder / "state", dpi=150, timeout=30)
        path = str(fake.parent) + os.pathsep + os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, {"PATH": path}):
            return peak_mb(lambda: latex_build.compile_tex(D, cfg, None))

    def test_the_first_errors_of_a_runaway_log_are_reported(self):
        """TeX's log of such a run is as long: the build reports the errors at its start without holding all of it."""
        res, peak = self.build_with_log(
            "printf '! Undefined control sequence.\\nl.4 \\\\x\\n' > main.log\n"
            "dd if=/dev/zero of=main.log bs=1048576 seek=99 count=1 conv=notrunc 2> /dev/null"
        )
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(res.errors, [{"line": 4, "msg": "Undefined control sequence. \\x"}])
        self.assertLess(peak, 64)

    def test_an_error_anywhere_in_a_long_log_is_reported(self):
        """The first errors of a long log may stand far from both of its ends: a build that lost them would pass for one
        without errors. Text inside a line is no error, however long the line is."""
        log = self.folder / "log"
        filler = ("x" * 78 + "\n") * 70000
        inside = "".join("x" * n + "! not at the start of a line\n" for n in (1, 512, 1024, 4096, 65536))
        log.write_text(filler + inside + "! Missing $ inserted.\n<inserted text>\nl.7 a_b\n" + filler, encoding="utf-8")
        res, _ = self.build_with_log("cp '%s' main.log" % log)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(res.errors, [{"line": 7, "msg": "Missing $ inserted."}])


class ToolsEndWithTheServer(unittest.TestCase):
    """latexmk and a figure's build command lead their own process group, which neither Ctrl+C nor a closed terminal
    reaches. Left behind, one stuck in an endless loop runs on without the time limit, which was the server's to keep."""

    def setUp(self):
        """A manuscript, and a latexmk that notes its pid and then takes a minute."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.pid = self.folder / "pid"
        (self.folder / "ms").mkdir()
        (self.folder / "ms" / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
        fake = self.folder / "bin" / "latexmk"
        fake.parent.mkdir()
        fake.write_text("#!/bin/sh\necho $$ > '%s'\nexec sleep 60\n" % self.pid, encoding="utf-8")
        fake.chmod(0o755)
        self.env = dict(os.environ, PATH=str(fake.parent) + os.pathsep + os.environ.get("PATH", ""))

    def tool_of(self, code: str, *args: str) -> tuple[subprocess.Popen[bytes], int]:
        """A Python program running code, and the pid of the tool it started."""
        self.pid.unlink(missing_ok=True)
        log = (self.folder / "log").open("wb")
        self.addCleanup(log.close)
        program = subprocess.Popen(
            [sys.executable, "-c", code, *args], stdin=subprocess.PIPE, stdout=log, stderr=log, env=self.env
        )
        self.addCleanup(program.wait, 10)
        self.addCleanup(program.kill)
        self.addCleanup(program.stdin.close)
        deadline = time.monotonic() + 30
        while not (self.pid.exists() and self.pid.read_text().endswith("\n")):
            self.assertIsNone(program.poll(), (self.folder / "log").read_text())
            self.assertLess(time.monotonic(), deadline, "the tool did not start")
            time.sleep(0.02)
        tool = int(self.pid.read_text())
        self.addCleanup(lambda: process_gone(tool, 0.1) or os.kill(tool, signal.SIGKILL))
        return program, tool

    def startup_tools_end(self, before: str) -> None:
        """Assert that the tool of a startup build ends with a server that ran `before` first, however the server is told
        to stop - and that it stops as it always did: by the signal, or by Ctrl+C's error."""
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = str(free.getsockname()[1])
        args = ["--manuscript", str(self.folder / "ms"), "--state-dir", str(self.folder / "state"), "--port", port]
        for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(name.name):
                server, tool = self.tool_of(before + "from limn.server import main; main()", *args)
                server.send_signal(name)
                self.assertEqual(server.wait(20), -name)
                self.assertTrue(process_gone(tool), "the tool outlived the server")

    def test_the_tool_of_a_startup_build_ends_with_the_server(self):
        """The startup build runs in the main thread, which is the one that answers the signal."""
        self.startup_tools_end("")

    def test_the_copy_of_the_manuscript_ends_with_the_server(self):
        """Stopped while rsync copies a manuscript with gigabytes beside it, the server takes rsync with it. Left behind,
        it wrote the old manuscript into the build folder under the hands of the next server."""
        (self.folder / "bin" / "latexmk").rename(self.folder / "bin" / "rsync")
        self.startup_tools_end("")

    def test_the_tool_of_a_build_in_the_background_ends_with_the_server(self):
        """A build someone asked for runs in a thread that ends with the program, wherever it is."""
        server, tool = self.tool_of(
            "import sys, threading\nfrom pathlib import Path\nfrom limn.platform.process import run_logged\n"
            "build = threading.Thread(target=run_logged, args=(['latexmk'], Path(sys.argv[1]), 60), daemon=True)\n"
            "build.start(); sys.stdin.read()",
            str(self.folder),
        )
        server.stdin.close()
        self.assertEqual(server.wait(20), 0)
        self.assertTrue(process_gone(tool), "the tool outlived the server")

    # A Popen that returns a second after the tool started, as it does on a machine that is short of processors.
    SLOW_START = (
        "import subprocess, time\n"
        "class Slow(subprocess.Popen):\n"
        "    def __init__(self, cmd, **options):\n"
        "        super().__init__(cmd, **options)\n"
        "        time.sleep(1 if cmd[0] == 'latexmk' else 0)\n"
        "subprocess.Popen = Slow\n"
    )

    def test_a_tool_that_is_just_starting_ends_with_the_server(self):
        """The signal can come when the tool runs and the server has not yet heard from Popen that it does."""
        self.startup_tools_end(self.SLOW_START)

    def test_a_tool_that_is_just_starting_in_the_background_ends_with_the_server(self):
        """So can the end of the program, which does not wait for the thread that starts the tool."""
        server, tool = self.tool_of(
            self.SLOW_START + "import sys, threading\nfrom pathlib import Path\n"
            "from limn.platform.process import run_logged\n"
            "build = threading.Thread(target=run_logged, args=(['latexmk'], Path(sys.argv[1]), 60), daemon=True)\n"
            "build.start(); sys.stdin.read()",
            str(self.folder),
        )
        server.stdin.close()
        self.assertEqual(server.wait(20), 0)
        self.assertTrue(process_gone(tool), "the tool outlived the server")

    def test_no_tool_starts_once_the_server_ends(self):
        """A build that gets to its tool while the program is on its way out does not leave one behind."""
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import atexit, sys, threading, time\nfrom pathlib import Path\nending = threading.Event()\n"
                "atexit.register(lambda: (ending.set(), time.sleep(1)))\n"  # runs after what limn registers below
                "from limn.platform.process import run_logged\n"
                "def build():\n    ending.wait(); run_logged(['latexmk'], Path(sys.argv[1]), 60)\n"
                "threading.Thread(target=build, daemon=True).start()",
                str(self.folder),
            ],
            env=self.env,
            timeout=30,
            check=True,
        )
        if self.pid.exists():
            os.kill(int(self.pid.read_text()), signal.SIGKILL)
            self.fail("a tool started after the server had ended the others")


class TwoDocumentsAtOnce(unittest.TestCase):
    """Two documents build concurrently from their own arguments and never touch each other's folders."""

    def setUp(self):
        """Two manuscripts in one repository, fake latexmk/pdftoppm on PATH, and a rendezvous folder for the fakes."""
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state = root / "state"
        repo = root / "repo"
        (repo / "a").mkdir(parents=True)
        (repo / "b").mkdir()
        self.docs = {}
        for key in ("a", "b"):
            main = repo / key / (key + ".tex")
            main.write_text(
                "\\documentclass{article}\\begin{document}%s\\end{document}\n" % key.upper(), encoding="utf-8"
            )
            self.docs[key] = PlainDoc(src=repo / key, main=main, dir=self.state / "docs" / key)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        for name, text in (("latexmk", FAKE_LATEXMK), ("pdftoppm", FAKE_PDFTOPPM), ("pdfinfo", FAKE_PDFINFO)):
            (bin_dir / name).write_text(text, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        (root / "rendezvous").mkdir()
        env = mock.patch.dict(
            os.environ,
            {
                "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "LIMN_TEST_RENDEZVOUS": str(root / "rendezvous"),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def start(self, D: PlainDoc, cfg: document_store.BuildConfig) -> BuildStarted | BuildBusy:
        """Start D's tracked LaTeX build on a background thread, the way POST /api/rebuild?async=1 does."""

        def tracked():
            """The tracked build of exactly D - no thread-local document involved."""
            return build_run.run_tracked(
                D, cfg.state, lambda: latex_build.compile_tex(D, cfg, None), "2026-09-26 10:00:00", build_failure_log
            )

        return build_run.build_in_background(D, tracked, "2026-09-26 10:00:00", build_failure_log)

    def test_failed_thread_start_releases_lock_and_finishes_build(self):
        """A thread that cannot start leaves a failed build and releases the document for another attempt."""
        D = self.docs["a"]
        cfg = document_store.BuildConfig(state=self.state, dpi=150, timeout=30)
        D.dir.mkdir(parents=True)
        with (
            mock.patch.object(build_run.threading.Thread, "start", side_effect=RuntimeError("can't start")),
            self.assertRaisesRegex(RuntimeError, "can't start"),
        ):
            self.start(D, cfg)
        self.assertFalse(D.lock.locked())
        state = document_store.state_snapshot(D)
        self.assertEqual((state["state"], state["seq"]), ("fail", 1))
        self.assertEqual(build_history_store.load_builds(D)["last"]["state"], "fail")

    def test_failed_running_state_update_releases_lock(self):
        """A partial running-state update cannot leave the document busy or apparently building."""
        D = self.docs["a"]
        cfg = document_store.BuildConfig(state=self.state, dpi=150, timeout=30)

        def fail_after_update(doc, **kw):
            """Simulate a state update that writes running before its caller sees failure."""
            with doc.bstate_lock:
                doc.bstate.update(kw)
            raise OSError("state update failed")

        with (
            mock.patch.object(document_store, "state_update", side_effect=fail_after_update),
            self.assertRaisesRegex(OSError, "state update failed"),
        ):
            self.start(D, cfg)
        self.assertFalse(D.lock.locked())
        self.assertEqual(document_store.state_snapshot(D)["state"], "fail")

    def test_failed_start_recording_releases_lock_and_marks_failure(self):
        """A failed history write during thread-start recovery still clears running and releases the lock."""
        D = self.docs["a"]
        cfg = document_store.BuildConfig(state=self.state, dpi=150, timeout=30)
        with (
            mock.patch.object(build_run.threading.Thread, "start", side_effect=RuntimeError("can't start")),
            mock.patch.object(build_run, "finish_build", side_effect=OSError("history failed")),
            self.assertRaisesRegex(OSError, "history failed"),
        ):
            self.start(D, cfg)
        self.assertFalse(D.lock.locked())
        self.assertEqual(document_store.state_snapshot(D)["state"], "fail")

    def test_failed_worker_recording_clears_running_and_releases_lock(self):
        """A worker error followed by failed history recording still ends its build and reports the recording error."""
        D = self.docs["a"]
        worker_done = threading.Event()
        errors = []

        def capture_error(args):
            """Record the background thread's uncaught error without hiding it from the test."""
            errors.append(args.exc_value)
            worker_done.set()

        with (
            mock.patch.object(build_run, "finish_build", side_effect=OSError("history failed")),
            mock.patch.object(threading, "excepthook", side_effect=capture_error),
        ):
            started = build_run.build_in_background(
                D, mock.Mock(side_effect=RuntimeError("build failed")), "t0", build_failure_log
            )
            self.assertEqual(started, BuildStarted())
            self.assertTrue(worker_done.wait(2), "worker did not report its error")
        self.assertIsInstance(errors[0], OSError)
        self.assertEqual(str(errors[0]), "history failed")
        self.assertFalse(D.lock.locked())
        self.assertEqual(document_store.state_snapshot(D)["state"], "fail")

    def test_both_build_at_once_into_their_own_folders(self):
        """Both compiles overlap (the fakes wait for each other), both succeed, and each result stays with its document."""
        cfg = document_store.BuildConfig(state=self.state, dpi=150, timeout=30)
        a, b = self.docs["a"], self.docs["b"]
        self.assertEqual(self.start(a, cfg), BuildStarted())
        self.assertEqual(self.start(b, cfg), BuildStarted())
        self.assertEqual(self.start(a, cfg), BuildBusy())  # one build at a time per document
        deadline = time.monotonic() + 30
        while (a.lock.locked() or b.lock.locked()) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(a.lock.locked() or b.lock.locked(), "builds did not finish")
        for key, D in self.docs.items():
            with self.subTest(doc=key):
                snap = document_store.state_snapshot(D)
                self.assertEqual(snap["state"], "ok", snap.get("log_tail"))
                self.assertEqual(snap["seq"], 1)
                pages = document_store.cur_pages(D)
                self.assertEqual(pages.parent, D.dir)
                self.assertEqual(
                    document_store.cur_pdf(D).read_bytes(), D.main.read_bytes()
                )  # its own PDF, not the other's
                history = build_history_store.load_builds(D)
                self.assertEqual(list(history["by"]), [pages.name])
                self.assertEqual(
                    history["by"][pages.name]["src_hash"], source_scan_queries.doc_fingerprint(D, self.state)
                )
                self.assertEqual(sorted(p.name for p in D.build.iterdir() if p.suffix == ".tex"), [key + ".tex"])
        self.assertNotEqual(
            build_history_store.load_builds(a)["by"][document_store.cur_pages(a).name]["src_hash"],
            build_history_store.load_builds(b)["by"][document_store.cur_pages(b).name]["src_hash"],
        )

    def test_source_mtime_cache_lock_is_owned_by_each_document(self):
        """A busy document's memo does not block another document's source scan."""
        a, b = self.docs["a"], self.docs["b"]
        completed = threading.Event()

        def read_other_document() -> None:
            """Measure b's source while a's memo is unavailable to the caller."""
            source_mtime_store.src_mtime(b, self.state, force=True)
            completed.set()

        with a.mcache_lock:
            worker = threading.Thread(target=read_other_document)
            worker.start()
            try:
                self.assertTrue(completed.wait(2), "another document's source scan was blocked")
            finally:
                worker.join(2)
        self.assertFalse(worker.is_alive())


# When the hang stand-in's child `sleep` would end on its own. The timeout test must come back well before that, which
# it does only if the timeout killed the whole process group and not just the shell that latexmk stands for.
HANG_STAND_IN_ENDS = 120

# latexmk stand-in whose behaviour LIMN_TEST_LATEXMK picks: ok (PDF, SyncTeX, clean log), errors (the same with a
# '! ' line in the log), nopdf (output only), nosynctex (a PDF without SyncTeX) or hang (a child `sleep` that outlasts
# HANG_STAND_IN_ENDS, so only a timeout that kills the whole process group ends the run sooner). stuck hangs, silent or
# (LIMN_TEST_FLOOD) printing without end, only while the manuscript holds the word STUCK, and slow takes LIMN_TEST_SLOW
# seconds, printing a line every tenth of one when LIMN_TEST_SAYS is set; both count their runs in $LIMN_TEST_RUNS.
MODAL_LATEXMK = """#!/bin/sh
for a; do main=$a; done
stem=${main%.tex}
echo "latexmk ran $stem"
case "$LIMN_TEST_LATEXMK" in
  hang) sleep @HANG@ ;;
  stuck|slow) echo run >> "$LIMN_TEST_RUNS" ;;
  nopdf) exit 12 ;;
  nosynctex) cp "$main" "$stem.pdf" ;;
  errors) cp "$main" "$stem.pdf"; printf 'synctex' > "$stem.synctex.gz"
          printf '! Undefined control sequence.\\nl.3 \\\\foo\\n' > "$stem.log" ;;
  *) cp "$main" "$stem.pdf"; printf 'synctex' > "$stem.synctex.gz"; : > "$stem.log" ;;
esac
if [ "$LIMN_TEST_LATEXMK" = stuck ] && grep -q STUCK "$main"; then
  if [ -n "$LIMN_TEST_FLOOD" ]; then exec yes "Overfull and overfull again, without an end in sight"; fi
  sleep @HANG@
fi
if [ "$LIMN_TEST_LATEXMK" = slow ]; then
  for tenth in $(seq "$LIMN_TEST_SLOW"); do sleep 0.1; [ -n "$LIMN_TEST_SAYS" ] && echo "[$tenth]"; done
fi
case "$LIMN_TEST_LATEXMK" in
  stuck|slow) cp "$main" "$stem.pdf"; printf 'synctex' > "$stem.synctex.gz"; : > "$stem.log" ;;
esac
""".replace("@HANG@", str(HANG_STAND_IN_ENDS))

# pdftoppm stand-in that fails when LIMN_TEST_PDFTOPPM is "fail", else writes one page's PPM on stdout.
MODAL_PDFTOPPM = """#!/bin/sh
[ "$LIMN_TEST_PDFTOPPM" = fail ] && { echo "Syntax Error: stand-in" >&2; exit 1; }
printf 'P6\\n2 1\\n255\\n\\377\\377\\377\\0\\0\\0'
"""


# The latexmk limit every Outcomes test but the timeout one runs under. It guards against a hang and measures nothing:
# the stand-ins usually finish in milliseconds, which leaves wide headroom for a busy machine, where the one second it
# replaces was used up by ordinary load (#532).
GENEROUS_TIMEOUT = 60

# The limit of the timeout test. Its stand-in outlasts it by far, so the limit always fires first; nothing depends on
# the stand-in finishing, or even printing, inside it.
HANG_TIMEOUT = 1


class Outcomes(unittest.TestCase):
    """Every way a build ends is a value of its own type (docs/handbook/build-sync.md §빌드 결과), made by the module
    with fake latexmk/pdftoppm on PATH and no server. The latexmk limit is GENEROUS_TIMEOUT, a hang guard that a
    merely slow stand-in does not reach; only the one test about the timeout shortens it."""

    def setUp(self):
        """One LaTeX document, one view-only PDF document and the modal fakes on PATH."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = root / "state"
        src = root / "ms"
        src.mkdir()
        main = src / "main.tex"
        main.write_text("\\documentclass{article}\\begin{document}A\\end{document}\n", encoding="utf-8")
        self.D = PlainDoc(src=src, main=main, dir=self.state / "docs" / "ms")
        pdf = src / "review.pdf"
        pdf.write_bytes(b"%PDF-1.4 review")
        self.P = PlainDoc(
            src=src, main=pdf, dir=self.state / "docs" / "rv", builds_from_source=False, watches_files=True
        )
        self.cfg = document_store.BuildConfig(state=self.state, dpi=72, timeout=GENEROUS_TIMEOUT)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        for name, text in (("latexmk", MODAL_LATEXMK), ("pdftoppm", MODAL_PDFTOPPM), ("pdfinfo", FAKE_PDFINFO)):
            (bin_dir / name).write_text(text, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.env = {"PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", "")}

    def compile(self, latexmk: str = "ok", pdftoppm: str = "ok", pull=None, timeout: int | None = None):
        """compile_tex of the LaTeX document with the fakes in the given modes, under the fixture's limit unless
        `timeout` is given."""
        cfg = self.cfg if timeout is None else replace(self.cfg, timeout=timeout)
        env = dict(self.env, LIMN_TEST_LATEXMK=latexmk, LIMN_TEST_PDFTOPPM=pdftoppm)
        with mock.patch.dict(os.environ, env):
            return latex_build.compile_tex(self.D, cfg, pull)

    def test_ok_when_a_fresh_pdf_and_synctex_come_out(self):
        """A clean build is BuildOk naming its new page directory, which pages.cur now points at."""
        res = self.compile()
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(res.build, document_store.cur_pages(self.D).name)
        self.assertEqual((res.pages, res.pull, res.head), (1, None, "-"))
        self.assertEqual(res.src_hash, source_scan_queries.doc_fingerprint(self.D, self.state))
        self.assertIn("latexmk ran main", res.log)

    def test_ok_with_errors_carries_the_latex_errors(self):
        """New pages with '! ' lines in the log are BuildOkWithErrors holding those errors."""
        res = self.compile("errors")
        self.assertIsInstance(res, BuildOkWithErrors)
        self.assertEqual(res.errors, [{"line": 3, "msg": "Undefined control sequence. \\foo"}])

    def test_each_failed_compile_names_its_kind(self):
        """No PDF, no SyncTeX and a failed render are BuildFailed with that kind, latexmk's output kept; a failed
        render's detail names the page and pdftoppm's message."""
        for latexmk, pdftoppm, kind, detail in (
            ("nopdf", "ok", "no_pdf", ""),
            ("nosynctex", "ok", "no_synctex", ""),
            ("ok", "fail", "render", "page 1: pdftoppm exit 1: Syntax Error: stand-in"),
        ):
            with self.subTest(kind=kind):
                res = self.compile(latexmk, pdftoppm)
                self.assertIsInstance(res, BuildFailed)
                self.assertEqual((res.kind, res.detail), (kind, detail))
                self.assertIsNotNone(res.output)
                self.assertEqual(build_failure_log(res), BUILD_FAILURES[kind].format(detail=detail) + "\n" + res.output)

    def test_a_latexmk_that_never_finishes_is_cut_off_at_the_timeout(self):
        """A latexmk that outlasts the limit is BuildFailed timeout, and the output names the limit. The run comes back
        long before the stand-in's own `sleep` would end, which proves the timeout killed the process group: a timeout
        that only flagged the run, or killed only the shell, would leave the `sleep` holding the output pipe until it
        ended. The bound is GENEROUS_TIMEOUT, half the stand-in's life, so it is a hang check rather than a race."""
        started = time.monotonic()
        res = self.compile("hang", timeout=HANG_TIMEOUT)
        self.assertLess(time.monotonic() - started, GENEROUS_TIMEOUT, "the timeout did not kill the process group")
        self.assertLess(GENEROUS_TIMEOUT, HANG_STAND_IN_ENDS)
        self.assertIn("--build-timeout", build_failure_log(res), "nothing says how to give a long manuscript its time")
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual((res.kind, res.detail), ("timeout", ""))
        self.assertIn("[시간 초과 %d초" % HANG_TIMEOUT, res.output)
        self.assertEqual(build_failure_log(res), BUILD_FAILURES["timeout"].format(detail="") + "\n" + res.output)

    def compile_while_edited(
        self, latexmk: str, edits: Iterable[str], still_s: float = 0.4, **env: str
    ) -> tuple[object, int]:
        """compile_tex under a stand-in mode with a new main file saved every 0.3 s once latexmk has first run, for as
        long as edits lasts, where a compile stands still after still_s. The outcome, and how often latexmk ran."""
        runs = Path(self.tmp.name) / "runs"
        done = threading.Event()

        def edit() -> None:
            """The author."""
            while not runs.is_file() and not done.wait(0.02):
                pass
            for text in edits:
                if done.wait(0.3):
                    return
                self.D.main.write_text(text, encoding="utf-8")

        author = threading.Thread(target=edit)
        author.start()
        try:
            with (
                mock.patch.dict(os.environ, dict(env, LIMN_TEST_RUNS=str(runs))),
                mock.patch.object(latex_build, "STILL_S", still_s),
            ):
                res = self.compile(latexmk)
        finally:
            done.set()
            author.join()
        return res, len(runs.read_text().splitlines())

    def test_a_stuck_compile_makes_way_for_the_corrected_manuscript(self):
        """A missing \\\\ before a \\midrule keeps TeX busy for ever. Once the manuscript is corrected, the same build
        compiles it, long before the time limit: what comes out is the corrected text."""
        for flood in ("", "1"):
            with self.subTest(flood=flood):
                self.D.main.write_text("STUCK", encoding="utf-8")
                started = time.monotonic()
                res, runs = self.compile_while_edited("stuck", ["corrected"], LIMN_TEST_FLOOD=flood)
                self.assertLess(time.monotonic() - started, GENEROUS_TIMEOUT / 2)
                self.assertIsInstance(res, BuildOk)
                self.assertEqual(runs, 2)
                self.assertEqual((document_store.cur_pages(self.D) / "main.pdf").read_text(), "corrected")
                self.assertEqual(res.src_hash, source_scan_queries.doc_fingerprint(self.D, self.state))
                (Path(self.tmp.name) / "runs").unlink()

    def test_a_stuck_compile_of_the_manuscript_as_it_is_runs_to_its_time_limit(self):
        """Nothing newer waits for it, and it may only be slow."""
        self.D.main.write_text("STUCK", encoding="utf-8")
        with mock.patch.object(self, "cfg", replace(self.cfg, timeout=3)):
            res, runs = self.compile_while_edited("stuck", [])
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual((res.kind, runs), ("timeout", 1))

    def test_a_compile_that_gets_on_is_not_ended_for_an_edit(self):
        """While latexmk keeps telling of its pages, the newer manuscript waits for the next build, as ever."""
        res, runs = self.compile_while_edited("slow", ["edited"], 1.5, LIMN_TEST_SLOW="40", LIMN_TEST_SAYS="1")
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(runs, 1)
        self.assertNotEqual((document_store.cur_pages(self.D) / "main.pdf").read_text(), "edited")

    def test_a_slow_silent_compile_ends_although_the_manuscript_is_edited_all_the_time(self):
        """One figure can take TeX longer than STILL_S without a word. Each time a compile makes way, the next may stand
        still for twice as long, so an author who never stops typing gets pages too."""
        edits = ("edit %d" % n for n in itertools.count())
        res, runs = self.compile_while_edited("slow", edits, LIMN_TEST_SLOW="25")
        self.assertIsInstance(res, BuildOk)
        self.assertGreater(runs, 1)

    def test_pull_record_rides_along(self):
        """The --git-pull step's record is the outcome's pull, success or failure."""
        record = {"state": "up_to_date", "reason": None, "head_before": "a", "head_after": "a"}
        self.assertEqual(self.compile(pull=lambda: contextlib.nullcontext(record)).pull, record)
        self.assertEqual(self.compile("nopdf", pull=lambda: contextlib.nullcontext(record)).pull, record)

    def test_a_rebuild_within_the_same_second_gets_a_page_directory_of_its_own(self):
        """Page directories are named by the second (pages-<YYYYmmddHHMMSS>); a rebuild within the same second takes the
        next free -<n> suffix, so every build has its own name and no test has to wait for the clock to tick over."""
        with mock.patch.object(time, "strftime", return_value="20260927120000"):
            names = [self.compile().build for _ in range(3)]
        self.assertEqual(names, ["pages-20260927120000", "pages-20260927120000-1", "pages-20260927120000-2"])
        self.assertEqual(document_store.cur_pages(self.D).name, names[-1])

    def test_pages_not_rendered_when_a_companion_cannot_be_copied(self):
        """render_pages answers pdf_copy with the OSError when a file to store next to the pages is missing."""
        pdf = self.D.src / "main.pdf"
        pdf.write_bytes(b"%PDF")
        with mock.patch.dict(os.environ, self.env):
            out = page_publication_service.render_pages(self.D, pdf, [self.D.src / "gone.synctex.gz"], 72)
        self.assertIsInstance(out, PagesNotRendered)
        self.assertEqual(out.kind, "pdf_copy")
        self.assertIn("gone.synctex.gz", out.detail)
        self.assertFalse(any(self.D.dir.glob("pages-*")))  # the half-made directory is gone

    def test_view_only_render_outcomes(self):
        """A view-only render is BuildOk without log, pull or src_mtime; a failed one BuildFailed with no latexmk
        output; a missing PDF BuildAborted naming it."""
        with mock.patch.dict(os.environ, dict(self.env, LIMN_TEST_PDFTOPPM="ok")):
            ok = pdf_document_service.render_pdf_doc(self.P, self.cfg)
        self.assertIsInstance(ok, BuildOk)
        self.assertEqual((ok.log, ok.pull, ok.src_mtime), ("", None, None))
        with mock.patch.dict(os.environ, dict(self.env, LIMN_TEST_PDFTOPPM="fail")):
            failed = pdf_document_service.render_pdf_doc(self.P, self.cfg)
        self.assertIsInstance(failed, BuildFailed)
        self.assertEqual((failed.kind, failed.output, failed.src_mtime), ("render", None, None))
        self.assertEqual(failed.detail, "page 1: pdftoppm exit 1: Syntax Error: stand-in")
        self.assertEqual(build_failure_log(failed), BUILD_FAILURES["render"].format(detail=failed.detail))
        self.P.main.unlink()
        self.assertEqual(
            pdf_document_service.render_pdf_doc(self.P, self.cfg), BuildAborted("pdf_missing", str(self.P.main))
        )

    def test_tracked_failure_records_its_log_text(self):
        """run_tracked hands a failure to describe: the build state's log_tail and builds.json's last.log_tail hold
        that text, and the watch's last_build_failed turns true."""
        self.assertFalse(document_store.last_build_failed(self.D))
        env = dict(self.env, LIMN_TEST_LATEXMK="nopdf")
        with mock.patch.dict(os.environ, env):
            res = build_run.run_tracked(
                self.D, self.state, lambda: latex_build.compile_tex(self.D, self.cfg, None), "t0", build_failure_log
            )
        text = build_failure_log(res)
        self.assertTrue(text.startswith("새 PDF 가 나오지 않았습니다.\n"), text)
        self.assertEqual(document_store.state_snapshot(self.D)["log_tail"], text)
        self.assertEqual(build_history_store.load_builds(self.D)["last"]["log_tail"], text)
        self.assertTrue(document_store.last_build_failed(self.D))

    def test_a_crash_becomes_a_failed_build(self):
        """An exception in the compile step is BuildAborted crashed with its repr; the state is fail, not running."""
        res = build_run.run_tracked(self.D, self.state, mock.Mock(side_effect=OSError("boom")), "t0", build_failure_log)
        self.assertEqual(res, BuildAborted("crashed", repr(OSError("boom"))))
        self.assertEqual(document_store.state_snapshot(self.D)["state"], "fail")
        self.assertEqual(build_failure_log(res), "빌드 중 예상 밖 예외가 났습니다: OSError('boom')")

    def test_source_mtime_failure_finishes_tracked_build(self):
        """A failed source scan after entering running becomes a recorded failure, leaving the document reusable."""
        self.D.dir.mkdir(parents=True)
        with mock.patch.object(source_mtime_store, "src_mtime", side_effect=OSError("scan failed")):
            res = build_run.build_now(
                self.D,
                lambda: build_run.run_tracked(
                    self.D, self.state, lambda: self.fail("compile ran"), "t0", build_failure_log
                ),
            )
        self.assertEqual(res, BuildAborted("crashed", repr(OSError("scan failed"))))
        self.assertFalse(self.D.lock.locked())
        self.assertEqual(document_store.state_snapshot(self.D)["state"], "fail")
        self.assertEqual(build_history_store.load_builds(self.D)["last"]["state"], "fail")

    def test_finalization_error_clears_running_without_hiding_error(self):
        """If result recording unexpectedly fails, the synchronous build is reusable and the error reaches its caller."""
        with (
            mock.patch.object(build_run, "finish_build", side_effect=OSError("record failed")),
            self.assertRaisesRegex(OSError, "record failed"),
        ):
            build_run.build_now(
                self.D,
                lambda: build_run.run_tracked(
                    self.D, self.state, lambda: BuildAborted("crashed", "step"), "t0", build_failure_log
                ),
            )
        self.assertFalse(self.D.lock.locked())
        state = document_store.state_snapshot(self.D)
        self.assertEqual((state["state"], state["phase"], self.D.bstate["start_ts"]), ("fail", None, None))

    def test_baseline_write_error_keeps_published_pages_and_clears_running(self):
        """If baseline persistence fails after page publication, keep the page pointer and report a failed state."""
        published = []

        def compile_and_remember() -> BuildOk:
            """Run the real fake-tool compile and remember the directory it published."""
            result = self.compile()
            self.assertIsInstance(result, BuildOk)
            published.append(result.build)
            return result

        with (
            mock.patch.object(source_mtime_store, "write_built_src_mtime", side_effect=RuntimeError("baseline failed")),
            self.assertRaisesRegex(RuntimeError, "baseline failed"),
        ):
            build_run.build_now(
                self.D,
                lambda: build_run.run_tracked(self.D, self.state, compile_and_remember, "t0", build_failure_log),
            )
        self.assertEqual(document_store.cur_pages(self.D).name, published[0])
        self.assertFalse(self.D.lock.locked())
        self.assertEqual(document_store.state_snapshot(self.D)["state"], "fail")


class RebuildAnswer(unittest.TestCase):
    """POST /api/rebuild's body is written once, at the build feature edge, in the key order and statuses of the agent contract
    (docs/handbook/build-sync.md §응답)."""

    PULL = {"state": "ok", "reason": None, "head_before": "a", "head_after": "b"}

    def keys(self, result) -> list[str]:
        """The keys of a finished build's body, in order."""
        return list(finished_build_body(result))

    def test_key_order_of_every_finished_build(self):
        """Only what the build got as far as follows the five leading keys."""
        lead = ["ok", "state", "errors", "log", "elapsed_s"]
        pages = ["src_hash", "head", "build", "pages"]
        cases = [
            (BuildOk("l", 1.0, self.PULL, 2.0, "h", "abc", "pages-1", 3), lead + ["pull", "src_mtime"] + pages),
            (BuildOk("", 1.0, None, None, None, "abc", "pages-1", 3), lead + pages),
            (
                BuildOkWithErrors([{"line": 1, "msg": "m"}], "l", 1.0, None, 2.0, "h", "a", "p", 1),
                lead + ["src_mtime"] + pages,
            ),
            (CopyFailed("rsync exit 23", 0.5, self.PULL, 2.0), lead + ["pull", "src_mtime"]),
            (BuildFailed("no_pdf", "", "tail", [], 0.5, None, 2.0, None), lead + ["src_mtime", "src_hash"]),
            (BuildFailed("render", "", None, [], 0.5, None, None, "h"), lead + ["src_hash"]),
            (BuildAborted("crashed", "RuntimeError('x')"), lead),
        ]
        for result, keys in cases:
            with self.subTest(result=type(result).__name__):
                self.assertEqual(self.keys(result), keys)

    def test_bodies_and_statuses(self):
        """ok drops the log, every other outcome keeps its last 40 lines, ?log=1 keeps it whole; busy is 409."""
        long_log = "\n".join("l%d" % i for i in range(60))
        ok = BuildOk(long_log, 1.0, None, 2.0, "h", "abc", "pages-1", 3)
        body, status = rebuild_answer(ok, full=False)
        self.assertEqual((status, "log" in body, body["state"], body["ok"]), (200, False, "ok", True))
        self.assertEqual(rebuild_answer(ok, full=True)[0]["log"], long_log)
        failed = BuildFailed("timeout", "", long_log, [], 1.0, None, 2.0, None)
        body, status = rebuild_answer(failed, full=False)
        self.assertEqual((status, body["state"], body["ok"]), (200, "fail", False))
        self.assertEqual(body["log"].splitlines(), long_log.splitlines()[-40:])
        self.assertEqual(rebuild_answer(BuildBusy(), full=False), ({"ok": False, "busy": True}, 409))
        self.assertEqual(rebuild_started_answer(BuildStarted()), ({"state": "running"}, 202))
        self.assertEqual(rebuild_started_answer(BuildBusy()), ({"state": "running", "busy": True}, 409))

    def test_a_view_only_document_is_refused_by_both_answers(self):
        """ViewOnlyNoRebuild is 400 view_only_no_rebuild naming the document, synchronous or ?async=1, and says for each
        kind what makes its pages follow: a Markdown document has no PDF to wait for."""
        said = {
            "pdf": "보기 전용 PDF라서 PDF 파일이 바뀌면 쪽을 저절로 다시 그립니다.",
            "figure": "빌드 명령이 없는 그림 문서라서 그림을 다시 렌더해 지도와 PDF가 바뀌면 저절로 가져옵니다.",
            "markdown": "Markdown 문서라서 파일을 저장하면 화면이 저절로 다시 그립니다.",
            "text": "텍스트 문서라서 파일을 저장하면 화면이 저절로 다시 그립니다.",
        }
        for kind, sentence in said.items():
            for answer in (lambda r: rebuild_answer(r, full=True), rebuild_started_answer):
                with self.subTest(kind=kind, answer=answer), self.assertRaises(HTTPError) as e:
                    answer(ViewOnlyNoRebuild("rv", kind))
                self.assertEqual(
                    (e.exception.code, e.exception.body),
                    (400, {"error": "재빌드하지 않는 문서(rv)입니다 — " + sentence, "reason": "view_only_no_rebuild"}),
                )

    def test_failure_log_texts(self):
        """Each failure's log opens with its kind's text, the detail filled in."""
        self.assertEqual(
            build_failure_log(CopyFailed("rsync exit 23: x", 0.1, None, 1.0)),
            "원고 사본을 만들지 못했습니다: rsync exit 23: x",
        )
        self.assertEqual(
            build_failure_log(BuildFailed("pdf_copy", "disk full", "t", [], 0.1, None, 1.0, None)),
            "PDF 사본을 쪽 디렉토리에 두지 못했습니다: disk full\nt",
        )
        self.assertEqual(build_failure_log(BuildAborted("pdf_missing", "/x/a.pdf")), "PDF 가 없습니다: /x/a.pdf")
        self.assertEqual(
            build_failure_log(BuildAborted("worker_crashed", "RuntimeError('boom')")),
            "빌드 스레드에서 예상 밖 예외가 났습니다: RuntimeError('boom')",
        )


class HistoryRestore(unittest.TestCase):
    """A damaged history file cannot prevent a document from starting or leak malformed fields into build status."""

    def history_of(self, root: Path) -> tuple[PlainDoc, Path]:
        """A document over root/main.tex whose state folder holds a history of two builds; returns it and the file."""
        state = root / "state"
        state.mkdir()
        main = root / "main.tex"
        main.write_text("text", encoding="utf-8")
        doc = PlainDoc(root, main, state)
        for name in ("pages-20260101000000", "pages-20260101000001"):
            build_history_store.record_build(doc, {"state": "ok"}, {"build": name, "src_mtime": 1.0, "src_hash": "h"})
        return doc, state / "builds.json"

    def test_a_broken_history_is_kept_aside_before_a_build_writes_a_new_one(self):
        """A history that is not JSON is copied to builds.json.corrupt-<time>.bak, byte for byte, before the next build
        writes its entry over it; the copy is the only one."""
        with tempfile.TemporaryDirectory() as tmp:
            doc, history = self.history_of(Path(tmp))
            broken = history.read_bytes()[:-20]
            history.write_bytes(broken)
            with mock.patch("sys.stderr"):
                build_history_store.record_build(
                    doc, {"state": "ok"}, {"build": "pages-20260101000002", "src_mtime": 1.0}
                )
            kept = sorted(history.parent.glob("builds.json.corrupt-*.bak"))
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0].read_bytes(), broken)
            self.assertEqual(list(build_history_store.load_builds(doc)["by"]), ["pages-20260101000002"])

    def test_two_histories_broken_in_one_second_are_both_kept(self):
        """The copy kept aside is named by the second; a second one in that second gets a name of its own and the first
        stays as it was."""
        with tempfile.TemporaryDirectory() as tmp:
            doc, history = self.history_of(Path(tmp))
            with mock.patch("sys.stderr"), mock.patch("time.strftime", return_value="20260101-000000"):
                for broken in (b"{first", b"{second"):
                    history.write_bytes(broken)
                    build_history_store.record_build(
                        doc, {"state": "ok"}, {"build": "pages-20260101000002", "src_mtime": 1.0}
                    )
            kept = {path.name: path.read_bytes() for path in history.parent.glob("builds.json.corrupt-*")}
            self.assertEqual(
                kept,
                {
                    "builds.json.corrupt-20260101-000000.bak": b"{first",
                    "builds.json.corrupt-20260101-000000-1.bak": b"{second",
                },
            )

    def test_a_history_that_cannot_be_read_is_not_written_over(self):
        """A read that fails (an I/O error, no permission) may be passing: the build records nothing this time, keeps
        counting its seq in memory, and leaves the history file as it was."""
        with tempfile.TemporaryDirectory() as tmp:
            doc, history = self.history_of(Path(tmp))
            before = history.read_bytes()
            real = Path.read_bytes

            def unreadable(path):
                """builds.json cannot be read; any other file reads as usual."""
                if path == history:
                    raise PermissionError(13, "Permission denied", str(path))
                return real(path)

            doc.bstate["seq"] = 2  # what the running server counted, as seed_builds and each build leave it
            with mock.patch.object(Path, "read_bytes", unreadable), mock.patch("sys.stderr"):
                seq = build_history_store.record_build(
                    doc, {"state": "ok"}, {"build": "pages-20260101000002", "src_mtime": 1.0}
                )
                build_history_store.confirm_build(doc, "pages-20260101000001", 2.0)
            self.assertEqual(history.read_bytes(), before)
            self.assertEqual(seq, 3)
            self.assertEqual(list(history.parent.glob("builds.json.corrupt-*.bak")), [])

    def test_a_broken_history_that_cannot_be_kept_aside_is_not_written_over(self):
        """When the copy of a broken history cannot be made (a full disk, a read-only folder), the broken file is the
        only copy of whatever it held: the build leaves it in place and records nothing this time."""
        with tempfile.TemporaryDirectory() as tmp:
            doc, history = self.history_of(Path(tmp))
            history.write_bytes(b"{not json")
            with (
                mock.patch.object(
                    build_history_store, "_keep_aside", side_effect=OSError(28, "No space left on device")
                ),
                mock.patch("sys.stderr"),
            ):
                build_history_store.record_build(
                    doc, {"state": "ok"}, {"build": "pages-20260101000002", "src_mtime": 1.0}
                )
            self.assertEqual(history.read_bytes(), b"{not json")

    def test_a_startup_over_a_broken_history_keeps_it_aside_only_when_it_writes(self):
        """seed_builds writes only when the current pages are missing from the history. With no pages it writes
        nothing and keeps nothing aside; with pages it keeps the broken file aside once and seeds a new history."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            main = root / "main.tex"
            main.write_text("text", encoding="utf-8")
            doc = PlainDoc(root, main, state)
            history = state / "builds.json"
            history.write_bytes(b"[]")

            with mock.patch("sys.stderr"):
                build_history_store.seed_builds(doc, state)
            self.assertEqual(history.read_bytes(), b"[]")
            self.assertEqual(list(state.glob("builds.json.corrupt-*.bak")), [])

            pages = state / "pages-20260101000000"
            pages.mkdir()
            (pages / "page-1.png").write_bytes(b"png")
            (state / "pages.cur").write_text(pages.name, encoding="utf-8")
            with mock.patch("sys.stderr"):
                build_history_store.seed_builds(doc, state)
            self.assertEqual([p.read_bytes() for p in state.glob("builds.json.corrupt-*.bak")], [b"[]"])
            self.assertEqual(list(build_history_store.load_builds(doc)["by"]), ["pages-20260101000000"])

    def test_a_startup_whose_first_read_fails_for_a_moment_does_not_seed_a_build_twice(self):
        """seed_builds decides from the guarded read, not the plain one: when the plain read fails once (an I/O error
        that passes) and the guarded read finds the current build in the history, nothing is added or rewritten."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            main = root / "main.tex"
            main.write_text("text", encoding="utf-8")
            doc = PlainDoc(root, main, state)
            pages = state / "pages-20260101000000"
            pages.mkdir()
            (pages / "page-1.png").write_bytes(b"png")
            (state / "pages.cur").write_text(pages.name, encoding="utf-8")
            build_history_store.record_build(
                doc, {"state": "ok"}, {"build": pages.name, "src_mtime": 1.0, "src_hash": "h"}
            )
            history = state / "builds.json"
            before = history.read_bytes()
            real, failed = Path.read_bytes, []

            def fails_once(path):
                """builds.json cannot be read the first time; later reads, and other files, read as usual."""
                if path == history and not failed:
                    failed.append(path)
                    raise OSError(5, "Input/output error", str(path))
                return real(path)

            with mock.patch.object(Path, "read_bytes", fails_once), mock.patch("sys.stderr"):
                build_history_store.seed_builds(doc, state)
            self.assertEqual(failed, [history])
            self.assertEqual(history.read_bytes(), before)

    def test_saved_errors_and_elapsed_time_survive_restart(self):
        """A valid failure's display errors, duration and pull record survive writing and restoring history."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            main = root / "main.tex"
            main.write_text("text", encoding="utf-8")
            doc = PlainDoc(root, main, state)
            errors = [{"line": 0, "msg": "first"}, {"line": None, "msg": "second"}]
            pull = {"state": "skipped", "reason": "dirty", "head_before": "a", "head_after": "a"}
            result = BuildFailed("no_pdf", "", "log", errors, 1.25, pull, 1.0, None)
            build_run.finish_build(doc, result, 1.0, build_failure_log)
            doc.bstate = {"state": "idle", "seq": 0}

            build_history_store.seed_builds(doc, state)

            status = document_store.state_snapshot(doc)
            self.assertEqual(status["errors"], errors)
            self.assertEqual((status["elapsed_s"], status["last_s"]), (1.25, 1.25))
            self.assertEqual(status["pull"], pull)

    def test_restart_counts_the_pages_of_the_build_on_screen(self):
        """After a restart GET /api/build says how many pages the build on screen has, as it did when that build ended;
        a failed last build made none, whatever stands on screen."""
        for state_name, pages in (("ok", 2), ("ok_errors", 2), ("fail", 0)):
            with self.subTest(state=state_name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                state = root / "state"
                shown = state / "pages-20250101000000"
                shown.mkdir(parents=True)
                for n in (1, 2):
                    (shown / f"page-{n}.png").write_bytes(b"image")
                (state / "pages.cur").write_text(shown.name, encoding="utf-8")
                main = root / "main.tex"
                main.write_text("text", encoding="utf-8")
                doc = PlainDoc(root, main, state)
                history = {"seq": 3, "builds": [{"build": shown.name, "seq": 3}], "last": {"state": state_name}}
                (state / "builds.json").write_text(json.dumps(history), encoding="utf-8")

                build_history_store.seed_builds(doc, state)

                status = document_store.state_snapshot(doc)
                self.assertEqual((status["state"], status["seq"], status.get("pages", 0)), (state_name, 3, pages))

    def test_malformed_last_fields_restore_as_safe_values(self):
        """Keep a valid terminal state and sequence while discarding invalid saved display fields."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            main = root / "main.tex"
            main.write_text("text", encoding="utf-8")
            doc = PlainDoc(root, main, state)
            (state / "builds.json").write_text(
                json.dumps(
                    {
                        "seq": 4,
                        "builds": [],
                        "last": {
                            "state": "fail",
                            "errors": 7,
                            "log_tail": {"unexpected": "object"},
                            "started_at": [1],
                            "finished_at": [2],
                            "elapsed_s": "slow",
                            "head": {},
                            "pull": "invalid",
                        },
                    }
                ),
                encoding="utf-8",
            )

            build_history_store.seed_builds(doc, state)

            status = document_store.state_snapshot(doc)
            self.assertEqual((status["state"], status["seq"]), ("fail", 4))
            self.assertEqual(status["errors"], [])
            self.assertEqual(status["log_tail"], "")
            self.assertIsNone(status["last_s"])
            self.assertIsNone(status["head"])
            self.assertIsNone(status["pull"])

    def test_nonfinite_elapsed_does_not_escape_into_build_status(self):
        """A JSON parser's nonstandard NaN or Infinity cannot become an API build duration after restart."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            main = root / "main.tex"
            main.write_text("text", encoding="utf-8")
            doc = PlainDoc(root, main, state)
            for elapsed in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(elapsed=elapsed):
                    (state / "builds.json").write_text(
                        json.dumps({"seq": 4, "builds": [], "last": {"state": "fail", "elapsed_s": elapsed}}),
                        encoding="utf-8",
                    )
                    doc.bstate = {"state": "idle", "seq": 0}
                    build_history_store.seed_builds(doc, state)
                    status = document_store.state_snapshot(doc)
                    self.assertIsNone(status["last_s"])
                    self.assertEqual(status["elapsed_s"], 0.0)
                    json.dumps(status, allow_nan=False)


class RebuildRules(unittest.TestCase):
    """request_rebuild (POST /api/rebuild) and needs_build (startup) decide on the document alone."""

    def setUp(self):
        """A LaTeX and a view-only document over one temporary tree, neither built yet."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "main.tex").write_text("x", encoding="utf-8")
        (root / "review.pdf").write_bytes(b"%PDF-1.4 x")
        self.tex = PlainDoc(root, root / "main.tex", root / "state-tex")
        self.pdf = PlainDoc(root, root / "review.pdf", root / "state-pdf", builds_from_source=False, watches_files=True)
        for D in (self.tex, self.pdf):
            D.dir.mkdir()
            D.key, D.kind = ("ms", "tex") if D.builds_from_source else ("rv", "pdf")

    def test_a_view_only_document_is_never_rebuilt_on_request(self):
        """The run is called only for a LaTeX document; a view-only one comes back as ViewOnlyNoRebuild."""
        runs = []
        self.assertEqual(build_run.request_rebuild(self.pdf, runs.append), ViewOnlyNoRebuild("rv", "pdf"))
        self.assertEqual(runs, [])
        self.assertIsNone(build_run.request_rebuild(self.tex, runs.append))
        self.assertEqual(runs, [self.tex])

    def test_startup_builds_what_is_missing_or_changed(self):
        """LaTeX: always unless --no-build, then only without a PDF or pages. View-only: when its PDF changed or it
        has no pages, --no-build or not."""
        self.assertTrue(build_run.needs_build(self.tex, False, 72))
        self.assertTrue(build_run.needs_build(self.tex, True, 72))  # no PDF, no pages yet
        self.assertTrue(build_run.needs_build(self.pdf, True, 72))  # never rendered
        pages = self.tex.dir / "pages"
        pages.mkdir()
        (pages / "page-1.png").write_bytes(blank_png(10, 10))
        (pages / "main.pdf").write_bytes(b"%PDF")
        self.assertFalse(build_run.needs_build(self.tex, True, 72))
        self.assertTrue(build_run.needs_build(self.tex, False, 72))
        pdf_pages = self.pdf.dir / "pages"
        pdf_pages.mkdir()
        (pdf_pages / "page-1.png").write_bytes(blank_png(10, 10))
        files.atomic_write(self.pdf.dir / "pdf_sig.txt", pdf_document_service.pdf_signature(self.pdf))
        self.assertFalse(build_run.needs_build(self.pdf, False, 72))
        self.pdf.main.write_bytes(b"%PDF-1.4 changed, longer")
        self.assertTrue(build_run.needs_build(self.pdf, True, 72))

    def test_startup_never_builds_a_document_the_browser_draws(self):
        """A Markdown document has no PDF and no page images: startup builds it neither by default nor under --no-build,
        although it has no pages at all."""
        root = self.tex.src
        (root / "plan.md").write_text("# Plan\n", encoding="utf-8")
        md = PlainDoc(root, root / "plan.md", root / "state-md", builds_from_source=False, renders_in_browser=True)
        md.dir.mkdir()
        self.assertFalse(build_run.needs_build(md, False, 72))
        self.assertFalse(build_run.needs_build(md, True, 72))


class ReadsBeforeAndBetweenBuilds(unittest.TestCase):
    """What the build reads of a document, by whether it builds from source: the PDF before any page copy and the
    manuscript's newest modification time."""

    def setUp(self):
        """A LaTeX body, a view-only PDF and a second .tex in one folder, 100 s apart in that order; no build yet."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "ms"
        self.root.mkdir()
        self.state = Path(tmp.name) / "state"
        self.t = time.time() - 1000
        for name, at in (("main.tex", self.t), ("review.pdf", self.t + 100), ("other.tex", self.t + 200)):
            path = self.root / name
            path.write_bytes(b"%PDF-1.4 x" if name.endswith(".pdf") else b"x")
            os.utime(path, (at, at))
        self.tex = PlainDoc(self.root, self.root / "main.tex", self.state / "docs" / "ms")
        self.pdf = PlainDoc(
            self.root,
            self.root / "review.pdf",
            self.state / "docs" / "rv",
            builds_from_source=False,
            watches_files=True,
        )

    def test_a_document_built_from_source_reads_latexmk_output_and_any_other_its_own_file(self):
        """No page copy yet: a LaTeX document's PDF is where latexmk writes it in the build copy, even before it
        exists; a view-only document's PDF is its main file."""
        self.assertEqual(document_store.cur_pdf(self.tex), self.tex.out / "main.pdf")
        self.assertEqual(document_store.cur_pdf(self.pdf), self.pdf.main)

    def test_src_mtime_scans_the_tree_only_for_a_document_built_from_source(self):
        """A LaTeX document's manuscript time is its newest source file (other.tex); a view-only document's is its PDF
        alone, however new the .tex files beside it."""
        self.assertAlmostEqual(source_mtime_store.src_mtime(self.tex, self.state, force=True), self.t + 200, places=3)
        self.assertAlmostEqual(source_mtime_store.src_mtime(self.pdf, self.state, force=True), self.t + 100, places=3)

    def test_build_queries_exposes_published_artifacts_freshness_state_and_stamps(self):
        """Each consumer receives its purpose-specific, completed build facts."""
        cache = BuildMapCache()
        view = BuildQueries(lambda: cache)
        current = self.tex.dir / "pages-20260930120000"
        historical = self.tex.dir / "pages-20260929120000"
        for pages in (current, historical):
            pages.mkdir(parents=True)
            (pages / "page-1.png").write_bytes(blank_png(300, 600))
            (pages / "main.pdf").write_bytes(MINI_PDF)
        (self.tex.dir / "pages.cur").write_text(current.name, encoding="utf-8")
        (self.tex.dir / "built_at.txt").write_text("2026-09-30 12:00:00", encoding="utf-8")
        (self.tex.dir / "head.txt").write_text("abc1234", encoding="utf-8")
        (self.tex.dir / "built_src_mtime.txt").write_text(str(self.t), encoding="utf-8")
        self.tex.bstate.update(state="fail", phase="done")

        document = Doc(
            "main",
            "Main",
            "tex",
            self.tex.src,
            self.tex.main,
            root=True,
            paths=RunPaths(self.tex.src, self.tex.main, self.tex.dir),
            bstate=self.tex.bstate,
        )
        facts = view.summary(document, self.state, 150).meta
        self.assertEqual(facts["pages_build"], current.name)
        self.assertEqual(facts["pages"], [{"name": "page-1.png", "pt_w": 144.0, "pt_h": 288.0}])
        self.assertEqual(view.publication(document, historical.name, self.state).pdf, historical / "main.pdf")
        self.assertEqual(facts["build"]["state"], "fail")
        self.assertGreater(facts["src_mtime"], self.t)
        self.assertTrue(facts["stale_build"])
        self.assertEqual(facts["build_src_mtime"], self.t)
        self.assertEqual(
            (view.heading(document).built_at, view.heading(document).head), ("2026-09-30 12:00:00", "abc1234")
        )
        self.assertEqual(view.position(document).cur, current.name)
        self.assertTrue(document_store.last_build_failed(self.tex))


class FigureBuildFacts(unittest.TestCase):
    """Build-owned figure artifact facts: the PDF a map names, kept
    only inside the figure document's folder, and the map a published build kept, whose verdict depends on its bytes
    alone (docs/handbook/code-style-roadmap.md §R10)."""

    def setUp(self):
        """A manuscript with a figure folder figs/ (out/, src/, a dot folder, a symlink src/out-link to a folder
        outside the manuscript) served as figure document fig."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.figs = root / "ms" / "figs"
        for sub in ("out", "src", ".cache"):
            (self.figs / sub).mkdir(parents=True)
        (root / "elsewhere").mkdir()
        (self.figs / "src" / "out-link").symlink_to(root / "elsewhere")
        paths = RunPaths(root / "ms", root / "ms" / "main.tex", root / "state")
        self.doc = Doc("fig", "그림", "figure", self.figs, self.figs / "out" / "figures.limnmap.json", paths=paths)

    def map_naming(self, pdf: str) -> figmap.FigureMap:
        """A map with no pages that names pdf."""
        return figmap.FigureMap(pdf, "0" * 64, ())

    def publish(self, name: str, raw: bytes) -> Path:
        """Page directory `name` of the figure document holding a map copy with bytes raw."""
        pdir = self.doc.dir / name
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / published_maps.FIGMAP_NAME).write_bytes(raw)
        return pdir

    def test_a_map_names_its_files_in_either_spelling(self):
        """A map written on macOS names its PDF and its scripts taken apart where the checkout has them composed (here
        the other way round): both are the files the folder lists, and the script has the name a pin on it has."""
        typed, listed = (unicodedata.normalize(form, "그림") for form in ("NFC", "NFD"))
        (self.figs / "out" / (listed + ".pdf")).write_bytes(b"%PDF-1.4")
        (self.figs / "src" / (listed + ".py")).write_text("plot()\n", encoding="utf-8")
        self.assertEqual(
            published_maps.figure_pdf(self.doc, self.map_naming(typed + ".pdf")), self.figs / "out" / (listed + ".pdf")
        )
        src = figmap.SourceRef("src/%s.py" % typed, 1, 1)
        element = figmap.MapElement("e1", None, (0.0, 0.0, 1.0, 1.0), src, None, None, None)
        page = figmap.MapPage(1, "f", None, (element,))
        named = build_figure.map_scripts(self.doc, self.doc.paths.state, figmap.FigureMap("x.pdf", "0" * 64, (page,)))
        self.assertEqual(named, ["src/%s.py" % listed])

    def test_the_pdf_a_map_names_is_resolved_from_the_maps_folder_inside_the_document(self):
        """pdf is relative to the folder holding the map and may step up, but only to a path strictly inside figs/ and
        with no dot-named part: the folder itself, a path that climbs out, an absolute one, an empty, backslashed,
        NUL-holding or over-long one, and one through a symlink that leads out are all None. This is the one folder
        judgement a map still gets when it is imported: src and impl are judged when their script is read."""
        self.assertEqual(
            published_maps.figure_pdf(self.doc, self.map_naming("figures.pdf")), self.figs / "out" / "figures.pdf"
        )
        self.assertEqual(
            published_maps.figure_pdf(self.doc, self.map_naming("../render/figures.pdf")),
            self.figs / "render" / "figures.pdf",
        )
        for pdf in (
            "../../outside.pdf",
            "/srv/paper/figures.pdf",
            ".figures.pdf",
            "../src/out-link/f.pdf",
            "",
            "..",
            "../.cache/x.pdf",
            "../src/.hidden/x.pdf",
            "../\u200c.cache/x.pdf",  # .cache on a disk that leaves the character out of names
            "src\\a.pdf",
            "src/a\x00.pdf",
            "a" * 5000,
        ):
            self.assertIsNone(published_maps.figure_pdf(self.doc, self.map_naming(pdf)), repr(pdf[:40]))

    def test_a_pdf_in_the_state_folder_is_none_a_map_may_name(self):
        """With --state-dir inside the figure folder, the map names no file of it: not by its name, not through a link,
        and not by another name the disk opens it by. A PDF beside it is the document's still."""
        state = self.figs / "limn-state"
        state.mkdir()
        (state / "figures.pdf").write_bytes(MINI_PDF)
        (self.figs / "src" / "in-link").symlink_to(state)
        self.doc.paths = RunPaths(self.doc.paths.src, self.doc.paths.main, state)
        for pdf in ("../limn-state/figures.pdf", "../src/in-link/figures.pdf", "../limn-state/docs/gone.pdf"):
            self.assertIsNone(published_maps.figure_pdf(self.doc, self.map_naming(pdf)), pdf)
        with another_name(state, "LIMN-STATE") as other:
            self.assertIsNone(published_maps.figure_pdf(self.doc, self.map_naming("../%s/figures.pdf" % other.name)))
        self.assertEqual(
            published_maps.figure_pdf(self.doc, self.map_naming("figures.pdf")), self.figs / "out" / "figures.pdf"
        )

    def test_the_pdf_whose_history_is_read_is_refused_for_the_same_dot_names(self):
        """The path asked of Git is judged by its spelling alone, and by the dot rule of the tree: also .cache behind a
        character that some disks leave out of names."""
        self.assertEqual(history_pdf(self.doc, self.map_naming("figures.pdf")), self.figs / "out" / "figures.pdf")
        for pdf in ("../.cache/x.pdf", "../\u200c.cache/x.pdf", "../src/\ufeff\u200d.hidden/x.pdf"):
            self.assertIsNone(history_pdf(self.doc, self.map_naming(pdf)), ascii(pdf))

    def test_a_published_build_map_is_read_back_or_absent(self):
        """A build with a map copy gives the map and the PDF it names; a build without one, a gone build and a name
        that is no page directory give None."""
        pdir = self.doc.dir / "pages-20260101000000"
        pdir.mkdir(parents=True)
        self.assertIsNone(published_maps.load_build_map(self.doc, pdir.name))
        self.publish(pdir.name, map_bytes(figure_map(MINI_PDF)))
        self.assertIsInstance(published_maps.load_build_map(self.doc, pdir.name), figmap.FigureMap)
        self.assertEqual(published_maps.build_figure_pdf(self.doc, pdir.name), self.figs / "out" / "figures.pdf")
        for name in ("../pages-20260101000000", "pages-x", "", "figure-import", "pages-20260102000000"):
            self.assertIsNone(published_maps.load_build_map(self.doc, name), name)
            self.assertIsNone(published_maps.build_figure_pdf(self.doc, name), name)

    def test_build_queries_keeps_current_and_historical_figure_pdf_facts(self):
        """The read contract resolves each build's published figure map, including the current pointer."""
        current = self.publish("pages-20260101000000", map_bytes(figure_map(MINI_PDF)))
        historical = self.publish("pages-20251231000000", map_bytes(figure_map(MINI_PDF)))
        self.doc.dir.mkdir(parents=True, exist_ok=True)
        (self.doc.dir / "pages.cur").write_text(current.name, encoding="utf-8")

        cache = BuildMapCache()
        view = BuildQueries(lambda: cache)
        self.assertEqual(Path(self.doc.dir / view.heading(self.doc).build), current)
        self.assertEqual(
            view.publication(self.doc, current.name, self.doc.paths.state).region_pdf, self.figs / "out" / "figures.pdf"
        )
        self.assertEqual(
            view.publication(self.doc, historical.name, self.doc.paths.state).region_pdf,
            self.figs / "out" / "figures.pdf",
        )

    def test_a_published_map_is_judged_by_its_bytes_alone(self):
        """The copy is parsed as bytes: a source path through a symlink that leads out of figs/ is a map, and it stays
        the same map after that link is replaced by a folder inside figs/ - the filesystem is never asked; a source path
        that is not canonical is path_outside, a copy over the size cap is too_large, and neither names a PDF."""
        linked = figure_map(MINI_PDF)
        linked["pages"][0]["elements"][0]["src"]["file"] = "src/out-link/x.py"
        self.publish("pages-20260101000000", map_bytes(linked))
        first = published_maps.load_build_map(self.doc, "pages-20260101000000")
        self.assertIsInstance(first, figmap.FigureMap)
        self.assertEqual(
            published_maps.build_figure_pdf(self.doc, "pages-20260101000000"), self.figs / "out" / "figures.pdf"
        )
        (self.figs / "src" / "out-link").unlink()
        (self.figs / "src" / "out-link").mkdir()
        self.assertEqual(published_maps.load_build_map(self.doc, "pages-20260101000000"), first)
        climbing = figure_map(MINI_PDF)
        climbing["pages"][0]["elements"][0]["src"]["file"] = "../../main.tex"
        self.publish("pages-20260102000000", map_bytes(climbing))
        self.assertEqual(published_maps.load_build_map(self.doc, "pages-20260102000000").reason, "path_outside")
        self.assertIsNone(published_maps.build_figure_pdf(self.doc, "pages-20260102000000"))
        self.publish("pages-20260103000000", b" " * (figmap.MAP_MAX_BYTES + 10))
        self.assertEqual(published_maps.load_build_map(self.doc, "pages-20260103000000").reason, "too_large")
        self.assertIsNone(published_maps.build_figure_pdf(self.doc, "pages-20260103000000"))


class BuildMapCacheReads(unittest.TestCase):
    """limn.builds.published_maps.BuildMapCache, the per-run cache of parsed figure maps: a build's map copy is parsed once
    and served again while the copy is unchanged; a rewritten copy, a missing one and a name that is not a build miss.
    One figure document with build BUILD1 on screen and a fresh cache."""

    def setUp(self):
        """Temp manuscript and state folder, the figure document, its first build."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        src = root / "ms"
        src.mkdir()
        (root / "state").mkdir()
        self.fig = figure_doc(src, RunPaths(src, src / "main.tex", root / "state"))
        write_build(self.fig, BUILD1, b2_map())
        self.cache = BuildMapCache()

    def test_an_unchanged_copy_is_parsed_once(self):
        """The second read of the same copy is the very map the first one parsed."""
        first = self.cache.get(self.fig, BUILD1)
        self.assertIsInstance(first, FigureMap)
        self.assertIs(self.cache.get(self.fig, BUILD1), first)

    def test_a_rewritten_copy_is_parsed_again(self):
        """A copy written again (another size) is a miss, and the new map is what comes back."""
        first = self.cache.get(self.fig, BUILD1)
        write_build(self.fig, BUILD1, b2_map(july=(0.4, 0.18, 0.07, 0.12)))
        second = self.cache.get(self.fig, BUILD1)
        self.assertIsNot(second, first)
        self.assertEqual(second.find("B2/calendar/m07")[1].frac, (0.4, 0.18, 0.07, 0.12))

    def test_a_warm_and_a_cold_cache_give_the_same_map_whatever_the_folder_holds(self):
        """A script that becomes a link out of the folder after the map was cached changes nothing in what a cold cache
        reads: both give the same FigureMap, so no answer built on the map depends on which cache state served it."""
        warm = self.cache.get(self.fig, BUILD1)
        self.assertIsInstance(warm, FigureMap)
        outside = self.fig.src.parent / "elsewhere.py"
        outside.write_text("x = 1\n", encoding="utf-8")
        script = self.fig.src / "src" / "B2_calendar.py"
        script.unlink()
        script.symlink_to(outside)
        self.assertEqual(self.cache.get(self.fig, BUILD1), warm)
        self.assertEqual(BuildMapCache().get(self.fig, BUILD1), warm)

    def test_a_missing_copy_or_a_name_that_is_not_a_build_is_none(self):
        """No copy in that build, or a name no page directory can have (a path), gives None and reads nothing."""
        self.assertIsNone(self.cache.get(self.fig, "pages-20990101000000"))
        self.assertIsNone(self.cache.get(self.fig, "../state"))

    def test_a_refused_copy_is_cached_as_refused(self):
        """A copy the parser refuses is MapRejected, and it is not parsed again while unchanged."""
        (self.fig.dir / BUILD1 / FIGMAP_NAME).write_text("not json", encoding="utf-8")
        got = self.cache.get(self.fig, BUILD1)
        self.assertIsInstance(got, MapRejected)
        self.assertIs(self.cache.get(self.fig, BUILD1), got)

    def test_the_oldest_entry_goes_first_beyond_the_cap(self):
        """MAP_CACHE_MAX + 1 builds read in turn: the first is parsed again, the last is still cached."""
        names = ["pages-202609261000%02d" % i for i in range(MAP_CACHE_MAX + 1)]
        for name in names:
            write_build(self.fig, name, b2_map())
        first = self.cache.get(self.fig, names[0])
        last = [self.cache.get(self.fig, name) for name in names[1:]][-1]
        self.assertIs(self.cache.get(self.fig, names[-1]), last)
        self.assertIsNot(self.cache.get(self.fig, names[0]), first)

    def test_the_oldest_entries_go_first_beyond_the_byte_budget(self):
        """Copies whose bytes together pass the cache's byte budget drop the oldest entries first, under the count cap."""
        names = ["pages-202609261000%02d" % i for i in range(3)]
        for name in names:
            write_build(self.fig, name, b2_map())
        size = (self.fig.dir / names[0] / FIGMAP_NAME).stat().st_size
        cache = BuildMapCache(max_bytes=2 * size)
        first = cache.get(self.fig, names[0])
        second = cache.get(self.fig, names[1])
        third = cache.get(self.fig, names[2])
        self.assertEqual(cache.held(), 2)
        self.assertIs(cache.get(self.fig, names[2]), third)
        self.assertIs(cache.get(self.fig, names[1]), second)
        self.assertIsNot(cache.get(self.fig, names[0]), first)

    def test_a_copy_larger_than_the_byte_budget_is_still_kept(self):
        """The newest entry always stays, so a copy over the budget is parsed once while it is unchanged."""
        cache = BuildMapCache(max_bytes=1)
        got = cache.get(self.fig, BUILD1)
        self.assertIs(cache.get(self.fig, BUILD1), got)
        self.assertEqual(cache.held(), 1)

    def test_a_copy_removed_after_it_was_read_is_none_not_the_stale_parse(self):
        """The copy is looked at on every read, so a build whose copy has gone answers None though its entry is held."""
        self.assertIsInstance(self.cache.get(self.fig, BUILD1), FigureMap)
        (self.fig.dir / BUILD1 / FIGMAP_NAME).unlink()
        self.assertIsNone(self.cache.get(self.fig, BUILD1))

    def test_the_same_build_name_of_two_figure_documents_is_two_entries(self):
        """The document's folder is in the key: each document's build BUILD1 is its own map, and both stay cached."""
        other_dir = self.fig.src.parent / "figs2"
        other = Doc(
            "other", "다른 그림", "figure", other_dir, other_dir / "out" / "figures.limnmap.json", paths=self.fig.paths
        )
        write_build(other, BUILD1, b2_map(july=(0.4, 0.18, 0.07, 0.12)))
        mine, theirs = self.cache.get(self.fig, BUILD1), self.cache.get(other, BUILD1)
        self.assertEqual(mine.find("B2/calendar/m07")[1].frac, (0.47, 0.18, 0.07, 0.12))
        self.assertEqual(theirs.find("B2/calendar/m07")[1].frac, (0.4, 0.18, 0.07, 0.12))
        self.assertEqual((self.cache.get(self.fig, BUILD1), self.cache.get(other, BUILD1)), (mine, theirs))
        self.assertEqual(self.cache.held(), 2)

    def test_the_pdf_of_a_build_read_through_the_cache_parses_its_copy_once(self):
        """build_figure_pdf given the cache's get names the PDF the uncached call names, and asking twice parses
        once."""
        want = published_maps.build_figure_pdf(self.fig, BUILD1)
        self.assertEqual(want, (self.fig.main.parent / "figures.pdf").resolve())
        with mock.patch.object(published_maps, "parse_map", wraps=figmap.parse_map) as parsed:
            first = published_maps.build_figure_pdf(self.fig, BUILD1, self.cache.get)
            second = published_maps.build_figure_pdf(self.fig, BUILD1, self.cache.get)
        self.assertEqual((first, second), (want, want))
        self.assertEqual(parsed.call_count, 1)

    def test_the_pdf_of_a_build_read_without_a_cache_parses_its_copy_each_time(self):
        """Without a lookup build_figure_pdf reads the copy itself (load_build_map): two calls are two parses."""
        with mock.patch.object(published_maps, "parse_map", wraps=figmap.parse_map) as parsed:
            published_maps.build_figure_pdf(self.fig, BUILD1)
            published_maps.build_figure_pdf(self.fig, BUILD1)
        self.assertEqual(parsed.call_count, 2)

    def test_a_refused_copy_or_a_missing_one_names_no_pdf_through_the_cache(self):
        """A copy the parser refuses, a build without a copy and a name that is no build name a PDF through the cache
        no more than they do uncached."""
        (self.fig.dir / BUILD1 / FIGMAP_NAME).write_text("not json", encoding="utf-8")
        for name in (BUILD1, "pages-20990101000000", "../state"):
            self.assertIsNone(published_maps.build_figure_pdf(self.fig, name, self.cache.get), name)


class BuildMapCacheThreads(unittest.TestCase):
    """limn.builds.published_maps.BuildMapCache under request threads. The run's one cache is shared by the pick and GET
    /api/pins, so reads that miss, hit and evict at the same moment must each get the map of the build they asked for,
    raise nothing and leave the cache at its cap. The interpreter is set to switch threads every microsecond, so an
    unguarded eviction shows. Twice the cap of builds, each with a July box of its own."""

    THREADS = 8

    def setUp(self):
        """A figure document with 2 * MAP_CACHE_MAX builds whose July cells differ, and a fresh cache."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        src = root / "ms"
        src.mkdir()
        (root / "state").mkdir()
        self.fig = figure_doc(src, RunPaths(src, src / "main.tex", root / "state"))
        self.names = ["pages-202609261000%02d" % i for i in range(2 * MAP_CACHE_MAX)]
        for i, name in enumerate(self.names):
            write_build(self.fig, name, b2_map(july=self.july(i)))
        self.cache = BuildMapCache()
        switch = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, switch)

    def july(self, i: int) -> tuple[float, float, float, float]:
        """The July box of build number i: no two builds share an x."""
        return (0.10 + 0.01 * i, 0.18, 0.07, 0.12)

    def run_threads(self, body) -> list[str]:
        """Run body(n) on THREADS threads that start together; what each raised or reported, all joined."""
        problems: list[str] = []
        start = threading.Barrier(self.THREADS)

        def guarded(n: int) -> None:
            """body(n) after the barrier, its exceptions and reports gathered."""
            try:
                start.wait(timeout=30)
                problems.extend(body(n))
            except Exception as exc:
                problems.append("%s: %s" % (type(exc).__name__, exc))

        threads = [threading.Thread(target=guarded, args=(n,)) for n in range(self.THREADS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual([t.is_alive() for t in threads], [False] * self.THREADS)
        return problems

    def test_reads_that_miss_and_evict_at_once_each_get_their_own_build_and_the_cap_holds(self):
        """Every thread reads all the builds, each from its own starting point, five times over: each read is the map
        of the build asked (its July x), none raises, and the cache ends holding exactly MAP_CACHE_MAX maps."""

        def body(n: int) -> list[str]:
            """Read every build five times from a start of this thread's own; the wrong or missing answers."""
            wrong = []
            for _ in range(5):
                for k in range(len(self.names)):
                    i = (k + 4 * n) % len(self.names)
                    got = self.cache.get(self.fig, self.names[i])
                    if not isinstance(got, FigureMap) or got.find("B2/calendar/m07")[1].frac != self.july(i):
                        wrong.append("build %d: %r" % (i, got))
            return wrong

        self.assertEqual(self.run_threads(body), [])
        self.assertEqual(self.cache.held(), MAP_CACHE_MAX)

    def test_threads_that_miss_the_same_copy_together_get_equal_maps_and_one_entry(self):
        """A stampede on one unread copy: every thread gets a map equal to the others' (each may have parsed it), and
        the cache holds one entry for it, which the next read serves."""
        got: list[object] = []

        def body(n: int) -> list[str]:
            """Read the first build's copy once; the answer is kept for the comparison."""
            got.append(self.cache.get(self.fig, self.names[0]))
            return []

        self.assertEqual(self.run_threads(body), [])
        self.assertEqual(len(got), self.THREADS)
        self.assertIsInstance(got[0], FigureMap)
        self.assertEqual(got, [got[0]] * self.THREADS)
        self.assertEqual(self.cache.held(), 1)
        self.assertIs(self.cache.get(self.fig, self.names[0]), self.cache.get(self.fig, self.names[0]))


# ---------------------------------------------------------------- through server.py's wiring
#
# The tracked build (build_all/build_async over a stubbed _build) and the single document's legacy page folder. These
# classes load server.py (helpers.ps) and drive the module through its bindings; the tests above call the module on
# its own.


class Legacy(Base):
    """Migrating legacy page files keeps the PDF and SyncTeX paired with rendered pages."""

    def test_migrate_copies_pdf_next_to_pages(self):
        """Migration copies the old PDF and SyncTeX once, preserving the pair after the build folder changes."""
        (ps.APP.C.state / "pages").mkdir()
        (ps.APP.C.state / "pages" / "page-01.png").write_bytes(b"png")
        ps.APP.C.build.mkdir()
        (ps.APP.C.build / "main.pdf").write_bytes(b"%PDF-old")
        (ps.APP.C.build / "main.synctex.gz").write_bytes(b"syn-old")
        page_folder_store.migrate_pages(ps.APP.docs[0])
        self.assertEqual(document_store.cur_pdf(ps.APP.docs[0]), ps.APP.C.state / "pages" / "main.pdf")
        (ps.APP.C.build / "main.pdf").write_bytes(b"%PDF-new")  # even though the rebuild overwrites build/
        # pick reads the PDF paired with the screen
        self.assertEqual(document_store.cur_pdf(ps.APP.docs[0]).read_bytes(), b"%PDF-old")
        self.assertEqual((ps.APP.C.state / "pages" / "main.synctex.gz").read_bytes(), b"syn-old")
        page_folder_store.migrate_pages(ps.APP.docs[0])  # calling it twice doesn't overwrite either
        self.assertEqual(document_store.cur_pdf(ps.APP.docs[0]).read_bytes(), b"%PDF-old")


class MarkdownStartup(Base):
    """Startup of a Markdown document (Doc.renders_in_browser) through the build service: nothing is built, so its build
    state and history record no failed build - with or without --no-build, waiting or not."""

    def test_startup_skips_it_and_records_no_failed_build(self):
        """init_doc answers BuildSkipped for every switch; the document's build state stays idle and it has no build
        history (builds.json)."""
        (self.src / "notes").mkdir()
        md = self.src / "notes" / "plan.md"
        md.write_text("# Plan\n\nA line.\n", encoding="utf-8")
        doc = Doc("nt", "계획", "markdown", self.src / "notes", md, paths=ps.APP.C.paths)
        ps.APP.set_docs([Doc("main", "본문", "tex", self.src, self.main, paths=ps.APP.C.paths), doc])
        self.addCleanup(ps.APP.set_docs, None)
        for no_build in (False, True):
            for wait in (True, False):
                self.assertEqual(ps.APP.build_requests.init_doc(doc, no_build, wait), BuildSkipped())
        self.assertEqual(document_store.state_snapshot(doc)["state"], "idle")
        self.assertFalse((doc.dir / "builds.json").exists())


# ---------------------------------------------------------------- async build (docs/handbook/build-sync.md §비동기 재빌드)


def ok_build(elapsed_s: float = 0.0) -> BuildOk:
    """A stand-in for a successful LaTeX build (what a stubbed _build returns): one page, no pull, no fingerprint and no page directory name, so no history entry."""
    return BuildOk("", elapsed_s, None, 1.0, None, "-", "", 1)


class AsyncBuild(Base):
    """Asynchronous builds expose progress, serialize rebuilds, and publish only committed results."""

    def tearDown(self):
        """Release a build lock left by a failed assertion before the shared fixture removes its state."""
        if ps.APP.docs[0].lock.locked():
            ps.APP.docs[0].lock.release()
        ps.APP.docs[0].bstate.update(state="idle", phase=None, started_at=None, start_ts=None)
        super().tearDown()

    def test_async_returns_running_then_409_while_busy(self):
        """The first background build reports running; a second request is busy until its worker releases the lock."""
        ev = threading.Event()

        def fake_build(D=None, force=False):
            """Hold the worker until the test has observed its running state and busy response."""
            ev.wait(5)
            return ok_build(elapsed_s=0.01)

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build):
            r1 = ps.APP.build_requests.build_async(ps.APP.docs[0])
            self.assertEqual(r1, BuildStarted())
            self.assertEqual(document_store.state_snapshot(ps.APP.docs[0])["state"], "running")
            r2 = ps.APP.build_requests.build_async(ps.APP.docs[0])
            self.assertEqual(r2, BuildBusy())
            ev.set()
            for _ in range(200):
                if not ps.APP.docs[0].lock.locked():
                    break
                time.sleep(0.02)
        self.assertFalse(ps.APP.docs[0].lock.locked())
        self.assertEqual(document_store.state_snapshot(ps.APP.docs[0])["state"], "ok")

    def test_phase_copy_observed_before_build_runs(self):
        """The tracked build publishes its copy phase before invoking the compiler and clears it afterward."""
        seen = []

        def fake_build(D=None, force=False):
            """Record the state visible inside the build step, then return a successful result."""
            seen.append(document_store.state_snapshot(ps.APP.docs[0])["phase"])
            return ok_build()

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build):
            ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertEqual(seen, ["copy"])
        self.assertEqual(
            document_store.state_snapshot(ps.APP.docs[0])["phase"], None
        )  # phase is cleared when it finishes

    def test_ok_errors_state_surfaces_in_build_state(self):
        """A build with LaTeX errors publishes ok_errors and keeps the error's source line."""

        def fake_build(D=None, force=False):
            """Return a committed build carrying one LaTeX diagnostic."""
            return BuildOkWithErrors(
                [{"line": 412, "msg": "Undefined control sequence"}], "boom", 1.2, None, 1.0, None, "-", "", 3
            )

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build):
            ps.APP.build_requests.build_all(ps.APP.docs[0])
        st = document_store.state_snapshot(ps.APP.docs[0])
        self.assertEqual(st["state"], "ok_errors")
        self.assertEqual(st["errors"][0]["line"], 412)

    def test_ok_errors_commits_built_src_mtime(self):
        """Published pages with LaTeX diagnostics still commit the manuscript mtime baseline."""

        def fake_build(D=None, force=False):
            """Return an ok_errors result whose pages were published despite a diagnostic."""
            return BuildOkWithErrors([{"line": 1, "msg": "x"}], "", 0.0, None, 1.0, None, "-", "", 1)

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build):
            ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsNotNone(document_store.read_built_src_mtime(ps.APP.docs[0]))

    def test_failed_build_does_not_commit_built_src_mtime(self):
        """A failed build preserves the last successful mtime baseline so the stale badge remains accurate."""
        # bug: built_src_mtime used to be written at build "start" and stayed even on failure — the screen
        # still showed the old PDF but the "manuscript modified" badge turned off. It should only be
        # committed on ok|ok_errors.
        self.assertIsNone(document_store.read_built_src_mtime(ps.APP.docs[0]))

        def fake_build_fail(D=None, force=False):
            """Fail before publishing pages or a manuscript mtime baseline."""
            return BuildAborted("crashed", "boom")

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build_fail):
            ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsNone(document_store.read_built_src_mtime(ps.APP.docs[0]))  # still None because it failed
        self.assertEqual(document_store.state_snapshot(ps.APP.docs[0])["state"], "fail")

        def fake_build_ok(D=None, force=False):
            """Publish a successful build to establish a baseline for the later failure."""
            return ok_build(elapsed_s=0.1)

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build_ok):
            ps.APP.build_requests.build_all(ps.APP.docs[0])
        first_ok = document_store.read_built_src_mtime(ps.APP.docs[0])
        self.assertIsNotNone(first_ok)  # only committed once it succeeds

        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=fake_build_fail):
            ps.APP.build_requests.build_all(ps.APP.docs[0])
        # a subsequent failure doesn't touch the committed value
        self.assertEqual(document_store.read_built_src_mtime(ps.APP.docs[0]), first_ok)

    def test_async_worker_exception_ends_in_fail_not_stuck_running(self):
        """An uncaught worker exception records failure and frees the lock instead of leaving running forever."""
        # bug: an exception in the async build worker used to leave BUILD_STATE stuck on running forever.
        with mock.patch.object(ps.APP.build_requests, "compile", side_effect=RuntimeError("boom")):
            r = ps.APP.build_requests.build_async(ps.APP.docs[0])
            self.assertEqual(r, BuildStarted())
            for _ in range(200):
                if not ps.APP.docs[0].lock.locked():
                    break
                time.sleep(0.02)
        self.assertFalse(ps.APP.docs[0].lock.locked())
        st = document_store.state_snapshot(ps.APP.docs[0])
        self.assertEqual(st["state"], "fail")
        self.assertIn("boom", st.get("log_tail") or "")

    def test_rebuild_async_endpoint_returns_409_while_busy(self):
        """A rebuild request while the document lock is held receives HTTP 409."""
        ps.APP.docs[0].lock.acquire()
        try:
            out = self.talk(req("POST", "/api/rebuild?async=1"))
            self.assertIn(b" 409 ", out)
        finally:
            ps.APP.docs[0].lock.release()

    def test_rebuild_async_endpoint_returns_202_when_started(self):
        """The real scheduler returns 202 while compiling, then persists its result and releases the lock."""
        doc = ps.APP.docs[0]
        entered, release = threading.Event(), threading.Event()

        def controlled_compile(cmd, cwd, timeout, env=None, **_how):
            """Hold the external compiler boundary until the HTTP running response is observed."""
            entered.set()
            if not release.wait(10):
                raise TimeoutError("test did not release compiler")
            return 1, "controlled compiler failure", False

        with mock.patch.object(latex_build, "run_logged", side_effect=controlled_compile):
            try:
                out = self.talk(req("POST", "/api/rebuild?async=1"))
                self.assertIn(b" 202 ", out.split(b"\r\n", 1)[0])
                self.assertEqual(json.loads(out.split(b"\r\n\r\n", 1)[1]), {"state": "running"})
                self.assertTrue(entered.wait(10), "scheduled build did not reach compilation")
                self.assertEqual(document_store.state_snapshot(doc)["state"], "running")
                self.assertTrue(doc.lock.locked())
            finally:
                release.set()
                acquired = doc.lock.acquire(timeout=10)
                if acquired:
                    doc.lock.release()
                self.assertTrue(acquired, "build worker did not release its document")
        self.assertEqual(document_store.state_snapshot(doc)["state"], "fail")
        self.assertEqual(build_history_store.load_builds(doc)["seq"], 1)
        self.assertEqual((doc.dir / "build.log").read_text(), "controlled compiler failure")

    def test_get_api_build_reports_known_state(self):
        """The build endpoint returns a known state with phase and log fields for the progress viewer."""
        out = self.talk(req("GET", "/api/build"))
        self.assertIn(b" 200 ", out)
        data = json.loads(out.split(b"\r\n\r\n", 1)[1])
        self.assertIn(data["state"], ("idle", "running", "ok", "ok_errors", "fail"))
        self.assertIn("phase", data)
        self.assertIn("log_tail", data)

    def build_status(self) -> dict:
        """GET /api/build through the handler, decoded."""
        return json.loads(self.talk(req("GET", "/api/build")).split(b"\r\n\r\n", 1)[1])

    def build_status_when(self, cond, seen: list, timeout: float = 10.0) -> dict:
        """Poll GET /api/build until cond holds for its answer, recording each progress value read in seen."""
        end = time.monotonic() + timeout
        while True:
            st = self.build_status()
            seen.append(st["progress"])
            if cond(st):
                return st
            if time.monotonic() > end:
                raise AssertionError("GET /api/build never reached the awaited state: %r" % st)
            time.sleep(0.02)

    def test_get_api_build_counts_pages_drawn_only_while_the_render_runs(self):
        """GET /api/build answers progress null before a build and through its TeX pass, then during the page render
        {done, total}: 0 of 3 once pdfinfo has counted the pages, and one more for each page written, whichever page ends
        first (the latest started page is let go first), so every value read only grows; after the build, null again.
        latexmk, pdfinfo and pdftoppm are stand-ins held at gates the test opens (GatedBuild)."""
        doc = ps.APP.docs[0]
        gated = GatedBuild(self, Path(self.tmp.name), pages=3)
        seen: list = []
        try:
            self.assertIsNone(self.build_status()["progress"])
            self.assertIn(b" 202 ", self.talk(req("POST", "/api/rebuild?async=1")).split(b"\r\n", 1)[0])
            gated.wait_started("latex")
            st = self.build_status()
            self.assertEqual((st["state"], st["phase"], st["progress"]), ("running", "latex", None))
            gated.release("latex")
            st = self.build_status_when(lambda s: s["progress"] is not None, seen)
            self.assertEqual((st["phase"], st["progress"]), ("render", {"done": 0, "total": 3}))
            let_go: list[int] = []
            for done in (1, 2, 3):
                end = time.monotonic() + 10
                while not [p for p in (1, 2, 3) if gated.started(p) and p not in let_go]:
                    self.assertLess(time.monotonic(), end, "no further page started")
                    time.sleep(0.02)
                page = max(p for p in (1, 2, 3) if gated.started(p) and p not in let_go)
                gated.release(page)
                let_go.append(page)
                st = self.build_status_when(
                    lambda s, done=done: s["state"] != "running" or (s["progress"] or {}).get("done") == done, seen
                )
                if done < 3:
                    self.assertEqual(st["progress"], {"done": done, "total": 3})
            final = self.build_status_when(lambda s: s["state"] != "running", seen)
        finally:
            gated.release_all()
            self.assertTrue(doc.lock.acquire(timeout=10), "the build never released its document")
            doc.lock.release()
        self.assertEqual((final["state"], final["progress"], final["pages"]), ("ok", None, 3))
        counts = [p["done"] for p in seen if p is not None]
        self.assertEqual(counts, sorted(counts))
        self.assertEqual({p["total"] for p in seen if p is not None}, {3})

    @needs_tex("latexmk", "pdflatex", "pdftoppm")
    def test_a_build_out_of_time_tells_the_mistake_that_kept_tex_busy(self):
        """A macro that calls itself keeps TeX busy for ever, and so does a table row without its last \\\\ before a
        \\midrule. TeX writes its log in blocks, so when it was only killed the log ended before the first error;
        interrupted, it writes what it held and the line it was at."""
        doc = ps.APP.docs[0]
        doc.main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "\\undefinedmacro\n"
            "\\def\\again{\\again}\n"
            "\\again\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        set_config(timeout=8)
        res = ps.APP.build_requests.build_all(doc)
        self.assertIsInstance(res, BuildFailed)
        self.assertEqual(res.kind, "timeout")
        self.assertEqual(res.errors[0], {"line": 3, "msg": "Undefined control sequence. \\undefinedmacro"})
        self.assertEqual(res.errors[1], {"line": 5, "msg": "Interruption."})

    def test_no_main_file_is_told_to_latexmk_as_a_switch(self):
        """Whatever the main file's name is, the word latexmk gets for it names that file from its folder and does not
        begin with a dash; a name that begins with none is told as it is."""
        for stem in odd_names():
            name = stem + ".tex"
            with self.subTest(name=ascii(name)):
                word = latexmk_service.main_argument(name)
                self.assertFalse(word.startswith("-"))
                self.assertEqual(os.path.normpath(word), name)
                self.assertEqual(word == name, not name.startswith("-"))

    @needs_tex("latexmk", "pdflatex", "pdftoppm")
    def test_a_main_file_that_begins_with_a_dash_is_built(self):
        """latexmk took such a name for one of its switches and built nothing."""
        doc = ps.APP.docs[0]
        main = doc.main.rename(doc.main.with_name("-draft.tex"))
        with mock.patch.object(Doc, "main", main):
            res = ps.APP.build_requests.build_all(doc)
        self.assertIsInstance(res, BuildOk)

    @needs_tex("latexmk", "pdftoppm")
    def test_real_build_progresses_through_all_phases(self):
        """Run once with the real latexmk/pdftoppm and observe the latex->render order, each phase as the build state takes
        it: a thread that polled the state missed a phase while a busy machine kept it from running."""
        seen = []

        class Phases(dict):
            """The build state, noting each phase it is given."""

            def update(self, *args, **kw):
                new = dict(*args, **kw)
                super().update(new)
                if new.get("phase"):
                    seen.append(new["phase"])

        with mock.patch.object(ps.APP.docs[0], "bstate", Phases(ps.APP.docs[0].bstate)):
            res = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(res, BuildOk)
        self.assertLess(seen.index("latex"), seen.index("render"))
        self.assertTrue(document_store.cur_pdf(ps.APP.docs[0]).exists())
        aux = document_store.cur_pages(ps.APP.docs[0]) / "main.aux"
        self.assertTrue(aux.is_file(), "successful build must publish its matching .aux with PDF pages")
        labels = limn_meta.outline_labels(ps.APP.docs[0], document_build_queries())
        self.assertEqual(labels["build"], res.build)
        self.assertEqual(
            [(row["number"], row["title"]) for row in labels["labels"][:2]], [("1", "Intro"), ("1.1", "Next")]
        )


if __name__ == "__main__":
    unittest.main()
